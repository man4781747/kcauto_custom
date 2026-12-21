"""Relay to poi-plugin-remote-view (``127.0.0.1:38600``) and the "operate" lease.

The browser never talks to 38600 and never sees its token: this server relays

  * the game picture: one upstream ``GET /stream`` (MJPEG, boundary ``kcframe``) shared by every
    browser (the plugin allows only 4 viewers); it is opened while somebody watches and closed
    a few seconds after the last one leaves;
  * the activity feed: one upstream ``WS /ws``, open while a browser is connected to our ``/ws``;
    its events are published as ``{"type": "activity", "event": ...}``;
  * clicks: ``POST /api/input`` with events ``{type: move|down|up|click|wheel, x, y, button?,
    deltaY?}`` in game coordinates (1200x720), only for the holder of the operate lease and only
    while kcauto is not running (paused or stopped).

The token comes from poi's config.cson (``util.activity_reporter.read_poi_settings``).

``OperateLease``: one browser session at a time may operate the game. Taking it pauses kcauto
when it is running (and remembers that it did); giving it back can continue kcauto (only when
the lease paused it), restart it, or leave it paused. A lease whose page went away (no
WebSocket for ``grace`` seconds) or that got no heartbeat for ``timeout`` seconds is given back
and continues kcauto (only what the lease paused).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlsplit

GAME_WIDTH = 1200
GAME_HEIGHT = 720
BOUNDARY = b"kcframe"
MAX_FRAME_BYTES = 4 << 20
MAX_EVENTS = 50
EVENT_TYPES = {"move", "down", "up", "click", "wheel"}
BUTTONS = {"left", "middle", "right"}
STREAM_LINGER = 5.0  # seconds the upstream stream stays open after the last viewer left
RETRY_DELAY = 2.0
IO_TIMEOUT = 10.0


class RemoteError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def default_settings() -> dict[str, Any]:
    """{"base", "token"} for the plugin, from poi's config.cson."""
    try:
        from util.activity_reporter import DEFAULT_PORT, read_poi_settings
    except ImportError:  # pragma: no cover - kcauto/ not on sys.path
        return {"base": "http://127.0.0.1:38600", "token": None}
    s = read_poi_settings()
    host = s.get("host") or "127.0.0.1"
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    return {
        "base": f"http://{host}:{s.get('port') or DEFAULT_PORT}",
        "token": s.get("token"),
    }


def validate_events(body: Any) -> list[dict[str, Any]]:
    events = body if isinstance(body, list) else [body]
    if not events or len(events) > MAX_EVENTS:
        raise RemoteError(422, f"send 1 to {MAX_EVENTS} events")
    clean = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") not in EVENT_TYPES:
            raise RemoteError(
                422, "every event needs a type: move, down, up, click or wheel"
            )
        x, y = ev.get("x"), ev.get("y")
        if not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in (x, y)
        ):
            raise RemoteError(422, "x and y must be numbers")
        out = {
            "type": ev["type"],
            "x": min(max(round(x), 0), GAME_WIDTH - 1),
            "y": min(max(round(y), 0), GAME_HEIGHT - 1),
        }
        if "button" in ev:
            if ev["button"] not in BUTTONS:
                raise RemoteError(422, "button must be left, middle or right")
            out["button"] = ev["button"]
        if ev["type"] == "wheel":
            dy = ev.get("deltaY")
            if not isinstance(dy, (int, float)) or isinstance(dy, bool) or dy == 0:
                raise RemoteError(422, "wheel needs a non-zero deltaY")
            out["deltaY"] = 120 if dy > 0 else -120
        clean.append(out)
    return clean


