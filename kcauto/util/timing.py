"""Timing log: find out which operations cost the most time.

Off by default. KCAUTO_TIMING=1 turns it on; KCAUTO_TIMING_MIN (seconds,
default 1.5) is the threshold for per-call lines. When off, timed() returns
the decorated function itself and every other entry point returns at once,
so behaviour and output are exactly as before.

Lines go to the log file only (not the console), one record per line:

    [TIMING][2026-12-21 14:35:40] kind=wait sec=4.21 depth=0 phase=combat region=lower_right asset=global/sortie_select found=1
    [TIMING][...] kind=nav sec=3.10 depth=0 phase=expedition from=home to=expedition clicks=2
    [TIMING][...] kind=loop loop=3 sec=95.20 ph_expedition=30.10 ... k_find=12/8.30/2.10
    [TIMING][...] kind=exp_return fleet=3 api=15:01:46 predicted=15:01:16 received=15:01:20 early_vs_api=26.0 after_predict=4.0 misses=0

depth counts enclosing timed calls (wait inside wait_and_click has depth 1),
so totals should use depth=0 only. Loop lines carry per-kind totals for all
calls, threshold or not (k_<kind>=count/total/max). tool/timing_report.py
parses these lines.
"""

from __future__ import annotations

import functools
import os
import sys
from datetime import datetime
from time import monotonic

ENABLED = os.environ.get("KCAUTO_TIMING", "").strip().lower() in (
    "1", "true", "yes", "on"
)
try:
    MIN_SEC = float(os.environ.get("KCAUTO_TIMING_MIN", "1.5"))
except ValueError:
    MIN_SEC = 1.5

# kinds logged on every call, whatever their duration
ALWAYS = {"nav", "page"}
# kinds whose calls collect note() values (e.g. nav "from")
NOTE_KINDS = {"nav", "page"}

_stack = []  # open timed calls: [kind, clicks_at_start, notes]
_clicks = 0
_phase = None
_phase_start = None
_loop_no = 0
_loop_start = None
_loop_phases = {}
_loop_kinds = {}  # kind -> [count, total, max]
_exp_predicted = {}  # fleet_id -> [api_time, predicted_wall, misses]


# -- output -------------------------------------------------------------------
def _fmt(v):
    if isinstance(v, float):
        return f"{v:.2f}"
    s = str(v)
    return s.replace(" ", "_") if s else "-"


def emit(kind, **fields):
    if not ENABLED:
        return
    parts = [f"kind={kind}"] + [f"{k}={_fmt(v)}" for k, v in fields.items()]
    try:
        from util.logger import Log

        if Log.log_file is None:
            return
        Log.log_file.write(f"[TIMING]{Log._log_format(' '.join(parts))}\n")
        Log.log_file.flush()
    except Exception:
        pass


# -- labels -------------------------------------------------------------------
def region_name(region):
    if isinstance(region, str):
        return region
    try:
        import util.coordinate_system as cs

        for key, r in cs.coor.r.items():
            if r is region:
                return key
    except Exception:
        pass
    try:
        return f"{int(region.x)},{int(region.y)},{int(region.w)},{int(region.h)}"
    except Exception:
        return type(region).__name__


def asset_name(asset):
    if not isinstance(asset, str):
        return None
    name = asset.replace("|", "/")
    return name[:-4] if name.endswith(".png") else name


def caller_name(depth=2):
    """module.function of the frame `depth` levels above the caller."""
    try:
        f = sys._getframe(depth)
        mod = os.path.splitext(os.path.basename(f.f_code.co_filename))[0]
        return f"{mod}.{f.f_code.co_name}"
    except Exception:
        return "?"


def kca_label(args, kwargs):
    """Label for Kca methods called as (self, region, asset, ...)."""
    out = {}
    region = args[1] if len(args) > 1 else kwargs.get("region")
    if region is not None:
        out["region"] = region_name(region)
    asset = args[2] if len(args) > 2 else kwargs.get("asset")
    name = asset_name(asset)
    if name:
        out["asset"] = name
    return out


def region_label(args, kwargs):
    region = args[1] if len(args) > 1 else kwargs.get("region")
    return {"region": region_name(region)} if region is not None else {}


# -- decorator ----------------------------------------------------------------
def timed(kind, label=None, caller=False):
    """Time the decorated call. label(args, kwargs) -> dict of extra fields
    (only evaluated when a line is written). caller=True adds who called."""

    def deco(fn):
        if not ENABLED:
            return fn

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            global _clicks
            rec = [kind, _clicks, {}]
            _stack.append(rec)
            t0 = monotonic()
            result, ok = None, 0
            try:
                result = fn(*args, **kwargs)
                ok = 1
                return result
            finally:
                sec = monotonic() - t0
                _stack.pop()
                _account(kind, sec)
                if kind in ALWAYS or sec >= MIN_SEC:
                    fields = {"sec": sec, "depth": len(_stack), "phase": _phase}
                    if caller:
                        fields["caller"] = caller_name(2)
                    if label is not None:
                        try:
                            fields.update(label(args, kwargs))
                        except Exception:
                            pass
                    fields.update(rec[2])
                    if kind in NOTE_KINDS:
                        fields["clicks"] = _clicks - rec[1]
                    if not ok:
                        fields["error"] = 1
                    elif isinstance(result, bool) or result is None:
                        fields["found"] = int(bool(result))
                    emit(kind, **fields)

        return wrapper

    return deco


