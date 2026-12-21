"""Single entry point for every input/capture operation in kcauto.

Callers (Kca, Region/Match from pyvisauto, coordinate_system) always talk to
InteractionBackend. The backend validates arguments, picks the click point and
fires callbacks - all in GAME coordinates - and then hands the work to exactly
one InteractionDriver chosen by the configured interaction mode.

Coordinate rule: everything above the driver layer is game space ((0, 0) is the
top-left of the game frame), except regions flagged ``screen_space`` (full
monitor searches), which are desktop pixels. Each driver converts those to what
its transport needs:

    DirectControlDriver  game -> desktop pixels (mss / pyautogui)
    ChromeCdpDriver      game -> browser viewport (CDP); capture uses desktop
    PoiDriver            game as-is (POI frame is the game)
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from kca_enums.interaction_modes import InteractionModeEnum
from kca_enums.scroll_directions import ScrollDirectionEnum
from util import cursor_policy as cp
from util import timing as tm
from util.pyvisauto import ImageMatch


class InteractionDriver(ABC):
    """One concrete way of seeing and touching the game.

    All point arguments are game coordinates (or desktop coordinates when
    ``region.screen_space`` is True). Converting them is the driver's job.
    """

    name = "interaction"

    def __init__(self, owner):
        self.owner = owner

    # -- lifecycle ---------------------------------------------------------
    @abstractmethod
    def connect(self):
        """Establish hooks/connections and prepare Region defaults."""

    def health_check(self) -> bool:
        """Return False when the connection is stale and needs connect()."""
        return True

    def close(self):
        pass

    # -- locating the game -------------------------------------------------
    @abstractmethod
    def full_region(self):
        """Region that find_kancolle searches for the UI reference point."""

    @abstractmethod
    def resolve_game_origin(self, ref_match) -> tuple[int, int]:
        """Game origin in this driver's 'game_x/game_y' terms."""

    def on_game_located(self):
        """Called after coor.game_x/game_y are up to date."""

    # True when click() already waits CLICK_AFTER_DELAY itself, so callers
    # (kca.click, list paging) skip their own pre/post click sleeps.
    paces_clicks = False

    # -- io ----------------------------------------------------------------
    @abstractmethod
    def capture(self, region):
        """Return a PIL image of region."""

    @abstractmethod
    def hover(self, region, x, y): ...

    @abstractmethod
    def click(self, region, x, y, pad): ...

    @abstractmethod
    def scroll(self, region, x, y, pad, direction, amount): ...

    @abstractmethod
    def drag(self, start, start_pt, end, end_pt, pad): ...

    # -- shared helpers ----------------------------------------------------
    def _overlay(self, region, pad, **kwargs):
        """Draw the debug overlay (and save it when --debug_output is set)."""
        import args.args_core as arg

        debug = (
            arg.args.parsed_args is not None
            and arg.args.parsed_args.debug_output
        )
        self.owner._draw_debug_visualization(
            self.corners(region, pad), debug, **kwargs
        )

    @staticmethod
    def wheel_delta(direction):
        if direction is ScrollDirectionEnum.UP:
            return -120
        if direction is ScrollDirectionEnum.DOWN:
            return 120
        raise ValueError(f"Unsupported scroll direction: {direction}")

    @staticmethod
    def corners(region, pad):
        return [
            region.x + pad[0],
            region.y + pad[1],
            region.x + region.w + pad[2],
            region.y + region.h + pad[3],
        ]


