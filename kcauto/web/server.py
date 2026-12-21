"""FastAPI server for the kcauto_custom web UI.

It controls kcauto the way the CUI does (``cui.runner.Runner``: start / stop / pause / resume /
send Enter) and shows what kcauto is doing through the status snapshot kcauto writes to
``data/temp/status/<config name>.json`` (see ``status/status_core.py``).

HTTP API (all JSON):
  GET  /api/status            process state + latest snapshot
  GET  /api/log?after=SEQ     buffered log lines after SEQ
  POST /api/start             body (optional): {"debug": bool}
  POST /api/stop | /api/restart | /api/pause | /api/resume | /api/enter
  GET  /api/config            schema + current values + issues (see ``config_api.py``)
  POST /api/config/preview    body {"ops": [[key, value], ...]}: the result, nothing saved
  PUT  /api/config            body {"ops", "version", "confirm_danger"?, "apply"?}: save;
                              with apply, also start kcauto (restart it when running)
  WS   /ws                    {"type": "hello"} with the log backlog, then "log" / "process" events

When a token is set, every request needs it: ``Authorization: Bearer <token>``, the
``kcauto_token`` cookie, or ``?token=<token>`` (which also sets the cookie, so a browser only
needs it in the first URL).

With password login (``auth``, see ``auth.py``), a browser logs in instead:
  GET  /login                 the login page
  POST /api/login             body {"user", "password"}: sets the session cookie, returns {"user", "csrf"}
  POST /api/logout
  GET  /api/session           {"user", "csrf"} of the current session
Every other request needs the session cookie (or the Bearer token, when one is set). Requests
that change something (any method but GET / HEAD / OPTIONS) made with the session cookie also
need ``X-CSRF-Token: <csrf>``, and a request whose ``Origin`` is not this host is refused. The
cookie is HttpOnly and SameSite=Strict; it is Secure when the request came over TLS (directly,
or through a proxy that sets ``X-Forwarded-Proto: https``).
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import time
from urllib.parse import urlsplit
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import psutil
from fastapi import (
    Body,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, RedirectResponse

from cui.runner import LOG_SYSTEM, Runner, RunState

from .auth import Auth
from .config_api import ConfigError, ConfigService, language, schema_info

LOG_BUFFER_LINES = 5000
CLIENT_QUEUE_SIZE = 2000
TOKEN_COOKIE = "kcauto_token"
STATIC_DIR = Path(__file__).resolve().parent / "static"


class LogBuffer:
    """The last lines of the log, each with a sequence number so clients can catch up."""

    def __init__(self, maxlen: int = LOG_BUFFER_LINES) -> None:
        self._lines: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0

    def add(self, kind: str, text: str) -> dict[str, Any]:
        self._seq += 1
        entry = {
            "seq": self._seq,
            "kind": kind,
            "text": text,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self._lines.append(entry)
        return entry

    def after(self, seq: int = 0, limit: Optional[int] = None) -> list[dict[str, Any]]:
        lines = [e for e in self._lines if e["seq"] > seq]
        return lines[-limit:] if limit else lines


class Hub:
    """Fan-out of events to the connected WebSocket clients."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
        self._clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._clients.discard(queue)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in list(self._clients):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # a client that cannot keep up gets a reset and reloads the log itself
                with contextlib.suppress(asyncio.QueueEmpty):
                    while True:
                        queue.get_nowait()
                queue.put_nowait({"type": "reset"})


