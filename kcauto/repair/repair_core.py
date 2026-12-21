import os
import sys
from datetime import datetime, timedelta
from util.pyvisauto import Region

import api.api_core as api
import combat.combat_core as com
import pvp.pvp_core as pvp
import config.config_core as cfg
import fleet.fleet_core as flt
import fleet_switcher.fleet_switcher_core as fsw
import nav.nav as nav
import ships.ships_core as shp
import ships.equipment_core as equ
import stats.stats_core as sts
import util.kca as kca_u
from kca_enums.damage_states import DamageStateEnum
from kca_enums.kcsapi_paths import KCSAPIEnum
from util.json_data import JsonData
from util.kc_time import KCTime
from util.logger import Log


class Dock(object):
    """One repair dock as the game's api_ndock reports it."""

    LOCKED = -1
    EMPTY = 0
    REPAIRING = 1

    def __init__(self, dock_id, state, ship_id=0, complete_time=None):
        self.dock_id = dock_id
        self.state = state
        self.ship_id = ship_id
        self.complete_time = complete_time

    @property
    def is_open(self):
        return self.state != self.LOCKED

    @property
    def is_repairing(self):
        return self.state == self.REPAIRING

    def time_left(self, now):
        if not self.is_repairing or self.complete_time is None:
            return timedelta(0)
        return max(self.complete_time - now, timedelta(0))

    def clear(self):
        self.state = self.EMPTY
        self.ship_id = 0
        self.complete_time = None

    def __repr__(self):
        return f"Dock({self.dock_id}, {self.state}, {self.ship_id}, {self.complete_time})"


class RepairAction(object):
    """One step of a repair plan."""

    DOCK = "dock"  # put a ship into an empty dock
    DOCK_BUCKET = "dock_bucket"  # use a bucket on a dock already repairing

    def __init__(self, kind, ship, context, use_bucket=False, dock_id=None, reason=""):
        self.kind = kind
        self.ship = ship  # Ship for DOCK, production_id for DOCK_BUCKET
        self.context = context
        self.use_bucket = use_bucket
        self.dock_id = dock_id
        self.reason = reason  # why a bucket is used or not, for the log

    def describe(self, name=None):
        """One line for the log: ship, context, repair time, bucket and why."""
        if self.kind == self.DOCK_BUCKET:
            return f"bucket on dock {self.dock_id} ({name or self.ship}): {self.reason}"
        repair_time = KCTime.timedelta_to_str(self.ship.repair_time_delta)
        bucket = "bucket" if self.use_bucket else "no bucket"
        return f"{self.ship.name} ({self.context}, {repair_time}): {bucket}, {self.reason}"

    def __repr__(self):
        name = getattr(self.ship, "name", self.ship)
        return (
            f"RepairAction({self.kind}, {name}, {self.context}, "
            f"bucket={self.use_bucket}, dock={self.dock_id})"
        )


