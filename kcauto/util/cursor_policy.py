"""Cursor policy: when to move the cursor out of the way, and where to click.

Two switches, both overridable by environment variable so a bad run can be
reverted without touching code:

    CURSOR_PARK   "lazy"   (default) a hover onto a parking region ("top",
                           "lbas") is only recorded. The cursor really moves
                           right before the next capture, and only when the
                           cursor or the button it last pressed is inside the
                           region about to be captured (a hovered button
                           glows and breaks template matching).
                  "always" old behaviour: every parking hover moves at once.
                  env: KCAUTO_CURSOR_PARK

    CLICK_POINT   "human"   (default) click points favour the middle of the
                            target, skip its outer edge, and never land right
                            on the previous point used for the same target.
                  "uniform" old behaviour: uniform over the whole region.
                  env: KCAUTO_CLICK_POINT

Everything here is pure (no game, no poi) so it can be tested offline.
Coordinates are game coordinates; rects are (x, y, w, h).
"""

from __future__ import annotations

import os
import random
from collections import OrderedDict

PARK_LAZY = "lazy"
PARK_ALWAYS = "always"
POINT_HUMAN = "human"
POINT_UNIFORM = "uniform"

CURSOR_PARK = os.environ.get("KCAUTO_CURSOR_PARK", PARK_LAZY).strip().lower()
CLICK_POINT = os.environ.get("KCAUTO_CLICK_POINT", POINT_HUMAN).strip().lower()

# Pre-defined regions (coordinate_system keys) that callers hover purely to
# get the cursor out of the way.
PARK_REGION_KEYS = ("top", "lbas")

# How far around the last pressed button / the cursor tip still counts as
# "the cursor is here" (glow, hover tooltips).
BUTTON_MARGIN = 8
CURSOR_MARGIN = 24
# Horizontal spread around the cursor when choosing a parking spot.
PARK_SPREAD = 60

# Click point shape.
EDGE_RATIO = 0.12  # skip this much of each side
EDGE_MIN_SIDE = 12  # sides shorter than this are not shrunk
MIN_GAP_PX = 3
MIN_GAP_RATIO = 0.2  # of the inner box's short side
GAP_RETRIES = 10
MEMORY_SIZE = 64


def park_lazy():
    return CURSOR_PARK != PARK_ALWAYS


def point_human():
    return CLICK_POINT != POINT_UNIFORM


def is_park_region(region):
    """True when region is one of the pre-defined parking regions."""
    try:
        import util.coordinate_system as cs

        regions = cs.coor.r
    except Exception:
        return False
    return any(regions.get(key) is region for key in PARK_REGION_KEYS)


# -- rect helpers -------------------------------------------------------------
def rect_of(region):
    return (int(region.x), int(region.y), int(region.w), int(region.h))


def expand(rect, margin):
    x, y, w, h = rect
    return (x - margin, y - margin, w + 2 * margin, h + 2 * margin)


