"""Reports what kcauto is doing to poi-plugin-remote-view, whose viewer page
draws it on top of the game stream: which asset kcauto looks for and where,
what it is about to click or drag, and the current module.

Reporting is best effort and never gets in kcauto's way:
- events go into a small queue and a background thread POSTs them in batches
  to http://127.0.0.1:38600/api/activity, a separate connection from the
  interaction service on 38591;
- the token is read from poi's config.cson (plugin.remoteView.token); when
  there is no token or the plugin does not answer, reporting stays quiet and
  tries again later;
- an event identical to one sent within the last second is dropped, so an
  exists() polled in a loop costs nothing while its answer stays the same;
- nothing here captures the screen or changes what the wrapped calls return
  or raise.

Set the environment variable KCAUTO_ACTIVITY=0 to turn it off.
KCAUTO_ACTIVITY_URL overrides the plugin address (e.g. http://127.0.0.1:38610
for a test server) and KCAUTO_ACTIVITY_TOKEN the token.
"""

import functools
import inspect
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque

ENV_SWITCH = "KCAUTO_ACTIVITY"
ENV_URL = "KCAUTO_ACTIVITY_URL"
ENV_TOKEN = "KCAUTO_ACTIVITY_TOKEN"
DEFAULT_PORT = 38600

FLUSH_INTERVAL = 0.2  # seconds between batches: at most 5 requests a second
MAX_BATCH = 50  # the plugin accepts at most 50 events a request
QUEUE_SIZE = 200  # oldest events are dropped beyond this
REPEAT_WINDOW = 1.0  # identical events within this many seconds are dropped
RETRY_AFTER = 30.0  # quiet period after the plugin did not answer
REQUEST_TIMEOUT = 0.5