# ---------------------------------------------------------------------- #
class RemoteView:
    def __init__(
        self,
        settings: Callable[[], dict[str, Any]] = default_settings,
        *,
        publish: Optional[Callable[[dict[str, Any]], None]] = None,
        ws_wanted: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._settings = settings
        self.publish = publish
        self.ws_wanted = ws_wanted
        self._viewers: set[asyncio.Queue] = set()
        self._stream_task: Optional[asyncio.Task] = None
        self._ws_task: Optional[asyncio.Task] = None
        self.last_frame: Optional[bytes] = None
        self.frames = 0
        self.stream_error = ""
        self.ws_connected = False
        self.ws_error = ""
        self._idle_since: Optional[float] = None

    # -------------------------------------------------------------- setup
    def _target(self) -> tuple[str, int, str]:
        s = self._settings()
        token = s.get("token")
        if not token:
            raise RemoteError(
                503, "no token for poi-plugin-remote-view in poi's config"
            )
        parts = urlsplit(s["base"])
        return parts.hostname or "127.0.0.1", parts.port or 80, token

    def status(self) -> dict[str, Any]:
        return {
            "viewers": len(self._viewers),
            "streaming": self._stream_task is not None and not self._stream_task.done(),
            "frames": self.frames,
            "stream_error": self.stream_error,
            "activity_connected": self.ws_connected,
            "activity_error": self.ws_error,
        }

    def start(self) -> None:
        if self.publish is not None and (self._ws_task is None or self._ws_task.done()):
            self._ws_task = asyncio.create_task(self._activity_loop())

    async def close(self) -> None:
        for task in (self._stream_task, self._ws_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    # ------------------------------------------------------------- plain HTTP
    async def request(
        self, method: str, path: str, body: Optional[bytes] = None
    ) -> tuple[int, bytes]:
        host, port, token = self._target()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), IO_TIMEOUT
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise RemoteError(
                502, f"poi-plugin-remote-view is not reachable: {exc}"
            ) from exc
        try:
            head = (
                f"{method} {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
                f"Authorization: Bearer {token}\r\nConnection: close\r\n"
            )
            if body is not None:
                head += (
                    f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                )
            writer.write(head.encode() + b"\r\n" + (body or b""))
            await writer.drain()
            status, headers = await asyncio.wait_for(_read_head(reader), IO_TIMEOUT)
            length = headers.get("content-length")
            if length is not None:
                data = await asyncio.wait_for(
                    reader.readexactly(int(length)), IO_TIMEOUT
                )
            else:
                data = await asyncio.wait_for(reader.read(MAX_FRAME_BYTES), IO_TIMEOUT)
            return status, data
        except (
            OSError,
            asyncio.TimeoutError,
            asyncio.IncompleteReadError,
            ValueError,
        ) as exc:
            raise RemoteError(
                502, f"bad answer from poi-plugin-remote-view: {exc}"
            ) from exc
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def send_input(self, events: list[dict[str, Any]]) -> None:
        status, data = await self.request(
            "POST", "/api/input", json.dumps(events).encode()
        )
        if status != 200:
            raise RemoteError(
                502, f"poi-plugin-remote-view refused the input ({status})"
            )

    async def upstream_status(self) -> dict[str, Any]:
        status, data = await self.request("GET", "/api/status")
        if status != 200:
            raise RemoteError(502, f"poi-plugin-remote-view answered {status}")
        return json.loads(data)

    async def snapshot(self) -> bytes:
        if self.last_frame and self._stream_task and not self._stream_task.done():
            return self.last_frame
        status, data = await self.request("GET", "/snapshot.jpg")
        if status != 200:
            raise RemoteError(502, f"poi-plugin-remote-view answered {status}")
        return data

    # ---------------------------------------------------------------- stream
    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        self._viewers.add(queue)
        self._idle_since = None
        if self.last_frame:
            queue.put_nowait(self.last_frame)
        if self._stream_task is None or self._stream_task.done():
            self._stream_task = asyncio.create_task(self._stream_loop())
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._viewers.discard(queue)
        if not self._viewers:
            self._idle_since = time.monotonic()

    def _keep_streaming(self) -> bool:
        if self._viewers:
            return True
        return (
            self._idle_since is not None
            and time.monotonic() - self._idle_since < STREAM_LINGER
        )

    def _deliver(self, frame: bytes) -> None:
        self.last_frame = frame
        self.frames += 1
        for queue in list(self._viewers):
            if queue.full():  # a slow viewer skips frames
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(frame)

    async def _stream_loop(self) -> None:
        while self._keep_streaming():
            try:
                await self._stream_once()
            except asyncio.CancelledError:
                raise
            except RemoteError as exc:
                self.stream_error = exc.detail
            except Exception as exc:  # noqa: BLE001 - keep retrying, report it
                self.stream_error = f"{type(exc).__name__}: {exc}"
            if self._keep_streaming():
                await asyncio.sleep(RETRY_DELAY)
        self.last_frame = None

    async def _stream_once(self) -> None:
        host, port, token = self._target()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, limit=MAX_FRAME_BYTES), IO_TIMEOUT
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise RemoteError(
                502, f"poi-plugin-remote-view is not reachable: {exc}"
            ) from exc
        try:
            writer.write(
                (
                    f"GET /stream HTTP/1.1\r\nHost: {host}:{port}\r\n"
                    f"Authorization: Bearer {token}\r\nConnection: close\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            status, _ = await asyncio.wait_for(_read_head(reader), IO_TIMEOUT)
            if status != 200:
                raise RemoteError(
                    502, f"poi-plugin-remote-view stream answered {status}"
                )
            self.stream_error = ""
            marker = b"--" + BOUNDARY
            while self._keep_streaming():
                line = await asyncio.wait_for(reader.readline(), 30)
                if not line:
                    raise RemoteError(502, "the stream ended")
                if line.strip() != marker:
                    continue
                part: dict[str, str] = {}
                while True:
                    h = await asyncio.wait_for(reader.readline(), IO_TIMEOUT)
                    if h in (b"\r\n", b"\n", b""):
                        break
                    k, _, v = h.decode("latin-1").partition(":")
                    part[k.strip().lower()] = v.strip()
                length = int(part.get("content-length", "0"))
                if not 0 < length <= MAX_FRAME_BYTES:
                    raise RemoteError(502, "bad frame length in the stream")
                self._deliver(
                    await asyncio.wait_for(reader.readexactly(length), IO_TIMEOUT)
                )
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError) as exc:
            raise RemoteError(502, f"stream broken: {type(exc).__name__}") from exc
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    # -------------------------------------------------------------- activity
    async def _activity_loop(self) -> None:
        import websockets

        while True:
            if self.ws_wanted is not None and not self.ws_wanted():
                await asyncio.sleep(1.0)
                continue
            try:
                host, port, token = self._target()
                async with websockets.connect(
                    f"ws://{host}:{port}/ws",
                    extra_headers={"Authorization": f"Bearer {token}"},
                    open_timeout=IO_TIMEOUT,
                    ping_interval=20,
                    max_size=1 << 20,
                ) as ws:
                    self.ws_connected = True
                    self.ws_error = ""
                    while True:
                        if self.ws_wanted is not None and not self.ws_wanted():
                            break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2.0)
                        except asyncio.TimeoutError:
                            continue
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if (
                            isinstance(msg, dict)
                            and msg.get("type") == "activity"
                            and self.publish
                        ):
                            self.publish(
                                {"type": "activity", "event": msg.get("event")}
                            )
            except asyncio.CancelledError:
                raise
            except RemoteError as exc:
                self.ws_error = exc.detail
            except Exception as exc:  # noqa: BLE001
                self.ws_error = f"{type(exc).__name__}: {exc}"
            finally:
                self.ws_connected = False
            await asyncio.sleep(RETRY_DELAY * 2)