def intersects(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def contains(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def cursor_in_the_way(capture_rect, cursor, button_rect):
    """Would the cursor (or the button it pressed) show up in the capture?"""
    if cursor is None:
        return True
    cx, cy = cursor
    tip = (cx - CURSOR_MARGIN, cy - CURSOR_MARGIN, 2 * CURSOR_MARGIN + 1,
           2 * CURSOR_MARGIN + 1)
    if intersects(tip, capture_rect):
        return True
    return button_rect is not None and intersects(
        expand(button_rect, BUTTON_MARGIN), capture_rect
    )


def choose_park_point(park_rect, cursor, capture_rect=None, button_rect=None,
                      rng=random):
    """Spot inside park_rect near the cursor's x, preferably outside the
    capture and away from the pressed button. Falls back step by step when
    the parking region is itself inside the capture (e.g. a full-game search).
    """
    px, py, pw, ph = park_rect
    x_hi, y_hi = px + max(pw, 1) - 1, py + max(ph, 1) - 1
    base_x = px + pw // 2 if cursor is None else min(max(cursor[0], px), x_hi)

    def candidate():
        x = base_x + rng.randint(-PARK_SPREAD, PARK_SPREAD)
        return min(max(x, px), x_hi), rng.randint(py, y_hi)

    avoid_capture = capture_rect is not None
    avoid_button = (
        expand(button_rect, BUTTON_MARGIN) if button_rect is not None else None
    )
    tries = [candidate() for _ in range(30)]
    for need_capture, need_button in ((True, True), (False, True)):
        for x, y in tries:
            if need_capture and avoid_capture and contains(capture_rect, x, y):
                continue
            if need_button and avoid_button and contains(avoid_button, x, y):
                continue
            return x, y
        # also try the far ends of the strip, which a near-cursor spread
        # may not reach
        for x in (px, x_hi):
            y = rng.randint(py, y_hi)
            if need_capture and avoid_capture and contains(capture_rect, x, y):
                continue
            if need_button and avoid_button and contains(avoid_button, x, y):
                continue
            return x, y
    return tries[0]


# -- click points -------------------------------------------------------------
def _axis_bounds(lo, length):
    """Inclusive [lo, hi] after skipping the edges of one axis."""
    hi = lo + max(length, 1) - 1
    if length >= EDGE_MIN_SIDE:
        margin = max(1, round(length * EDGE_RATIO))
        lo, hi = lo + margin, hi - margin
    return lo, max(lo, hi)


def _axis_sample(lo, hi, rng):
    if hi <= lo:
        return lo
    mid = (lo + hi) / 2
    sigma = (hi - lo) / 4  # inner half-width / 2
    for _ in range(20):
        v = round(rng.gauss(mid, sigma))
        if lo <= v <= hi:
            return v
    return rng.randint(lo, hi)


def uniform_point(rect, rng=random):
    """Old behaviour, minus the 1 px overshoot past the right/bottom edge."""
    x, y, w, h = rect
    return (rng.randint(x, x + max(w, 1) - 1), rng.randint(y, y + max(h, 1) - 1))


def human_point(rect, last=None, rng=random):
    """Centre-weighted point that skips the edges and keeps a minimum gap
    from last (the previous point picked for the same rect)."""
    x, y, w, h = rect
    x_lo, x_hi = _axis_bounds(x, w)
    y_lo, y_hi = _axis_bounds(y, h)
    gap = max(MIN_GAP_PX, MIN_GAP_RATIO * min(x_hi - x_lo + 1, y_hi - y_lo + 1))
    best, best_d = None, -1.0
    for _ in range(GAP_RETRIES + 1):
        p = (_axis_sample(x_lo, x_hi, rng), _axis_sample(y_lo, y_hi, rng))
        if last is None:
            return p
        d = ((p[0] - last[0]) ** 2 + (p[1] - last[1]) ** 2) ** 0.5
        if d >= gap:
            return p
        if d > best_d:
            best, best_d = p, d
    return best  # region too small for the gap: farthest of the tries


def min_gap(rect):
    x, y, w, h = rect
    x_lo, x_hi = _axis_bounds(x, w)
    y_lo, y_hi = _axis_bounds(y, h)
    return max(MIN_GAP_PX, MIN_GAP_RATIO * min(x_hi - x_lo + 1, y_hi - y_lo + 1))


class PointPicker:
    """Remembers the last point per rect so repeated clicks spread out."""

    def __init__(self, rng=random):
        self.rng = rng
        self._last = OrderedDict()

    def pick(self, rect):
        if not point_human():
            return uniform_point(rect, self.rng)
        last = self._last.get(rect)
        p = human_point(rect, last, self.rng)
        self._last[rect] = p
        self._last.move_to_end(rect)
        while len(self._last) > MEMORY_SIZE:
            self._last.popitem(last=False)
        return p