def poi_config_path():
    """Path of poi's config.cson for this OS."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
        return os.path.join(base, "poi", "config.cson")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/poi/config.cson")
    base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(base, "poi", "config.cson")


def read_poi_settings(path=None):
    """Returns {"token", "host", "port"} from the remoteView block of poi's
    config.cson; missing values are None. Never raises."""
    settings = {"token": None, "host": None, "port": None}
    try:
        with open(path or poi_config_path(), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return settings
    indent = None
    for line in lines:
        if indent is None:
            m = re.match(r"^(\s*)remoteView:\s*$", line)
            if m:
                indent = len(m.group(1))
            continue
        if line.strip() == "":
            continue
        if len(line) - len(line.lstrip()) <= indent:
            break  # end of the remoteView block
        m = re.match(r"^\s*(token|host|port):\s*['\"]?([^'\"\s]+)['\"]?\s*$", line)
        if m:
            settings[m.group(1)] = m.group(2)
    if settings["port"] is not None:
        try:
            settings["port"] = int(settings["port"])
        except ValueError:
            settings["port"] = None
    return settings


class ActivityReporter(object):
    def __init__(self):
        self._lock = threading.Lock()
        self._queue = deque(maxlen=QUEUE_SIZE)
        self._recent = {}
        self._thread = None
        self._url = None
        self._token = None
        self._quiet_until = 0.0
        self.enabled = os.environ.get(ENV_SWITCH, "1").strip().lower() not in (
            "0",
            "off",
            "false",
            "no",
        )

    # ------------------------------------------------------------------ #
    def active(self):
        """Cheap check the wrappers make before doing any work."""
        return self.enabled and time.monotonic() >= self._quiet_until

    def emit(self, event):
        if not self.active():
            return
        now = time.monotonic()
        key = json.dumps(
            {k: v for k, v in event.items() if k != "ms"}, sort_keys=True
        )
        with self._lock:
            if now - self._recent.get(key, -REPEAT_WINDOW) < REPEAT_WINDOW:
                return
            self._recent[key] = now
            if len(self._recent) > 256:
                self._recent = {
                    k: t for k, t in self._recent.items() if now - t < REPEAT_WINDOW
                }
            self._queue.append(event)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="activity-reporter", daemon=True
                )
                self._thread.start()

    # ------------------------------------------------------------------ #
    def _resolve(self):
        """Finds the plugin address and token; False when there is none."""
        settings = read_poi_settings()
        token = os.environ.get(ENV_TOKEN) or settings["token"]
        if not token:
            return False
        url = os.environ.get(ENV_URL)
        if not url:
            host = settings["host"] or "127.0.0.1"
            if host in ("0.0.0.0", "::"):
                host = "127.0.0.1"
            url = f"http://{host}:{settings['port'] or DEFAULT_PORT}"
        self._url = url.rstrip("/") + "/api/activity"
        self._token = token
        return True

    def _go_quiet(self):
        with self._lock:
            self._queue.clear()
            self._quiet_until = time.monotonic() + RETRY_AFTER
        self._token = None  # read again next time, it may have been regenerated

    def _run(self):
        while True:
            time.sleep(FLUSH_INTERVAL)
            with self._lock:
                batch = [
                    self._queue.popleft()
                    for _ in range(min(MAX_BATCH, len(self._queue)))
                ]
            if not batch:
                continue
            if self._token is None and not self._resolve():
                self._go_quiet()
                continue
            try:
                request = urllib.request.Request(
                    self._url,
                    data=json.dumps(batch).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + self._token,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as res:
                    res.read()
            except (urllib.error.URLError, OSError, ValueError):
                self._go_quiet()


reporter = ActivityReporter()


# ---------------------------------------------------------------------- #
# helpers for the wrappers
def _rect(r):
    try:
        return {"x": int(r.x), "y": int(r.y), "w": int(r.w), "h": int(r.h)}
    except (AttributeError, TypeError, ValueError):
        return None


def _center(rect):
    """Center of a rectangle dict from _rect."""
    if not rect:
        return None
    return {"x": rect["x"] + rect["w"] // 2, "y": rect["y"] + rect["h"] // 2}


def _asset_name(asset):
    """'nav|sortie.png' or a full asset path -> 'nav/sortie.png'."""
    if not isinstance(asset, str):
        return None
    if "|" in asset:
        return asset.replace("|", "/")
    parts = os.path.normpath(asset).split(os.sep)
    return "/".join(parts[-2:])


def _describe_region(region):
    """Region fields for an event: its rectangle and a readable name."""
    import util.coordinate_system as coordinate_system

    fields = {}
    if isinstance(region, str):
        fields["name"] = region
    elif isinstance(getattr(region, "name", None), str):
        fields["asset"] = _asset_name(region.name)
    try:
        rect = _rect(coordinate_system.coor.get_region(region))
    except Exception:
        rect = None
    if rect:
        fields["region"] = rect
    return fields


def _safe(fn, *args):
    try:
        fn(*args)
    except Exception:
        pass


def report_activity(kind):
    """Decorator for KCAuto's find / exists / wait / wait_vanish / click / drag.
    It reports the call and passes arguments, results and exceptions through
    unchanged."""

    def decorator(fn):
        signature = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not reporter.active():
                return fn(*args, **kwargs)
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                a = bound.arguments
            except TypeError:
                return fn(*args, **kwargs)

            if kind in ("click", "drag"):
                _safe(_report_intent, kind, a)
                return fn(*args, **kwargs)

            event = {"type": kind, "asset": _asset_name(a.get("asset"))}
            _safe(lambda: event.update(_describe_region(a.get("region"))))
            if a.get("cached"):
                event["cached"] = True
            started = time.monotonic()
            if kind in ("wait", "wait_vanish"):
                _safe(reporter.emit, dict(event, phase="start"))
            try:
                result = fn(*args, **kwargs)
            except Exception:
                _safe(_report_result, kind, event, False, None, started)
                raise
            _safe(_report_result, kind, event, bool(result), result, started)
            return result

        return wrapper

    return decorator


def _report_intent(kind, a):
    if kind == "click":
        event = {"type": "click"}
        event.update(_describe_region(a.get("region")))
        center = _center(event.get("region"))
        if center:
            event["target"] = center
    else:
        start = _describe_region(a.get("start_region"))
        end = _describe_region(a.get("end_region"))
        event = {"type": "drag", **start}
        center = _center(start.get("region"))
        if center:
            event["target"] = center
        end_center = _center(end.get("region"))
        if end_center:
            event["end"] = end_center
    reporter.emit(event)


def _report_result(kind, event, found, result, started):
    event = dict(event, result=found)
    if kind in ("wait", "wait_vanish"):
        event["phase"] = "end"
        event["ms"] = int((time.monotonic() - started) * 1000)
    if found and kind in ("find", "wait"):
        match = _rect(result)
        if match:
            event["match"] = match
    reporter.emit(event)


def report_module(phase):
    """Called when kcauto switches module (status phase)."""
    _safe(reporter.emit, {"type": "module", "name": str(phase)})
