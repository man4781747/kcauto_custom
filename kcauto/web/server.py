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
  WS   /ws                    {"type": "hello"} with the log backlog, then "log" / "process" /
                              "lease" / "activity" events

The game (relayed from poi-plugin-remote-view on 38600, see ``remote.py``):
  GET  /api/game              the operate lease (``mine``: held by this browser) + relay status
  GET  /api/game/stream       MJPEG (boundary ``kcframe``); GET /api/game/snapshot.jpg
  POST /api/game/mode         {"mode": "operate"} pauses kcauto when it runs;
                              {"mode": "view", "then": "continue" | "restart" | "keep"}
  POST /api/game/heartbeat    keeps the lease (it is given back after 60 s without one)
  POST /api/game/input        event or list of events in game coordinates (lease holder only,
                              kcauto not running)
While somebody operates the game, start / restart / resume are refused (409).

With a detached runner (``launcher.DetachedRunner``) kcauto outlives this server: at startup
the server takes over a kcauto it started earlier, and at shutdown it leaves kcauto running.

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
from .remote import OperateLease, RemoteError, RemoteView, validate_events
from .config_api import ConfigError, ConfigService, language, schema_info

LOG_BUFFER_LINES = 5000
CLIENT_QUEUE_SIZE = 2000
TOKEN_COOKIE = "kcauto_token"
MAX_GAME_VIEWERS = 8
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

    @property
    def count(self) -> int:
        return len(self._clients)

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
        remote: Optional[RemoteView] = None,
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
        self.remote = remote
        if remote is not None:
            remote.publish = self.hub.publish
            remote.ws_wanted = lambda: self.hub.count > 0
        self.lease = OperateLease(
            lambda: self.runner,
            is_external=lambda: self.read_snapshot()["external"],
            restart=self.restart,
            publish=self.hub.publish,
            log=self.system_log,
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
        extra = runner.info() if hasattr(runner, "info") else {"detached": False}
        return {
            **extra,
            "operating": self.lease.active,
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

    def _refuse_while_operating(self) -> None:
        if self.lease.active:
            raise HTTPException(
                409,
                f"'{self.lease.lease.user}' is operating the game (view mode first)",
            )

    async def restart(self) -> dict[str, Any]:
        self._refuse_while_operating()
        await asyncio.to_thread(self._refuse_conflict)
        if self.runner.is_alive:
            await self.runner.stop()
            self.system_log("kcauto restarting")
        return await self.start()

    def _refuse_conflict(self) -> None:
        conflict = getattr(self.runner, "conflict", None)
        if conflict is None or self.runner.is_alive:
            return
        clash = conflict()
        if clash:
            raise HTTPException(409, f"another kcauto is running ({clash})")

    async def start(self, debug: Optional[bool] = None) -> dict[str, Any]:
        self._refuse_while_operating()
        if self.runner.is_alive:
            raise HTTPException(409, "kcauto is already running")
        await asyncio.to_thread(self._refuse_conflict)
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
        runner = controller.runner
        if hasattr(runner, "attach"):
            await runner.attach()
        controller.lease.start()
        if controller.remote is not None:
            controller.remote.start()
        if autostart and not runner.is_alive:
            try:
                await controller.start()
            except HTTPException as exc:
                controller.system_log(f"Autostart skipped: {exc.detail}")
        yield
        await controller.lease.close()
        if controller.remote is not None:
            await controller.remote.close()
        if getattr(runner, "detached", False):
            # a detached kcauto outlives the server (a paused one stays paused)
            await runner.detach()
        else:
            # like the CUI: kcauto does not outlive its controller
            await runner.stop()

    app = FastAPI(title="kcauto_custom", lifespan=lifespan)
    app.state.controller = controller

    @app.exception_handler(RemoteError)
    async def remote_error(request: Request, exc: RemoteError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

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

    def client_of(headers, cookies) -> tuple[Optional[str], str]:
        """(lease key, user name) of a request or WebSocket."""
        if auth is None:
            return "local", "local"
        if bearer_ok(headers):
            return "bearer", "token"
        sid = cookies.get(Auth.COOKIE)
        session = auth.sessions.get(sid) if sid else None
        if session is None:
            return None, ""
        return "s:" + sid, session.user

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
            key, _ = client_of(request.headers, request.cookies)
            if controller.lease.held_by(key):
                await controller.lease.release(key, "continue", reason="logged out")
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
        controller._refuse_while_operating()
        if not controller.runner.resume():
            raise HTTPException(409, "kcauto is not paused")
        return controller.process_info()

    @app.post("/api/enter")
    async def enter():
        if not await controller.runner.send_enter():
            raise HTTPException(409, "kcauto is not waiting for Enter")
        return controller.process_info()

    # -------------------------------------------------------------- the game
    def remote_view() -> RemoteView:
        if controller.remote is None:
            raise HTTPException(404, "the game relay is not enabled")
        return controller.remote

    @app.get("/api/game")
    async def game_info(request: Request):
        key, _ = client_of(request.headers, request.cookies)
        remote = controller.remote
        return {
            "enabled": remote is not None,
            "lease": controller.lease.info(key),
            "relay": remote.status() if remote else None,
            "process": controller.process_info(),
        }

    @app.post("/api/game/mode")
    async def game_mode(request: Request, body: dict = Body(...)):
        key, user = client_of(request.headers, request.cookies)
        mode = body.get("mode")
        if mode == "operate":
            remote_view()
            return await controller.lease.acquire(key, user)
        if mode == "view":
            return await controller.lease.release(key, body.get("then", "continue"))
        raise HTTPException(422, "mode must be operate or view")

    @app.post("/api/game/heartbeat")
    async def game_heartbeat(request: Request):
        key, _ = client_of(request.headers, request.cookies)
        if not controller.lease.heartbeat(key):
            raise HTTPException(409, "you are not operating the game")
        return controller.lease.info(key)

    @app.post("/api/game/input")
    async def game_input(request: Request, body: Any = Body(...)):
        remote = remote_view()
        key, _ = client_of(request.headers, request.cookies)
        if not controller.lease.held_by(key):
            raise HTTPException(409, "switch to operate mode first")
        if controller.runner.state == RunState.RUNNING:
            raise HTTPException(409, "kcauto is running; it must be paused first")
        if controller.read_snapshot()["external"]:
            raise HTTPException(409, "a kcauto started outside this server is running")
        events = validate_events(body)
        controller.lease.heartbeat(key)
        await remote.send_input(events)
        return {"ok": True, "events": len(events)}

    @app.get("/api/game/stream")
    async def game_stream(request: Request):
        from fastapi.responses import StreamingResponse

        remote = remote_view()
        if remote.status()["viewers"] >= MAX_GAME_VIEWERS:
            raise HTTPException(503, "too many viewers")
        queue = remote.subscribe()

        async def frames():
            try:
                while True:
                    try:
                        frame = await asyncio.wait_for(queue.get(), 15)
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            return
                        continue
                    yield (
                        b"--kcframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(frame)).encode()
                        + b"\r\n\r\n"
                        + frame
                        + b"\r\n"
                    )
            finally:
                remote.unsubscribe(queue)

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=kcframe",
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @app.get("/api/game/snapshot.jpg")
    async def game_snapshot():
        from fastapi.responses import Response

        jpeg = await remote_view().snapshot()
        return Response(
            jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"}
        )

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
        lease_key, _ = client_of(websocket.headers, websocket.cookies)
        controller.lease.socket_opened(lease_key)

        async def send_events():
            await websocket.send_json(
                {
                    "type": "hello",
                    "process": controller.process_info(),
                    "log": controller.log.after(0, 1000),
                    "lease": controller.lease.info(lease_key),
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
            controller.lease.socket_closed(lease_key)

    return app