async def _read_head(reader: asyncio.StreamReader) -> tuple[int, dict[str, str]]:
    line = await reader.readline()
    parts = line.decode("latin-1").split()
    if len(parts) < 2 or not parts[1].isdigit():
        raise ValueError("not an HTTP response")
    headers: dict[str, str] = {}
    while True:
        h = await reader.readline()
        if h in (b"\r\n", b"\n", b""):
            break
        k, _, v = h.decode("latin-1").partition(":")
        headers[k.strip().lower()] = v.strip()
    return int(parts[1]), headers


# ---------------------------------------------------------------------- #
@dataclass
class Lease:
    key: str  # session id, or "bearer" for a script with the token
    user: str
    since: float
    seen: float  # last heartbeat (monotonic)
    paused_kcauto: bool  # this lease paused kcauto, so giving it back may continue it
    since_wall: float = field(default_factory=time.time)


class OperateLease:
    def __init__(
        self,
        runner_getter: Callable[[], Any],
        *,
        is_external: Callable[[], bool],
        restart: Callable[[], Awaitable[Any]],
        publish: Callable[[dict[str, Any]], None],
        log: Callable[[str], None],
        timeout: float = 60.0,
        grace: float = 15.0,
    ) -> None:
        self._runner = runner_getter
        self._is_external = is_external
        self._restart = restart
        self._publish = publish
        self._log = log
        self.timeout = timeout
        self.grace = grace
        self.lease: Optional[Lease] = None
        self._sockets: dict[str, int] = {}
        self._gone_since: Optional[float] = None
        self._task: Optional[asyncio.Task] = None
        self.lock = asyncio.Lock()

    # ------------------------------------------------------------ queries
    def held_by(self, key: Optional[str]) -> bool:
        return self.lease is not None and key is not None and self.lease.key == key

    @property
    def active(self) -> bool:
        return self.lease is not None

    def info(self, key: Optional[str] = None) -> dict[str, Any]:
        lease = self.lease
        return {
            "mode": "operate" if lease else "view",
            "holder": lease.user if lease else None,
            "mine": self.held_by(key),
            "since": lease.since_wall if lease else None,
            "paused_kcauto": lease.paused_kcauto if lease else False,
            "timeout": self.timeout,
        }

    def _changed(self) -> None:
        self._publish({"type": "lease", **self.info()})

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._watch())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def socket_opened(self, key: Optional[str]) -> None:
        if key:
            self._sockets[key] = self._sockets.get(key, 0) + 1
            if self.held_by(key):
                self._gone_since = None

    def socket_closed(self, key: Optional[str]) -> None:
        if key and key in self._sockets:
            self._sockets[key] -= 1
            if self._sockets[key] <= 0:
                del self._sockets[key]
                if self.held_by(key):
                    self._gone_since = time.monotonic()

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            lease = self.lease
            if lease is None:
                continue
            now = time.monotonic()
            if now - lease.seen > self.timeout:
                await self.release(lease.key, "continue", reason="no heartbeat")
            elif (
                lease.key != "bearer"
                and self._gone_since is not None
                and now - self._gone_since > self.grace
            ):
                await self.release(lease.key, "continue", reason="the page went away")

    # ------------------------------------------------------------ actions
    async def acquire(self, key: str, user: str) -> dict[str, Any]:
        async with self.lock:
            if self.lease is not None and self.lease.key != key:
                raise RemoteError(409, f"'{self.lease.user}' is operating the game")
            if self.lease is not None:  # already mine
                self.lease.seen = time.monotonic()
                return self.info(key)
            if self._is_external():
                raise RemoteError(
                    409,
                    "a kcauto started outside this server is running; stop it first",
                )
            runner = self._runner()
            paused = False
            if runner.state.value == "running":
                if not runner.pause():
                    raise RemoteError(500, "could not pause kcauto")
                paused = True
            now = time.monotonic()
            self.lease = Lease(
                key=key, user=user, since=now, seen=now, paused_kcauto=paused
            )
            # the page-gone timer starts when its WebSocket closes; the heartbeat covers the rest
            self._gone_since = None
            self._log(
                f"Web UI: '{user}' operates the game"
                + (" (kcauto paused)" if paused else "")
            )
            self._changed()
            return self.info(key)

    def heartbeat(self, key: Optional[str]) -> bool:
        if not self.held_by(key):
            return False
        self.lease.seen = time.monotonic()
        return True

    async def release(
        self, key: Optional[str], then: str = "continue", *, reason: str = ""
    ) -> dict[str, Any]:
        """then: "continue" (resume kcauto if this lease paused it), "restart", or "keep"."""
        if then not in ("continue", "restart", "keep"):
            raise RemoteError(422, "then must be continue, restart or keep")
        async with self.lock:
            lease = self.lease
            if lease is None or lease.key != key:
                raise RemoteError(409, "you are not operating the game")
            self.lease = None
            self._gone_since = None
            runner = self._runner()
            note = ""
            if then == "continue" and lease.paused_kcauto:
                if runner.state.value == "paused" and runner.resume():
                    note = "kcauto continues"
            elif then == "restart":
                note = "kcauto restarting"
            elif then == "keep" and runner.state.value == "paused":
                note = "kcauto stays paused"
            self._log(
                f"Web UI: '{lease.user}' back to view mode"
                + (f" ({reason})" if reason else "")
                + (f"; {note}" if note else "")
            )
            self._changed()
        if then == "restart":
            await self._restart()
        return self.info(key)