class InteractionBackend:
    """The only object that exposes capture/hover/click/scroll/drag."""

    def __init__(self, owner):
        self.owner = owner
        self._drivers: dict[InteractionModeEnum, InteractionDriver] = {}
        # (region, x, y) callbacks, e.g. the click tracker.
        self.click_callback = None
        self.hover_callback = None
        # Cursor tracking (game coordinates) for lazy parking, see
        # util/cursor_policy.py. cursor None = unknown -> park at once.
        self.cursor = None
        self.pressed_rect = None  # button last clicked / hovered
        self.park_pending = None  # parking Region waiting for a capture
        self._park_checked = set()  # capture rects already judged clear
        self.park_stats = {"requested": 0, "moved": 0, "skipped": 0}
        self.points = cp.PointPicker()
        # pyvisauto's Region/Match delegate to us, so code that calls
        # region.click() directly goes through the same entry.
        ImageMatch.backend = self

    # -- driver selection --------------------------------------------------
    @property
    def mode(self):
        # Read config at call time so changing the configured mode does not
        # leave a stale backend selected.
        import config.config_core as cfg

        return cfg.config.general.interaction_mode

    @property
    def driver(self) -> InteractionDriver:
        mode = self.mode
        driver = self._drivers.get(mode)
        if driver is None:
            driver = self._create_driver(mode)
            self._drivers[mode] = driver
        return driver

    def _create_driver(self, mode):
        from util import interaction_drivers as drivers

        if mode is InteractionModeEnum.DIRECT_CONTROL:
            return drivers.DirectControlDriver(self.owner)
        if mode is InteractionModeEnum.CHROME_DRIVER:
            return drivers.ChromeCdpDriver(self.owner)
        if mode is InteractionModeEnum.POI:
            return drivers.PoiDriver(self.owner)
        raise ValueError(f"Unsupported interaction mode: {mode}")

    # -- lifecycle ---------------------------------------------------------
    def connect(self):
        return self.driver.connect()

    def health_check(self):
        return self.driver.health_check()

    def close(self):
        for driver in self._drivers.values():
            driver.close()

    # -- locating the game -------------------------------------------------
    def full_region(self):
        return self.driver.full_region()

    def resolve_game_origin(self, ref_match):
        return self.driver.resolve_game_origin(ref_match)

    def on_game_located(self):
        self.driver.on_game_located()

    # -- io entries --------------------------------------------------------
    def capture(self, region):
        self._resolve_park(region)
        return self.driver.capture(region)

    def defers_hover(self, region):
        """True when hover(region) will only record a parking request."""
        return (
            cp.park_lazy()
            and self.mode is InteractionModeEnum.POI
            and self.cursor is not None
            and not getattr(region, "screen_space", False)
            and cp.is_park_region(region)
        )

    @tm.timed("hover", tm.region_label)
    def hover(self, region, x=None, y=None):
        if x is None and y is None and self.defers_hover(region):
            self._clear_park()
            self.park_pending = region
            self.park_stats["requested"] += 1
            # Keep the wait the real move had (PoiDriver.hover sleeps once):
            # callers such as combat _select_normal_map -> _begin_sortie's
            # click_existing rely on it to let the screen change. Only the
            # mouse movement itself is saved.
            self._hover_wait()
            return
        if x is None or y is None:
            x, y = self._pick_point(region)
        self._clear_park()
        self._move(region, x, y, pressed=None if cp.is_park_region(region)
                   else cp.rect_of(region))

    def _hover_wait(self):
        sleep = getattr(self.owner, "sleep", None)
        if sleep is not None:
            sleep()

    def _clear_park(self):
        """Drop a pending parking request that never had to move."""
        if self.park_pending is not None:
            self.park_stats["skipped"] += 1
            self._log(f"Cursor park skipped: {len(self._park_checked)} "
                      f"capture area(s) were clear of cursor {self.cursor}.")
        self.park_pending = None
        self._park_checked = set()

    def _move(self, region, x, y, pressed):
        self.park_pending = None
        self._park_checked = set()
        self.driver.hover(region, x, y)
        self._track(region, x, y, pressed)
        if self.hover_callback:
            self.hover_callback(region, x, y)

    def _track(self, region, x, y, pressed):
        if getattr(region, "screen_space", False):
            self.cursor = self.pressed_rect = None
        else:
            self.cursor, self.pressed_rect = (x, y), pressed

    def _resolve_park(self, capture_region):
        """Run a pending parking hover, but only if the cursor is in the way
        of this capture. The request stays pending until the cursor moves."""
        park = self.park_pending
        if park is None:
            return
        if getattr(capture_region, "screen_space", False):
            in_way = True
            capture_rect = None
        elif self.pressed_rect is None and self.cursor is not None and (
            cp.contains(cp.rect_of(park), *self.cursor)
        ):
            # already parked here and nothing pressed since
            in_way = False
            capture_rect = cp.rect_of(capture_region)
        else:
            capture_rect = cp.rect_of(capture_region)
            in_way = cp.cursor_in_the_way(
                capture_rect, self.cursor, self.pressed_rect
            )
        if not in_way:
            self._park_checked.add(capture_rect)
            return
        x, y = cp.choose_park_point(
            cp.rect_of(park), self.cursor, capture_rect, self.pressed_rect
        )
        self.park_stats["moved"] += 1
        self._log(f"Cursor park: {self.cursor} -> ({x}, {y}) before capture "
                  f"{capture_rect}.")
        self._move(park, x, y, pressed=None)

    @staticmethod
    def _log(msg):
        try:
            from util.logger import Log

            Log.log_debug_2(msg)
        except Exception:
            pass

    def click(self, region, pad=(0, 0, 0, 0)):
        x, y = self._pick_point(region, pad)
        self._clear_park()
        if tm.ENABLED:
            tm.count_click()
        self.driver.click(region, x, y, pad)
        self._track(region, x, y, self._padded_rect(region, pad))
        if self.click_callback:
            self.click_callback(region, x, y)

    def scroll(self, region, pad=(0, 0, 0, 0), direction=None, amount=1):
        if amount < 1:
            raise ValueError(f"Unsupported scroll amount: {amount}")
        if direction not in (ScrollDirectionEnum.UP, ScrollDirectionEnum.DOWN):
            raise ValueError(f"Unsupported scroll direction: {direction}")
        x, y = self._pick_point(region, pad)
        self._clear_park()
        self.driver.scroll(region, x, y, pad, direction, amount)
        self._track(region, x, y, self._padded_rect(region, pad))

    def drag(self, start, end, pad=(0, 0, 0, 0)):
        start_pt = self._pick_point(start, pad)
        end_pt = self._pick_point(end, pad)
        self._clear_park()
        self.driver.drag(start, start_pt, end, end_pt, pad)
        self._track(end, *end_pt, self._padded_rect(end, pad))

    @staticmethod
    def _padded_rect(region, pad=(0, 0, 0, 0)):
        """(x, y, w, h) of region after the (x1, y1, x2, y2) corner pad."""
        x, y = int(region.x + pad[0]), int(region.y + pad[1])
        w = int(region.x + region.w + pad[2]) - x
        h = int(region.y + region.h + pad[3]) - y
        return (x, y, w, h)

    def _pick_point(self, region, pad=(0, 0, 0, 0)):
        """Point inside region (after pad), in the region's own coordinate
        space. Shape is set by cursor_policy.CLICK_POINT."""
        return self.points.pick(self._padded_rect(region, pad))