def _account(kind, sec):
    a = _loop_kinds.get(kind)
    if a is None:
        _loop_kinds[kind] = [1, sec, sec]
    else:
        a[0] += 1
        a[1] += sec
        if sec > a[2]:
            a[2] = sec


def note(**fields):
    """Attach fields to the innermost open nav/page call."""
    if not ENABLED:
        return
    for rec in reversed(_stack):
        if rec[0] in NOTE_KINDS:
            rec[2].update(fields)
            return


def count_click():
    global _clicks
    _clicks += 1


def record(kind, sec, **fields):
    """Account a duration measured by the caller (e.g. the loop sleep)."""
    if not ENABLED:
        return
    _account(kind, sec)
    if kind in ALWAYS or sec >= MIN_SEC:
        emit(kind, sec=sec, depth=len(_stack), phase=_phase, **fields)


# -- phases and loops ---------------------------------------------------------
def phase(name):
    """Start phase `name`, closing the previous one."""
    global _phase, _phase_start, _loop_start
    if not ENABLED:
        return
    now = monotonic()
    if _loop_start is None:
        _loop_start = now
    if _phase is not None and _phase_start is not None:
        _loop_phases[_phase] = _loop_phases.get(_phase, 0.0) + now - _phase_start
    _phase, _phase_start = name, now


def loop_end():
    """Close the current phase and write one summary line for the loop."""
    global _loop_no, _loop_start, _phase, _phase_start
    if not ENABLED:
        return
    now = monotonic()
    if _phase is not None and _phase_start is not None:
        _loop_phases[_phase] = _loop_phases.get(_phase, 0.0) + now - _phase_start
    _loop_no += 1
    fields = {"loop": _loop_no,
              "sec": now - _loop_start if _loop_start is not None else 0.0}
    for name, sec in _loop_phases.items():
        fields[f"ph_{name}"] = sec
    for kind, (n, total, mx) in sorted(_loop_kinds.items()):
        fields[f"k_{kind}"] = f"{n}/{total:.2f}/{mx:.2f}"
    emit("loop", **fields)
    _loop_phases.clear()
    _loop_kinds.clear()
    _loop_start, _phase, _phase_start = None, None, None


# -- expedition return --------------------------------------------------------
def exp_predicted(fleet_id, api_time):
    """A fleet was judged returned (api_time = API return datetime). Only
    the first judgement for an API return time is kept."""
    if not ENABLED:
        return
    cur = _exp_predicted.get(fleet_id)
    if cur is None or cur[0] != api_time:
        _exp_predicted[fleet_id] = [api_time, datetime.now(), 0]


def exp_miss(fleet_id):
    """PORT data after an early judgement still shows the fleet away."""
    if not ENABLED:
        return
    cur = _exp_predicted.get(fleet_id)
    if cur is not None:
        cur[2] += 1


def exp_received(fleet_id, api_time):
    """The PORT API shows the fleet back at base."""
    if not ENABLED or api_time is None:
        return
    now = datetime.now()
    pred = _exp_predicted.pop(fleet_id, None)
    fields = {
        "fleet": fleet_id,
        "api": api_time.strftime("%H:%M:%S"),
        "received": now.strftime("%H:%M:%S"),
        "early_vs_api": (api_time - now).total_seconds(),
    }
    if pred is not None and pred[0] == api_time:
        fields["predicted"] = pred[1].strftime("%H:%M:%S")
        fields["after_predict"] = (now - pred[1]).total_seconds()
        fields["misses"] = pred[2]
    else:
        fields["predicted"] = "-"
    emit("exp_return", **fields)


def reset_for_tests():
    global _clicks, _phase, _phase_start, _loop_no, _loop_start
    _stack.clear()
    _clicks = 0
    _phase = _phase_start = _loop_start = None
    _loop_no = 0
    _loop_phases.clear()
    _loop_kinds.clear()
    _exp_predicted.clear()


def conditions_label(args, kwargs):
    """Label for Kca.wait_any(conditions): the assets it waits for."""
    conds = args[1] if len(args) > 1 else kwargs.get("conditions", ())
    names = []
    for c in conds:
        try:
            names.append(asset_name(c[1]) or "?")
        except Exception:
            names.append("?")
    return {"asset": "+".join(names)}


def sleep_label(args, kwargs):
    base = args[1] if len(args) > 1 else kwargs.get("base")
    return {"base": base if base is not None else "default"}
