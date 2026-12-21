"""Detached kcauto launcher for the web UI (Linux / macOS: needs ``os.mkfifo``).

``cui.runner.Runner`` keeps kcauto as a child process wired to pipes, so kcauto dies with the
server. ``DetachedRunner`` has the same interface (state / pid / pause / resume / stop /
send_enter / sample / on_log / on_state) but starts kcauto so that it outlives the server:

  * its own session (``start_new_session``): signals sent to the server do not reach it;
  * stdout and stderr go to a file, ``data/temp/web/kcauto.<config>.out``, which the server tails;
  * stdin is a named pipe, ``data/temp/web/kcauto.<config>.stdin``, opened read-write by
    kcauto, so it never sees end-of-file while nobody writes; "Press Enter" writes a newline
    to it without blocking (``O_NONBLOCK``; a missing pipe or one without a reader fails);
  * a pid file, ``data/temp/web/kcauto.<config>.json`` (pid, create_time, command, output,
    pipe, log), lets a restarted server take kcauto over again (``attach``).

Safety: a process is only signalled (pause / resume / stop) when both its pid and its
create_time match the pid file, so a reused pid is never touched. A pid file that does not
match is reported and set aside, nothing is signalled.

The command is the same as the CUI's (``python kcauto --cli --cfg <config>``, ``PYTHONUNBUFFERED``),
so kcauto behaves as when run by hand with ``python -u kcauto --cfg <config>``; its log goes to
``log/`` as usual. ``find_running_kcauto`` refuses a start while another kcauto runs (one that
has ``kcauto`` and ``--cfg`` on its command line, or anything listening on kcauto's API port).
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import psutil

from cui.runner import (
    LOG_OUTPUT,
    LOG_SYSTEM,
    PROMPT,
    ProcSample,
    RunState,
    StartError,
    build_command,
)

KCAUTO_API_PORT = (
    9223  # kcauto's webhook server (the poi forwarder posts game API here)
)
TAIL_INTERVAL = 0.3  # seconds between output reads
WATCH_INTERVAL = 1.0  # seconds between liveness checks
BACKFILL_BYTES = 256 * 1024  # output read back into the log buffer when taking over
CREATE_TIME_SLACK = (
    0.05  # seconds; psutil's create_time is derived from boot time + ticks
)
# kcauto's Log.init() may delete this tracked placeholder; put it back after a run
PLACEHOLDER_LOG = "log/01-11-1995-00-00-00.log"


def supported() -> bool:
    return hasattr(os, "mkfifo") and not sys.platform.startswith("win")


# ---------------------------------------------------------------------- #
def _is_kcauto_cmdline(cmdline: Sequence[str]) -> bool:
    """A kcauto process: ``python [-u] kcauto ... --cfg X`` or the packaged binary."""
    has_cfg = "--cfg" in cmdline
    for part in cmdline[:3]:
        name = os.path.basename(part.rstrip("/"))
        if name in ("kcauto", "kcauto_custom", "kcauto_custom.exe", "__main__.py"):
            if name == "__main__.py" and "kcauto" not in part:
                continue
            return has_cfg or name != "kcauto"
    return False


def find_running_kcauto(
    *, exclude: Sequence[int] = (), api_port: Optional[int] = KCAUTO_API_PORT
) -> Optional[str]:
    """A description of a kcauto that is already running, or None."""
    me = os.getpid()
    for proc in psutil.process_iter(["pid", "cmdline", "status"]):
        try:
            info = proc.info
            if info["pid"] in exclude or info["pid"] == me:
                continue
            if info["status"] == psutil.STATUS_ZOMBIE:
                continue
            cmdline = info["cmdline"] or []
            if _is_kcauto_cmdline(cmdline):
                return f"pid {info['pid']}: {shlex.join(cmdline)[:200]}"
        except psutil.Error:
            continue
    if api_port:
        try:
            conns = psutil.net_connections(kind="tcp")
        except (psutil.Error, OSError):
            conns = []
        for conn in conns:
            if (
                conn.status == psutil.CONN_LISTEN
                and conn.laddr
                and conn.laddr.port == api_port
            ):
                return f"port {api_port} is already in use" + (
                    f" (pid {conn.pid})" if conn.pid else ""
                )
    return None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------------- #
class DetachedRunner:
    detached = True

    def __init__(
        self,
        *,
        cwd: str | os.PathLike | None = None,
        config_name: str = "config_cui",
        debug: bool = False,
        command_builder: Callable[[], tuple[Sequence[str], str]] | None = None,
        env: dict[str, str] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        on_state: Callable[[RunState, bool], None] | None = None,
        stop_timeout: float = 5.0,
        state_dir: str | os.PathLike | None = None,
        api_port: Optional[int] = KCAUTO_API_PORT,
        conflict_check: Callable[[Sequence[int]], Optional[str]] | None = None,
        restore_placeholder: bool = True,
    ) -> None:
        self.cwd = os.fspath(cwd) if cwd is not None else os.getcwd()
        self.config_name = config_name
        self.debug = debug
        self.on_log = on_log
        self.on_state = on_state
        self.stop_timeout = stop_timeout
        self._command_builder = command_builder
        self._extra_env = env or {}
        self.api_port = api_port
        self._conflict_check = conflict_check
        self.restore_placeholder = restore_placeholder

        base = Path(state_dir) if state_dir else Path(self.cwd, "data", "temp", "web")
        self.state_dir = base
        self.pid_file = base / f"kcauto.{config_name}.json"
        self.output_path = base / f"kcauto.{config_name}.out"
        self.fifo_path = base / f"kcauto.{config_name}.stdin"

        self._ps: Optional[psutil.Process] = None
        self._popen: Optional[subprocess.Popen] = None
        self._meta: dict[str, Any] = {}
        self._paused = False
        self._waiting = False
        self._stopping = False
        self._adopted = False
        self._offset = 0
        self._partial = b""
        self._tasks: list[asyncio.Task] = []
        self._last_emitted: tuple[RunState, bool] | None = None
        self.log_path: Optional[str] = None

    # ------------------------------------------------------------------ #
    # state
    # ------------------------------------------------------------------ #
    def _alive(self) -> bool:
        ps = self._ps
        if ps is None:
            return False
        if self._popen is not None and self._popen.poll() is not None:
            return False
        try:
            return ps.is_running() and ps.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False

    @property
    def is_alive(self) -> bool:
        return self._alive()

    @property
    def state(self) -> RunState:
        if not self.is_alive:
            return RunState.STOPPED
        return RunState.PAUSED if self._paused else RunState.RUNNING

    @property
    def waiting_enter(self) -> bool:
        return self.is_alive and self._waiting

    @property
    def pid(self) -> Optional[int]:
        return self._ps.pid if self.is_alive else None

    def info(self) -> dict[str, Any]:
        """Extra details for the UI: where the output and the log are."""
        alive = self.is_alive
        return {
            "detached": True,
            "adopted": alive and self._adopted,
            "output_path": str(self.output_path),
            "log_path": self._find_log() if alive or self.log_path else None,
            "started_at": self._meta.get("started_at") if alive else None,
        }

    def _emit_state(self) -> None:
        current = (self.state, self.waiting_enter)
        if current == self._last_emitted:
            return
        self._last_emitted = current
        if self.on_state:
            self.on_state(*current)

    def _log(self, kind: str, text: str) -> None:
        if self.on_log:
            self.on_log(kind, text)

    # ------------------------------------------------------------------ #
    # taking over after a server restart
    # ------------------------------------------------------------------ #
    async def attach(self) -> bool:
        """Take over a kcauto started by an earlier server. True when one was taken over."""
        if self.is_alive:
            return True
        try:
            with open(self.pid_file, encoding="utf-8") as f:
                meta = json.load(f)
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as exc:
            self._log(LOG_SYSTEM, f"Cannot read {self.pid_file.name}: {exc}")
            return False
        pid = meta.get("pid")
        ps, reason = self._verify(meta)
        if ps is None:
            self._log(
                LOG_SYSTEM,
                f"Not taking over pid {pid} from {self.pid_file.name}: {reason}; "
                "nothing was signalled",
            )
            self._set_aside()
            self._after_exit()
            return False
        self._ps = ps
        self._popen = None
        self._meta = meta
        self._adopted = True
        self._stopping = False
        self.log_path = meta.get("log")
        try:
            self._paused = ps.status() == psutil.STATUS_STOPPED
            ps.cpu_percent(None)
        except psutil.Error:
            self._paused = False
        self._backfill()
        self._start_tasks()
        self._log(
            LOG_SYSTEM,
            f"Took over kcauto pid {pid} (started {meta.get('started_at', '?')})"
            + (" — it is paused" if self._paused else ""),
        )
        self._emit_state()
        return True

    @staticmethod
    def _verify(meta: dict[str, Any]) -> tuple[Optional[psutil.Process], str]:
        pid = meta.get("pid")
        created = meta.get("create_time")
        if not isinstance(pid, int) or not isinstance(created, (int, float)):
            return None, "the pid file is incomplete"
        try:
            ps = psutil.Process(pid)
            if ps.status() == psutil.STATUS_ZOMBIE:
                return None, "it has exited"
            if abs(ps.create_time() - created) > CREATE_TIME_SLACK:
                return None, "that pid now belongs to another process"
            command = meta.get("command")
            if command and ps.cmdline() != command:
                return None, "its command line does not match"
        except psutil.NoSuchProcess:
            return None, "it is no longer running"
        except psutil.Error as exc:
            return None, f"cannot inspect it ({exc})"
        return ps, ""

    def _owned(self) -> bool:
        """The process we hold is still the one in the pid file (never signal anything else)."""
        ps = self._ps
        if ps is None or not self._meta:
            return False
        check, _ = self._verify({**self._meta, "pid": ps.pid})
        return check is not None

    def _set_aside(self) -> None:
        try:
            os.replace(
                self.pid_file, self.pid_file.with_name(self.pid_file.name + ".stale")
            )
        except OSError:
            pass

    def _backfill(self) -> None:
        try:
            size = self.output_path.stat().st_size
        except OSError:
            self._offset = 0
            return
        start = max(size - BACKFILL_BYTES, 0)
        try:
            with open(self.output_path, "rb") as f:
                f.seek(start)
                data = f.read(size - start)
        except OSError:
            data = b""
        self._offset = start + len(data)
        lines = data.split(b"\n")
        if start > 0 and lines:
            lines = lines[1:]  # drop the cut first line
        self._partial = lines.pop() if lines else b""
        last = ""
        for raw in lines:
            line = raw.decode("utf-8", "replace").rstrip("\r")
            if line.strip():
                self._log(LOG_OUTPUT, line)
                last = line
        self._waiting = PROMPT in last

    # ------------------------------------------------------------------ #
    # start / stop
    # ------------------------------------------------------------------ #
    def _build(self) -> tuple[Sequence[str], str]:
        if self._command_builder is not None:
            return self._command_builder()
        return build_command(self.cwd, config_name=self.config_name, debug=self.debug)

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.update(self._extra_env)
        return env

    def conflict(self) -> Optional[str]:
        """Why a start would clash with another kcauto, or None."""
        exclude = [self._ps.pid] if self._ps is not None else []
        if self._conflict_check is not None:
            return self._conflict_check(exclude)
        return find_running_kcauto(exclude=exclude, api_port=self.api_port)

    async def start(self) -> bool:
        if self.is_alive:
            return False
        if not supported():
            self._log(
                LOG_SYSTEM, "Cannot start kcauto: detached mode needs Linux or macOS"
            )
            return False
        clash = await asyncio.to_thread(self.conflict)
        if clash:
            self._log(
                LOG_SYSTEM, f"Cannot start kcauto: another kcauto is running ({clash})"
            )
            return False
        try:
            command, note = self._build()
        except StartError as exc:
            self._log(LOG_SYSTEM, f"Cannot start kcauto: {exc}")
            return False
        self._log(LOG_SYSTEM, note)
        try:
            popen = await asyncio.to_thread(self._spawn, list(command))
        except OSError as exc:
            self._log(LOG_SYSTEM, f"Failed to start: {exc}")
            return False
        self._popen = popen
        self._adopted = False
        self._paused = False
        self._waiting = False
        self._stopping = False
        self._offset = 0
        self._partial = b""
        self.log_path = None
        self._start_tasks()
        self._log(
            LOG_SYSTEM,
            f"kcauto started detached: pid {popen.pid}, output {self.output_path}",
        )
        self._emit_state()
        return True

    def _spawn(self, command: list[str]) -> subprocess.Popen:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.fifo_path)
        os.mkfifo(self.fifo_path, 0o600)
        # O_RDWR: kcauto itself counts as a writer, so its stdin never reads end-of-file
        stdin_fd = os.open(self.fifo_path, os.O_RDWR)
        if self.output_path.exists():
            os.replace(
                self.output_path,
                self.output_path.with_name(self.output_path.name + ".1"),
            )
        out_fd = os.open(self.output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        started = time.time()
        try:
            popen = subprocess.Popen(
                command,
                cwd=self.cwd,
                env=self._env(),
                stdin=stdin_fd,
                stdout=out_fd,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            os.close(stdin_fd)
            os.close(out_fd)
        ps = psutil.Process(popen.pid)
        try:
            created = ps.create_time()
            ps.cpu_percent(None)
        except psutil.Error:
            created = started
        self._ps = ps
        self._meta = {
            "pid": popen.pid,
            "create_time": created,
            "command": command,
            "cwd": self.cwd,
            "config_name": self.config_name,
            "output": str(self.output_path),
            "stdin": str(self.fifo_path),
            "log": None,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)),
            "started_ts": started,
            "server_pid": os.getpid(),
        }
        _write_json(self.pid_file, self._meta)
        return popen

    async def stop(self) -> bool:
        """End kcauto (and its children). Returns False when it was not running."""
        if not self.is_alive:
            return False
        if not self._owned():
            self._log(
                LOG_SYSTEM, "Not stopping: the process no longer matches the pid file"
            )
            self._forget()
            return False
        self._stopping = True
        ps = self._ps
        await asyncio.to_thread(self._kill, ps)
        self._finish(None)
        return True

    def _kill(self, ps: psutil.Process) -> None:
        try:
            procs = ps.children(recursive=True) + [ps]
        except psutil.Error:
            procs = [ps]
        for proc in procs:
            try:
                proc.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(procs, timeout=self.stop_timeout)
        if self._popen is not None:
            try:
                self._popen.wait(timeout=self.stop_timeout)
            except subprocess.TimeoutExpired:
                pass

    async def restart(self) -> bool:
        if await self.stop():
            self._log(LOG_SYSTEM, "kcauto restarting")
        return await self.start()

    def kill_now(self) -> None:
        """Never kills a detached kcauto: it is meant to outlive the server."""

    async def detach(self) -> None:
        """The server is shutting down: stop watching, leave kcauto running."""
        for task in self._tasks:
            task.cancel()
        self._tasks = []

    # ------------------------------------------------------------------ #
    # pause / resume
    # ------------------------------------------------------------------ #
    def pause(self) -> bool:
        if not self.is_alive or self._paused or not self._owned():
            return False
        try:
            self._ps.suspend()
        except psutil.Error as exc:
            self._log(LOG_SYSTEM, f"Pause failed: {exc}")
            return False
        self._paused = True
        self._log(LOG_SYSTEM, "kcauto paused")
        self._emit_state()
        return True

    def resume(self) -> bool:
        if not self.is_alive or not self._paused or not self._owned():
            return False
        try:
            self._ps.resume()
        except psutil.Error as exc:
            self._log(LOG_SYSTEM, f"Resume failed: {exc}")
            return False
        self._paused = False
        self._log(LOG_SYSTEM, "kcauto resumed")
        self._emit_state()
        return True

    def toggle_pause(self) -> Optional[bool]:
        if not self.is_alive:
            return None
        if self._paused:
            self.resume()
        else:
            self.pause()
        return self._paused

    # ------------------------------------------------------------------ #
    # waiting for Enter
    # ------------------------------------------------------------------ #
    async def send_enter(self) -> bool:
        if not self.waiting_enter:
            return False
        try:
            fd = os.open(self.fifo_path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as exc:
            reason = "no reader" if exc.errno == errno.ENXIO else exc.strerror
            self._log(
                LOG_SYSTEM,
                f"Cannot send Enter to kcauto ({self.fifo_path.name}: {reason})",
            )
            return False
        try:
            os.write(fd, b"\n")
        except OSError as exc:
            self._log(LOG_SYSTEM, f"Cannot send Enter to kcauto: {exc.strerror}")
            return False
        finally:
            os.close(fd)
        self._waiting = False
        self._emit_state()
        return True

    # ------------------------------------------------------------------ #
    # sampling
    # ------------------------------------------------------------------ #
    def sample(self) -> Optional[ProcSample]:
        ps = self._ps
        if ps is None or not self.is_alive:
            return None
        try:
            with ps.oneshot():
                return ProcSample(
                    pid=ps.pid,
                    uptime=max(time.time() - ps.create_time(), 0.0),
                    cpu=ps.cpu_percent(None),
                    rss=ps.memory_info().rss,
                )
        except psutil.Error:
            return None

    # ------------------------------------------------------------------ #
    # watching output and liveness
    # ------------------------------------------------------------------ #
    def _start_tasks(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks = [asyncio.create_task(self._watch())]

    async def _watch(self) -> None:
        last_check = 0.0
        while True:
            self._read_output()
            now = time.monotonic()
            if now - last_check >= WATCH_INTERVAL:
                last_check = now
                if self.log_path is None:
                    self._find_log()
                if self._ps is not None and not self._alive():
                    self._read_output()
                    self._finish(self._exit_code())
                    return
            await asyncio.sleep(TAIL_INTERVAL)

    def _read_output(self) -> None:
        try:
            with open(self.output_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size < self._offset:  # replaced by a newer run
                    self._offset = 0
                f.seek(self._offset)
                data = f.read(size - self._offset)
        except OSError:
            return
        if not data:
            return
        self._offset += len(data)
        lines = (self._partial + data).split(b"\n")
        self._partial = lines.pop()
        for raw in lines:
            line = raw.decode("utf-8", "replace").rstrip("\r")
            if not line.strip():
                continue
            self._log(LOG_OUTPUT, line)
            if PROMPT in line and not self._waiting:
                self._waiting = True
                self._emit_state()
        if PROMPT.encode() in self._partial and not self._waiting:
            # input() prints the prompt line before reading, normally with its newline
            self._waiting = True
            self._emit_state()

    def _exit_code(self) -> Optional[int]:
        if self._popen is not None:
            return self._popen.poll()
        return None

    def _find_log(self) -> Optional[str]:
        """kcauto's log file for this run: the newest ``log/*.log`` written since it started."""
        if self.log_path:
            return self.log_path
        started = self._meta.get("started_ts")
        if started is None and self._ps is not None:
            with contextlib.suppress(psutil.Error):
                started = self._ps.create_time()
        if started is None:
            return None
        best = None
        try:
            for entry in os.scandir(os.path.join(self.cwd, "log")):
                if not entry.name.endswith(".log") or entry.name.startswith(
                    "01-11-1995"
                ):
                    continue
                mtime = entry.stat().st_mtime
                if mtime >= started - 2 and (best is None or mtime > best[0]):
                    best = (mtime, entry.path)
        except OSError:
            return None
        if best is None:
            return None
        self.log_path = os.path.relpath(best[1], self.cwd)
        if self._meta and self.pid_file.exists():
            self._meta["log"] = self.log_path
            with contextlib.suppress(OSError):
                _write_json(self.pid_file, self._meta)
        return self.log_path

    def _forget(self) -> None:
        self._ps = None
        self._popen = None
        self._paused = False
        self._waiting = False
        self._emit_state()

    def _finish(self, code: Optional[int]) -> None:
        if self._ps is None:
            return
        stopping = self._stopping
        pid = self._ps.pid
        self._ps = None
        self._popen = None
        self._paused = False
        self._waiting = False
        self._stopping = False
        for task in self._tasks:
            if task is not asyncio.current_task():
                task.cancel()
        self._tasks = []
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.pid_file)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.fifo_path)
        self._after_exit()
        if stopping:
            self._log(LOG_SYSTEM, "kcauto stopped")
        else:
            self._log(
                LOG_SYSTEM,
                f"kcauto exited (pid {pid}"
                + (f", exit code {code})" if code is not None else ")"),
            )
        self._emit_state()

    def _after_exit(self) -> None:
        """Put back the tracked placeholder log that kcauto's Log.init() may delete."""
        if not self.restore_placeholder:
            return
        placeholder = os.path.join(self.cwd, PLACEHOLDER_LOG)
        if os.path.exists(placeholder) or not os.path.isdir(
            os.path.join(self.cwd, "log")
        ):
            return
        try:
            subprocess.run(
                ["git", "checkout", "--", PLACEHOLDER_LOG],
                cwd=self.cwd,
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