class Controller:
    """Runner + log buffer + snapshot reader, shared by the routes."""

    def __init__(
        self,
        *,
        cwd: str,
        config_name: str,
        debug: bool = False,
        runner: Optional[Runner] = None,
        config: Optional[ConfigService] = None,
    ) -> None:
        self.cwd = cwd
        self.config_name = config_name
        self.config = config
        self.config_lock = asyncio.Lock()
        self.log = LogBuffer()
        self.hub = Hub()
        self.runner = runner or Runner(cwd=cwd, config_name=config_name, debug=debug)
        self.runner.on_log = self._on_log
        self.runner.on_state = self._on_state
        self.snapshot_path = os.path.join(
            cwd, "data", "temp", "status", f"{config_name}.json"
        )

    # runner callbacks (called on the event loop)
    def _on_log(self, kind: str, text: str) -> None:
        self.hub.publish({"type": "log", **self.log.add(kind, text)})

    def _on_state(self, state: RunState, waiting_enter: bool) -> None:
        self.hub.publish({"type": "process", **self.process_info()})

    def system_log(self, text: str) -> None:
        self._on_log(LOG_SYSTEM, text)

    # ------------------------------------------------------------------ #
    def process_info(self) -> dict[str, Any]:
        runner = self.runner
        sample = runner.sample()
        return {
            "state": runner.state.value,
            "waiting_enter": runner.waiting_enter,
            "pid": runner.pid,
            "debug": runner.debug,
            "config_name": self.config_name,
            "sample": (
                {"uptime": sample.uptime, "cpu": sample.cpu, "rss": sample.rss}
                if sample
                else None
            ),
        }

    def read_snapshot(self) -> dict[str, Any]:
        """The snapshot and whether it describes a kcauto that is still running."""
        try:
            with open(self.snapshot_path, encoding="utf-8") as f:
                data = json.load(f)
            mtime = os.path.getmtime(self.snapshot_path)
        except FileNotFoundError:
            return {"snapshot": None, "age": None, "live": False, "external": False}
        except (OSError, ValueError) as exc:
            return {
                "snapshot": None,
                "age": None,
                "live": False,
                "external": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        pid = data.get("pid")
        phase = (data.get("state") or {}).get("phase")
        live = phase != "stopped" and _is_kcauto(pid)
        return {
            "snapshot": data,
            "age": max(time.time() - mtime, 0.0),
            "live": live,
            # a kcauto with this config that this server did not start (e.g. from the CUI)
            "external": live and pid != self.runner.pid,
        }

    async def restart(self) -> dict[str, Any]:
        if self.runner.is_alive:
            await self.runner.stop()
            self.system_log("kcauto restarting")
        return await self.start()

    async def start(self, debug: Optional[bool] = None) -> dict[str, Any]:
        if self.runner.is_alive:
            raise HTTPException(409, "kcauto is already running")
        snap = self.read_snapshot()
        if snap["external"]:
            raise HTTPException(
                409,
                f"kcauto with config '{self.config_name}' is already running "
                f"outside this server (pid {snap['snapshot'].get('pid')})",
            )
        if debug is not None:
            self.runner.debug = debug
        if not await self.runner.start():
            raise HTTPException(500, "kcauto could not be started (see the log)")
        return self.process_info()


def _is_kcauto(pid: Any) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        return any("kcauto" in part for part in proc.cmdline())
    except psutil.Error:
        return False


# ---------------------------------------------------------------------- #
def create_app(
    controller: Controller,
    *,
    token: Optional[str] = None,
    auth: Optional[Auth] = None,
    autostart: bool = False,
) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if autostart:
            try:
                await controller.start()
            except HTTPException as exc:
                controller.system_log(f"Autostart skipped: {exc.detail}")
        yield
        # like the CUI: kcauto does not outlive its controller
        await controller.runner.stop()

    app = FastAPI(title="kcauto_custom", lifespan=lifespan)
    app.state.controller = controller

    @app.exception_handler(ConfigError)
    async def config_error(request: Request, exc: ConfigError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def bearer_ok(headers) -> bool:
        if not token:
            return False
        auth_header = headers.get("authorization", "")
        return auth_header.lower().startswith("bearer ") and hmac.compare_digest(
            auth_header[7:], token
        )

    def token_ok(headers, cookies, query) -> bool:
        if not token:
            return True
        if bearer_ok(headers):
            return True
        given = query.get("token") or cookies.get(TOKEN_COOKIE)
        return bool(given) and hmac.compare_digest(given, token)

    def session_of(cookies):
        return auth.sessions.get(cookies.get(Auth.COOKIE)) if auth else None

    def same_origin(headers) -> bool:
        """False when the browser says the request comes from another site."""
        origin = headers.get("origin")
        if not origin or origin == "null":
            return origin is None
        host = headers.get("x-forwarded-host") or headers.get("host") or ""
        return urlsplit(origin).netloc.lower() == host.split(",")[0].strip().lower()

    def over_tls(request: Request) -> bool:
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
        return request.url.scheme == "https" or proto.lower() == "https"

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    PUBLIC_PATHS = {"/login", "/api/login"}
    SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

    def deny(request: Request, status: int, detail: str):
        if (
            status == 401
            and request.method == "GET"
            and not request.url.path.startswith("/api/")
            and "text/html" in request.headers.get("accept", "")
        ):
            return RedirectResponse("/login", status_code=303)
        # tells the page that this server has a login page to go to (not so in token mode)
        headers = {"X-Kcauto-Login": "/login"} if status == 401 else None
        return JSONResponse({"detail": detail}, status_code=status, headers=headers)

    @app.middleware("http")
    async def check_access(request: Request, call_next):
        if auth is None:
            if not token_ok(request.headers, request.cookies, request.query_params):
                return JSONResponse(
                    {"detail": "invalid or missing token"}, status_code=401
                )
            response = await call_next(request)
            if token and request.query_params.get("token") == token:
                response.set_cookie(
                    TOKEN_COOKIE, token, httponly=True, samesite="strict"
                )
            return add_security_headers(response)

        path = request.url.path
        if request.method not in SAFE_METHODS and not same_origin(request.headers):
            return JSONResponse(
                {"detail": "cross-origin request refused"}, status_code=403
            )
        if path in PUBLIC_PATHS:
            return add_security_headers(await call_next(request))
        if bearer_ok(request.headers):
            return add_security_headers(await call_next(request))
        session = session_of(request.cookies)
        if session is None:
            return add_security_headers(deny(request, 401, "login required"))
        if request.method not in SAFE_METHODS:
            given = request.headers.get(Auth.CSRF_HEADER, "")
            if not hmac.compare_digest(given, session.csrf):
                return add_security_headers(
                    JSONResponse(
                        {"detail": "missing or wrong CSRF token"}, status_code=403
                    )
                )
        request.state.session = session
        return add_security_headers(await call_next(request))

    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    if auth is not None:

        @app.get("/login", include_in_schema=False)
        async def login_page(request: Request):
            if session_of(request.cookies) is not None:
                return RedirectResponse("/", status_code=303)
            from fastapi.responses import FileResponse

            return FileResponse(
                STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"}
            )

        @app.post("/api/login")
        async def login(request: Request, body: dict = Body(...)):
            user = body.get("user")
            password = body.get("password")
            if not isinstance(user, str) or not isinstance(password, str):
                raise HTTPException(422, "user and password must be strings")
            user = user.strip()
            keys = (f"user:{user.lower()}", f"ip:{client_ip(request)}")
            wait = auth.limiter.retry_after(*keys)
            if wait > 0:
                return JSONResponse(
                    {"detail": {"code": "locked", "retry_after": int(wait) + 1}},
                    status_code=429,
                    headers={"Retry-After": str(int(wait) + 1)},
                )
            # scrypt takes a while: keep it off the event loop
            ok = await asyncio.to_thread(auth.users.verify, user, password)
            if not ok:
                left = auth.limiter.failed(*keys)
                controller.system_log(
                    f"Web UI: failed login for '{user[:40]}' from {client_ip(request)}"
                )
                return JSONResponse(
                    {"detail": {"code": "bad_credentials", "tries_left": left}},
                    status_code=401,
                )
            auth.limiter.succeeded(*keys)
            sid, session = auth.sessions.create(user)
            controller.system_log(
                f"Web UI: '{user}' logged in from {client_ip(request)}"
            )
            response = JSONResponse({"user": session.user, "csrf": session.csrf})
            response.set_cookie(
                Auth.COOKIE,
                sid,
                httponly=True,
                samesite="strict",
                secure=over_tls(request),
                path="/",
            )
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.post("/api/logout")
        async def logout(request: Request):
            auth.sessions.delete(request.cookies.get(Auth.COOKIE))
            response = JSONResponse({"ok": True})
            response.delete_cookie(Auth.COOKIE, path="/")
            return response

    @app.get("/api/session")
    async def get_session(request: Request):
        session = getattr(request.state, "session", None)
        return {
            "auth": auth is not None,
            "user": session.user if session else None,
            "csrf": session.csrf if session else None,
        }

    @app.get("/", include_in_schema=False)
    async def index():
        index_html = STATIC_DIR / "index.html"
        if index_html.is_file():
            from fastapi.responses import FileResponse

            # no-cache: an updated UI is picked up without a hard reload
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
        return RedirectResponse("/docs")

    @app.get("/api/status")
    async def get_status():
        return {"process": controller.process_info(), **controller.read_snapshot()}

    @app.get("/api/log")
    async def get_log(after: int = 0, limit: Optional[int] = None):
        return {"lines": controller.log.after(after, limit)}

    @app.post("/api/start")
    async def start(body: Optional[dict] = Body(default=None)):
        debug = (body or {}).get("debug")
        if debug is not None and not isinstance(debug, bool):
            raise HTTPException(422, "debug must be a bool")
        return await controller.start(debug)

    @app.post("/api/stop")
    async def stop():
        if not await controller.runner.stop():
            raise HTTPException(409, "kcauto is not running")
        return controller.process_info()

    @app.post("/api/restart")
    async def restart():
        return await controller.restart()

    def config_service() -> ConfigService:
        if controller.config is None:
            raise HTTPException(404, "config editing is not enabled")
        return controller.config

    # ?lang=zh (default) or en: labels, help and validation messages
    @app.get("/api/config")
    async def get_config(lang: Optional[str] = None):
        service = config_service()
        with language(lang):
            return {"schema": schema_info(), **service.get()}

    @app.post("/api/config/preview")
    async def preview_config(body: dict = Body(...), lang: Optional[str] = None):
        service = config_service()
        with language(lang):
            return service.preview(body.get("ops", []))

    @app.put("/api/config")
    async def put_config(body: dict = Body(...), lang: Optional[str] = None):
        service = config_service()
        confirm = body.get("confirm_danger", False)
        apply = body.get("apply", False)
        if not isinstance(confirm, bool) or not isinstance(apply, bool):
            raise HTTPException(422, "confirm_danger and apply must be bools")
        async with controller.config_lock:
            with language(lang):
                result = service.save(
                    body.get("ops", []),
                    base_version=body.get("version"),
                    confirm_danger=confirm,
                )
        if result["saved"]:
            controller.system_log(f"Config saved: {service.config_path.name}")
        result["applied"] = False
        if apply:
            if controller.read_snapshot()["external"]:
                result["apply_error"] = "external"
            else:
                try:
                    await controller.restart()
                    result["applied"] = True
                except HTTPException as exc:
                    result["apply_error"] = exc.detail
        result["process"] = controller.process_info()
        return result

    @app.post("/api/pause")
    async def pause():
        if not controller.runner.pause():
            raise HTTPException(409, "kcauto is not running or already paused")
        return controller.process_info()

    @app.post("/api/resume")
    async def resume():
        if not controller.runner.resume():
            raise HTTPException(409, "kcauto is not paused")
        return controller.process_info()

    @app.post("/api/enter")
    async def enter():
        if not await controller.runner.send_enter():
            raise HTTPException(409, "kcauto is not waiting for Enter")
        return controller.process_info()

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        if auth is not None:
            allowed = same_origin(websocket.headers) and (
                bearer_ok(websocket.headers)
                or session_of(websocket.cookies) is not None
            )
        else:
            allowed = token_ok(
                websocket.headers, websocket.cookies, websocket.query_params
            )
        if not allowed:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        queue = controller.hub.subscribe()

        async def send_events():
            await websocket.send_json(
                {
                    "type": "hello",
                    "process": controller.process_info(),
                    "log": controller.log.after(0, 1000),
                }
            )
            while True:
                await websocket.send_json(await queue.get())

        async def wait_closed():
            # The client sends nothing; receiving is how a closed connection (or the server
            # shutting down) is noticed when no events come, e.g. while kcauto is paused.
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return

        tasks = [
            asyncio.create_task(send_events()),
            asyncio.create_task(wait_closed()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(
                    asyncio.CancelledError, WebSocketDisconnect, RuntimeError
                ):
                    await task
            controller.hub.unsubscribe(queue)

    return app