class RepairCore(object):
    """Repair docks: which ships go in, and when buckets are used.

    Rules (user decisions, 2026-12-21):
    - A: a ship whose repair takes longer than combat.repair_timelimit gets a
      bucket.
    - B: when a ship going in leaves no dock free, the dock with the longest
      repair left gets a bucket (if over passive_repair.keep_free_min_minutes),
      so one dock stays free.
    - Expedition ships at or over passive_repair.expedition_threshold are
      repaired before their fleet is sent: up to
      passive_repair.expedition_bucket_minutes they repair normally (the fleet
      stays at base until a later loop), longer ones get a bucket, and with no
      bucket to spare they are sent as they are.
    - No bucket is used unless there are more than
      combat.repair_bucket_threshold buckets.
    - Combat and idle ships that go in without a bucket give up their
      equipment first; expedition and sparkle ships keep theirs.
    """

    current_repair_list_page = 1

    BUCKET_NOT_USED = 0
    BUCKET_USED = 1
    UNLOAD_NEEDED = 2

    CONTEXT_COMBAT = "combat"
    CONTEXT_PASSIVE = "passive"
    CONTEXT_EXPEDITION = "expedition"
    CONTEXT_SPARKLE = "sparkle"
    CONTEXT_KEEP_FREE = "keep_free"

    # the bucket button of a dock that is repairing (right half), and the
    # confirm button of its dialog: the same "hai" button as the dialog
    # that starts a repair, and it only shows right after that click
    DOCK_BUCKET_ASSET = "repair|dock_bucket.png"
    DOCK_BUCKET_CONFIRM_ASSET = "repair|repair_confirm_2.png"
    DOCK_BUCKET_TRIES = 8  # about 8 s for the dock animation to end

    # sparkle ships that left fleet 1 still count as sparkle ships until they
    # are repaired; kept on disk so a restart does not forget them
    SPARKLE_SHIPS_FILE = "data|temp|repair_sparkle_ships.json"

    def __init__(self):
        self.docks = []
        self._warned_missing_dock_bucket = False
        self._sparkle_ids = None  # loaded on first use

    # ------------------------------------------------------------------ #
    # sparkle ships
    # ------------------------------------------------------------------ #

    @property
    def sparkle_ship_ids(self):
        """Production ids of the ships handled as sparkle ships."""
        if self._sparkle_ids is None:
            try:
                self._sparkle_ids = {
                    int(pid) for pid in JsonData.load_json(self.SPARKLE_SHIPS_FILE)
                }
            except (OSError, ValueError, TypeError):
                self._sparkle_ids = set()
        return self._sparkle_ids

    def _set_sparkle_ship_ids(self, ids):
        if ids == self.sparkle_ship_ids:
            return
        self._sparkle_ids = set(ids)
        try:
            JsonData.dump_json(sorted(self._sparkle_ids), self.SPARKLE_SHIPS_FILE)
        except OSError as e:
            Log.log_warn(f"Could not save the sparkle ships to repair: {e}")

    @staticmethod
    def _sparkle_member_ids():
        """Ships the sparkle module has in fleet 1 now. Read through
        sys.modules: sparkle imports this module, not the other way round."""
        module = sys.modules.get("sparkle.sparkle_core")
        sparkle = getattr(module, "sparkle", None)
        return set(getattr(sparkle, "member_ids", None) or ())

    def _refresh_sparkle_ships(self, extra=()):
        """Remember the sparkle module's ships (and extra ones); forget those
        that are gone, joined fleets 2-4, or are out of a dock and need no
        more repair."""
        members = self._sparkle_member_ids()
        ids = set(self.sparkle_ship_ids) | members | set(extra)
        under_repair = set(self.ships_under_repair)
        fleets = flt.fleets.fleets.get(flt.fleets.ACTIVE_FLEET_KEY, {})
        in_other_fleets = {
            ship.production_id
            for fleet_id, fleet in fleets.items()
            if fleet_id != 1
            for ship in fleet.ships
        }
        threshold = min(
            DamageStateEnum(cfg.config.passive_repair.repair_threshold),
            DamageStateEnum(cfg.config.passive_repair.sparkle_threshold),
        )
        keep = set()
        for pid in ids:
            ship = shp.ships.ship_pool.get(pid)
            if ship is None or pid in in_other_fleets:
                continue
            if pid in members or pid in under_repair or ship.damage >= threshold:
                keep.add(pid)
        self._set_sparkle_ship_ids(keep)
        return keep

    @property
    def _sparkle_bucket_limit(self):
        return timedelta(minutes=cfg.config.passive_repair.sparkle_bucket_minutes)

    @property
    def _sparkle_max_docks(self):
        """Docks sparkle ships may take: the setting, leaving one to others."""
        return max(
            0, min(cfg.config.passive_repair.sparkle_max_docks, self.docks_count - 1)
        )

    def goto(self):
        nav.navigate.to("repair")
        self.current_repair_list_page = 1

    # ------------------------------------------------------------------ #
    # dock state
    # ------------------------------------------------------------------ #

    @property
    def docks_count(self):
        return len([dock for dock in self.docks if dock.is_open])

    @property
    def docks_available_count(self):
        self._clean_timers()
        return len([dock for dock in self.docks if dock.state == Dock.EMPTY])

    @property
    def complete_times(self):
        return [dock.complete_time for dock in self.docks if dock.is_repairing]

    @property
    def ships_under_repair(self):
        self._clean_timers()
        return [dock.ship_id for dock in self.docks if dock.is_repairing]

    @property
    def docks_are_available(self):
        return self.docks_available_count > 0

    @property
    def soonest_complete_time(self):
        self._clean_timers()
        sorted_timers = sorted(self.complete_times)
        if len(sorted_timers) == 0:
            Log.log_warn("kcauto thinks there are ships in repair, but there are none.")
            return 0
        else:
            return sorted_timers[0]

    def _clean_timers(self, now=None):
        """Free the docks whose repair is over. The ship gets full HP here,
        since the port API that would say so may come much later."""
        now = datetime.now() if now is None else now
        for dock in self.docks:
            if dock.is_repairing and dock.complete_time is not None:
                if dock.complete_time <= now:
                    self._ship_repaired(dock.ship_id)
                    dock.clear()

    @staticmethod
    def _ship_repaired(ship_id):
        ship = shp.ships.ship_pool.get(ship_id)
        if ship is not None:
            ship.repair()

    def update_repair_data(self, data):
        Log.log_debug_1("Updating Repair data from API.")
        docks = []
        for i, dock_data in enumerate(data):
            state = dock_data["api_state"]
            dock = Dock(dock_data.get("api_id", i + 1), state)
            if state == Dock.REPAIRING:
                dock.ship_id = dock_data["api_ship_id"]
                dock.complete_time = KCTime.convert_epoch(
                    dock_data["api_complete_time"]
                )
            docks.append(dock)
        self.docks = docks

    # ------------------------------------------------------------------ #
    # what needs repair
    # ------------------------------------------------------------------ #

    @property
    def can_conduct_repairs(self):
        if self.docks_are_available:
            if self.is_combat_repair_needed:
                return True
            if self.is_passive_repair_needed:
                if (
                    cfg.config.passive_repair.slots_to_reserve
                    >= self.docks_available_count
                ):
                    Log.log_debug_1(
                        f"Not enough docks ({self.docks_available_count}) without the reserve ({cfg.config.passive_repair.slots_to_reserve})."
                    )

                    return False
                return True
        return False

    @property
    def is_combat_repair_needed(self):
        if com.combat.enabled or pvp.pvp.enabled:
            return len(self._combat_ships_to_repair()) > 0
        return False

    @property
    def is_passive_repair_needed(self):
        if cfg.config.passive_repair.enabled:
            return len(self._passive_ships_to_repair()) > 0
        return False

    def _combat_ships_to_repair(self):
        # @todo this function do not know if combat fleet or pvp fleet needs repair
        # A fleet with one ship in a dock still gets its other damaged ships
        # repaired (it used to wait for the next loop).
        combat_ships = [
            ship for fleet in (flt.fleets.combat_fleets or []) for ship in fleet.ships
        ]
        return self._damaged(
            combat_ships,
            cfg.config.combat.repair_limit,
            set(self.ships_under_repair),
        )

    def _passive_ships_to_repair(self):
        active = {ship.production_id for ship in flt.fleets.active_ships}
        return [
            ship
            for ship in self._damaged(
                self._local_ships_sorted_by_repair,
                cfg.config.passive_repair.repair_threshold,
                set(self.ships_under_repair),
            )
            if ship.production_id not in active
        ]

    @staticmethod
    def _damaged(ships, threshold, under_repair):
        return [
            ship
            for ship in ships
            if ship.production_id not in under_repair
            and ship.damage >= threshold
        ]

    # ------------------------------------------------------------------ #
    # planning (no screen work; tested offline)
    # ------------------------------------------------------------------ #

    @property
    def _bucket_count(self):
        bucket = sts.stats.rsc.bucket
        return 0 if bucket is None else bucket

    @property
    def _repair_timelimit(self):
        return timedelta(
            hours=cfg.config.combat.repair_timelimit_hours,
            minutes=cfg.config.combat.repair_timelimit_minutes,
        )

    @property
    def _expedition_bucket_limit(self):
        return timedelta(minutes=cfg.config.passive_repair.expedition_bucket_minutes)

    def _wants_bucket(self, ship, context):
        """Rule A, the expedition limit and the sparkle rule (bucket count
        aside)."""
        repair_time = ship.repair_time_delta
        if context == self.CONTEXT_SPARKLE:
            return (
                ship.damage >= DamageStateEnum(cfg.config.passive_repair.sparkle_bucket_threshold)
                and repair_time > self._sparkle_bucket_limit
            )
        if context == self.CONTEXT_EXPEDITION and repair_time > self._expedition_bucket_limit:
            return True
        return repair_time > self._repair_timelimit

    def plan(self, queue, now=None, buckets=None):
        """Work out what to do with the docks for the ships in queue.

        Args:
            queue (list[tuple[Ship, str]]): ships and their context, most
                urgent first.
            now (datetime): current time (tests).
            buckets (int): buckets on hand (tests).

        Returns:
            list[RepairAction]: steps in the order to do them. Ships that get
                no dock, and expedition ships that would need a bucket when
                none can be spared, are left out.
        """
        now = datetime.now() if now is None else now
        buckets = self._bucket_count if buckets is None else buckets
        threshold = cfg.config.combat.repair_bucket_threshold
        reserve_for_passive = cfg.config.passive_repair.slots_to_reserve
        keep_free = cfg.config.passive_repair.keep_one_dock_free
        keep_free_min = timedelta(
            minutes=cfg.config.passive_repair.keep_free_min_minutes
        )

        # simulated docks: dock_id -> (ship_id, time left)
        busy = {
            dock.dock_id: (dock.ship_id, dock.time_left(now))
            for dock in self.docks
            if dock.is_repairing and dock.time_left(now) > timedelta(0)
        }
        free_ids = [
            dock.dock_id
            for dock in self.docks
            if dock.is_open and dock.dock_id not in busy
        ]
        sparkle_ids = set(self.sparkle_ship_ids)
        sparkle_max = self._sparkle_max_docks
        actions = []
        seen = set()

        def sparkle_docks():
            return sum(1 for sid, _ in busy.values() if sid in sparkle_ids)

        for ship, context in queue:
            if ship.production_id in seen:
                continue
            seen.add(ship.production_id)
            if ship.production_id in {sid for sid, _ in busy.values()}:
                continue
            if not free_ids:
                break
            if context == self.CONTEXT_PASSIVE and len(free_ids) <= reserve_for_passive:
                continue
            if context == self.CONTEXT_SPARKLE:
                sparkle_ids.add(ship.production_id)

            can_bucket = buckets > threshold
            repair_time = ship.repair_time_delta
            wants_bucket = self._wants_bucket(ship, context)
            use_bucket = can_bucket and wants_bucket
            # the rule that asks for the bucket (or the closest one when none)
            if context == self.CONTEXT_EXPEDITION and (
                repair_time > self._expedition_bucket_limit
                or self._expedition_bucket_limit <= self._repair_timelimit
            ):
                limit = self._expedition_bucket_limit
                limit_name = "expedition limit"
            else:
                limit = self._repair_timelimit
                limit_name = "time limit"
            if context == self.CONTEXT_SPARKLE:
                limit = self._sparkle_bucket_limit
                limit_name = (
                    "sparkle limit (from damage "
                    f"{cfg.config.passive_repair.sparkle_bucket_threshold})"
                )
            if use_bucket:
                reason = f"over the {limit_name} {KCTime.timedelta_to_str(limit)}"
            elif wants_bucket:
                reason = f"over the {limit_name} but {buckets} buckets <= reserve {threshold}"
            elif context == self.CONTEXT_SPARKLE:
                reason = f"not over the {limit_name} {KCTime.timedelta_to_str(limit)}"
            else:
                reason = f"within the {limit_name} {KCTime.timedelta_to_str(limit)}"

            # sparkle ships take at most sparkle_max docks; one bucketed at
            # once does not keep a dock
            if (
                context == self.CONTEXT_SPARKLE
                and not use_bucket
                and sparkle_docks() >= sparkle_max
            ):
                continue

            if (
                not use_bucket
                and context == self.CONTEXT_EXPEDITION
                and repair_time > self._expedition_bucket_limit
            ):
                Log.log_msg(
                    f"{ship.name} needs {KCTime.timedelta_to_str(repair_time)} of "
                    f"repair and no bucket can be spared; sent without repair."
                )
                continue

            # rule B on the ship going in: it takes the last free dock and its
            # repair is the longest of the docks rule B may pick (sparkle
            # ships are never picked)
            if (
                not use_bucket
                and can_bucket
                and keep_free
                and context != self.CONTEXT_SPARKLE
                and len(free_ids) == 1
                and repair_time > keep_free_min
                and all(
                    repair_time >= left
                    for sid, left in busy.values()
                    if sid not in sparkle_ids
                )
            ):
                use_bucket = True
                reason = "last free dock and the longest repair: keeps one dock free"

            actions.append(
                RepairAction(RepairAction.DOCK, ship, context, use_bucket, reason=reason)
            )
            if use_bucket:
                buckets -= 1
                continue  # the dock is free again at once

            busy[free_ids.pop(0)] = (ship.production_id, repair_time)

            # rule B on a dock already repairing
            candidates = [d for d in busy.items() if d[1][0] not in sparkle_ids]
            if not free_ids and keep_free and buckets > threshold and candidates:
                dock_id, (ship_id, left) = max(candidates, key=lambda d: d[1][1])
                if left > keep_free_min:
                    actions.append(
                        RepairAction(
                            RepairAction.DOCK_BUCKET,
                            ship_id,
                            self.CONTEXT_KEEP_FREE,
                            True,
                            dock_id,
                            reason=(
                                "docks full, longest left "
                                f"{KCTime.timedelta_to_str(left)}: keeps one dock free"
                            ),
                        )
                    )
                    del busy[dock_id]
                    free_ids.append(dock_id)
                    buckets -= 1

        return actions

    # ------------------------------------------------------------------ #
    # entry points
    # ------------------------------------------------------------------ #

    def repair_ships(self):
        """Main-loop repair: combat ships (when combat or PvP is on) first,
        then idle ships (when passive repair is on)."""
        queue = []
        if com.combat.enabled or pvp.pvp.enabled:
            queue += [(s, self.CONTEXT_COMBAT) for s in self._combat_ships_to_repair()]
        if cfg.config.passive_repair.enabled:
            sparkle_ids = self._refresh_sparkle_ships()
            idle = self._passive_ships_to_repair()
            queue += [
                (s, self.CONTEXT_PASSIVE)
                for s in idle
                if s.production_id not in sparkle_ids
            ]
            # sparkle ships that left fleet 1: shortest repair first
            queue += [
                (s, self.CONTEXT_SPARKLE)
                for s in sorted(
                    (s for s in idle if s.production_id in sparkle_ids),
                    key=lambda s: s.repair_time_delta,
                )
            ]
        return self._run(self.plan(queue)) > 0

    def repair_expedition_fleets(self, fleets):
        """Repair the damaged ships of fleets about to go on expedition.

        A ship that goes in without a bucket keeps its fleet at base:
        expedition.fleets_to_send leaves out fleets with a ship in a dock, so
        nothing waits here and the fleet is sent in a later loop.

        Returns:
            bool: True when anything was done.
        """
        if not cfg.config.passive_repair.expedition_enabled:
            return False
        under_repair = set(self.ships_under_repair)
        queue = []
        for fleet in fleets:
            for ship in self._damaged(
                fleet.ships, cfg.config.passive_repair.expedition_threshold, under_repair
            ):
                queue.append((ship, self.CONTEXT_EXPEDITION))
        if not queue or not self.docks_are_available:
            return False
        return self._run(self.plan(queue)) > 0

    def repair_ships_now(self, ships, threshold=None):
        """Repair these ships now, whatever combat.enabled says; for callers
        such as the sparkle module that sortie on their own.

        Args:
            ships (list[Ship]): ships to look at.
            threshold (DamageStateEnum | int): damage from which a ship is
                repaired; passive_repair.sparkle_threshold by default.

        Returns:
            dict[int, bool | datetime | None]: by production_id, for every
                ship at or over threshold or in a dock: True when it was
                repaired with a bucket and can sortie now, the end time of its
                repair when it is in a dock, None when it got no dock (no
                dock free).
        """
        if threshold is None:
            threshold = cfg.config.passive_repair.sparkle_threshold
        threshold = DamageStateEnum(getattr(threshold, "value", threshold))
        under_repair = set(self.ships_under_repair)
        result = {}
        for ship in ships:
            if ship.production_id in under_repair:
                result[ship.production_id] = self._complete_time_of(ship.production_id)
        damaged = sorted(
            self._damaged(ships, threshold, under_repair),
            key=lambda s: s.repair_time_delta,
        )
        self._refresh_sparkle_ships(extra=[s.production_id for s in damaged])
        for ship in damaged:
            result[ship.production_id] = None
        if not damaged or not self.docks_are_available:
            return result
        self._run(self.plan([(s, self.CONTEXT_SPARKLE) for s in damaged]))
        in_dock = set(self.ships_under_repair)
        for ship in damaged:
            if ship.production_id in in_dock:
                result[ship.production_id] = self._complete_time_of(ship.production_id)
            elif ship.damage < threshold:
                result[ship.production_id] = True
        return result

    def _complete_time_of(self, ship_id):
        for dock in self.docks:
            if dock.is_repairing and dock.ship_id == ship_id:
                return dock.complete_time
        return None

    # ------------------------------------------------------------------ #
    # carrying out a plan on screen
    # ------------------------------------------------------------------ #

    def _needs_unload(self, action):
        return (
            action.kind == RepairAction.DOCK
            and not action.use_bucket
            and action.context in (self.CONTEXT_COMBAT, self.CONTEXT_PASSIVE)
            and action.ship.has_equipment()
        )

    def _run(self, actions):
        """Carry out a plan. Returns the number of steps done."""
        if not actions:
            Log.log_debug_1("No ships to repair.")
            return 0
        Log.log_debug_1(f"Repair plan: {actions}")
        for action in actions:
            name = None
            if action.kind == RepairAction.DOCK_BUCKET:
                ship = shp.ships.ship_pool.get(action.ship)
                name = ship.name if ship is not None else None
            Log.log_msg(f"Repair plan: {action.describe(name)}")

        unload = [a.ship for a in actions if self._needs_unload(a)]
        if unload:
            equ.equipment.goto()
            for ship in unload:
                fsw.fleet_switcher.unload_ship(ship)

        self.goto()
        done = 0
        for action in actions:
            if action.kind == RepairAction.DOCK:
                if not self.docks_are_available:
                    break
                self._dock_ship(action)
            elif not self._bucket_dock(action):
                continue
            done += 1
        return done

    def _dock_ship(self, action):
        ship = action.ship
        idx = self._repair_list_index(ship)
        self._select_dock()
        self._check_repair_sort()
        self._select_ship(idx, ship)
        status = self._start_repair(ship, action)

        if action.context == self.CONTEXT_COMBAT:
            com.combat.set_next_sortie_time(
                timedelta(0) if status == self.BUCKET_USED else ship.repair_time_delta
            )
        if status == self.BUCKET_USED:
            ship.repair()
            sts.stats.repair.buckets_used += 1
            self._spend_bucket()

        kca_u.kca.wait("left", "nav|side_menu_home.png")

    def _repair_list_index(self, ship):
        for idx, listed in enumerate(self._local_ships_sorted_by_repair):
            if listed.production_id == ship.production_id:
                return idx
        raise ValueError(f"{ship} is not in the ship pool.")

    @staticmethod
    def _spend_bucket():
        bucket = sts.stats.rsc.bucket
        if bucket is not None and bucket > 0:
            sts.stats.rsc.bucket = bucket - 1

    def _select_dock(self):
        # the ship list slides in over the right side of the screen
        before = kca_u.kca.snapshot("right")
        kca_u.kca.wait_and_click("left", "repair|empty_dock.png")
        kca_u.kca.wait_region_change("right", before)

    def _check_repair_sort(self):
        if not kca_u.kca.exists("upper_right", "repair|repairlist_icon.png"):
            Log.log_msg("Changing repair list sort.")
            sort_button = Region(1125, 155, 58, 26)
            kca_u.kca.click_until(
                sort_button,
                ("upper_right", "repair|repairlist_icon.png"),
                per_try_wait=1,
                max_tries=5,
            )

    def _select_ship(self, idx, ship):
        page = idx // 10 + 1
        Log.log_msg(f"Selecting lvl{ship.level} {ship.name} (pg{page}#{idx}).")
        if page != self.current_repair_list_page:
            tot_pages = (shp.ships.ship_count - 1) // 10 + 1
            nav.navigate_list.to_page(
                tot_pages,
                self.current_repair_list_page,
                page,
                nav.navigate_list.OP_MODE_REPAIR,
            )
            self.current_repair_list_page = page
        repair_list_region = Region(596, 187 + (idx % 10 * 48), 500, 31)
        kca_u.kca.click(repair_list_region)
        kca_u.kca.r["top"].hover()
        kca_u.kca.wait("right", "repair|repair_confirm_1.png")

    def _start_repair(self, ship, action):
        status = self.BUCKET_NOT_USED
        Log.log_msg(
            f"Ship repair time of {KCTime.timedelta_to_str(ship.repair_time_delta)}."
        )
        if action.use_bucket:
            Log.log_msg("Using bucket to repair.")
            kca_u.kca.click_existing("right", "repair|bucket_switch.png", cached=True)
            status = self.BUCKET_USED

        kca_u.kca.click_existing("right", "repair|repair_confirm_1.png", cached=True)
        kca_u.kca.r["top"].hover()
        kca_u.kca.wait_and_click("lower", "repair|repair_confirm_2.png")
        kca_u.kca.r["top"].hover()
        api.api.update_from_api({KCSAPIEnum.REPAIR_DOCKS})
        sts.stats.repair.repairs_done += 1
        if action.context == self.CONTEXT_PASSIVE:
            sts.stats.repair.passive_repairs_done += 1
        return status

    def _has_dock_bucket_assets(self):
        paths = [
            kca_u.kca._create_asset_path(asset)
            for asset in (self.DOCK_BUCKET_ASSET, self.DOCK_BUCKET_CONFIRM_ASSET)
        ]
        if all(os.path.isfile(path) for path in paths):
            return True
        if not self._warned_missing_dock_bucket:
            self._warned_missing_dock_bucket = True
            Log.log_warn(
                "Cannot use a bucket on a dock that is already repairing: "
                f"{self.DOCK_BUCKET_ASSET} / {self.DOCK_BUCKET_CONFIRM_ASSET} "
                "not captured yet. Keeping a dock free only works on the ship "
                "going in."
            )
        return False

    def _bucket_dock(self, action):
        """Use a bucket on a dock that is already repairing (rule B)."""
        if not self._has_dock_bucket_assets():
            return False
        repairing = sorted(
            (dock for dock in self.docks if dock.is_repairing),
            key=lambda dock: dock.dock_id,
        )
        target = [i for i, dock in enumerate(repairing) if dock.dock_id == action.dock_id]
        if not target:
            return False
        # the dock crane swings over the button for a few seconds after a
        # ship goes in: look again until every repairing dock shows one
        buttons = []
        for _ in range(self.DOCK_BUCKET_TRIES):
            buttons = self._one_match_per_row(
                kca_u.kca.find_all("right", self.DOCK_BUCKET_ASSET)
            )
            if len(buttons) == len(repairing):
                break
            kca_u.kca.sleep(1)
        if len(buttons) != len(repairing):
            Log.log_warn(
                f"Found {len(buttons)} dock bucket buttons for {len(repairing)} "
                "repairing docks; bucket not used."
            )
            return False
        ship = shp.ships.ship_pool.get(action.ship)
        name = ship.name if ship is not None else action.ship
        Log.log_msg(
            f"Using bucket on dock {action.dock_id} ({name}) to keep a dock free."
        )
        kca_u.kca.click_and_wait(
            buttons[target[0]], expect=("lower", self.DOCK_BUCKET_CONFIRM_ASSET)
        )
        kca_u.kca.click_and_wait(
            kca_u.kca.find("lower", self.DOCK_BUCKET_CONFIRM_ASSET),
            vanish=("lower", self.DOCK_BUCKET_CONFIRM_ASSET),
        )
        kca_u.kca.r["top"].hover()
        for dock in self.docks:
            if dock.dock_id == action.dock_id:
                self._ship_repaired(dock.ship_id)
                dock.clear()
        sts.stats.repair.buckets_used += 1
        self._spend_bucket()
        return True

    @staticmethod
    def _one_match_per_row(matches):
        """find_all gives every position over the similarity, so one button
        shows up several times a few pixels apart. Keep the best match of
        each group, top to bottom (docks are stacked vertically)."""
        rows = []
        for match in sorted(matches, key=lambda m: m.y):
            if rows and match.y - rows[-1][0].y < max(match.h // 2, 1):
                rows[-1].append(match)
            else:
                rows.append([match])
        return [max(row, key=lambda m: m.similarity) for row in rows]

    @property
    def _local_ships_sorted_by_repair(self):
        return sorted(
            shp.ships.ship_pool.values(),
            key=lambda ship: (ship.hp_p, ship.sort_id, ship.production_id),
        )


repair = RepairCore()
