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
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import time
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

    def token_ok(headers, cookies, query) -> bool:
        if not token:
            return True
        given = query.get("token") or cookies.get(TOKEN_COOKIE)
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:]
        return bool(given) and hmac.compare_digest(given, token)

    @app.middleware("http")
    async def check_token(request: Request, call_next):
        if not token_ok(request.headers, request.cookies, request.query_params):
            return JSONResponse({"detail": "invalid or missing token"}, status_code=401)
        response = await call_next(request)
        if token and request.query_params.get("token") == token:
            response.set_cookie(TOKEN_COOKIE, token, httponly=True, samesite="strict")
        return response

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
        if not token_ok(websocket.headers, websocket.cookies, websocket.query_params):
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
