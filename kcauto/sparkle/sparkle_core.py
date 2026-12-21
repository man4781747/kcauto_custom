"""
Auto sparkle: sail destroyers as the flagship of fleet 1 to 1-1 until their morale
reaches ``sparkle.target_morale``.

One step per kca_loop, so expeditions coming home are handled in between:
  - a ship sparkle put in fleet 1 (target or escort) leaves only after all its equipment is unloaded;
  - a ship that left fleet 1 moderately damaged or worse is sent to repair
    (repair.repair_ships_now, when the repair module has it);
  - otherwise fleet 1 is made up (target + escorts, with their equipment) when needed,
    resupplied, and sails to 1-1 once, fighting the night battle at every node.
    Before the sortie the quest module turns in and takes the sortie quests 1-1 can
    progress, when it is due (first sortie, daily reset, a tracked quest due).
The choices are made by sparkle.planner; this module only reads the game and drives it.
"""

import copy
from datetime import datetime, timedelta

import combat.combat_core as com
import combat.lbas_core as lbas
import config.config_core as cfg
import fleet.fleet_core as flt
import fleet_switcher.fleet_switcher_core as fsw
import nav.nav as nav
import quest.quest_core as qst
import repair.repair_core as rep
import resupply.resupply_core as res
import ships.equipment_core as equ
import ships.ships_core as shp
import stats.stats_core as sts
from constants import COMBAT_CONFIG, CONTEXT_SORTIE
from fleet.fleet import Fleet
from kca_enums.damage_states import DamageStateEnum
from kca_enums.fleet import FleetEnum
from kca_enums.fleet_modes import FleetModeEnum
from ships.equipment import Equipment
from sparkle import planner
from util.json_data import JsonData
from util.logger import Log

FLEET_ID = 1
SPARKLE_MAP = "1-1"
IDLE_WAIT = timedelta(minutes=15)
# A sparkle ship leaving fleet 1 this damaged or worse is sent to repair.
REPAIR_DAMAGE = DamageStateEnum.MODERATE


class SparkleCore(object):
    def __init__(self):
        self.next_check = datetime.now()
        # production ids of the ships sparkle put in fleet 1 (target and escorts);
        # each one has all its equipment unloaded before it leaves fleet 1
        self.member_ids = set()
        # production ids of the sparkle ships that left fleet 1 damaged, to repair next step
        self.repair_ids = set()
        self.sorties = 0
        self.quests_checked = False

    # ───────────── entry point ─────────────

    @property
    def enabled(self):
        return cfg.config.sparkle is not None and cfg.config.sparkle.enabled

    def run(self) -> bool:
        """One sparkle step. True when the game was touched."""
        if not self.enabled:
            self._release_quests()
            return False
        if datetime.now() < self.next_check:
            return False
        if com.combat.enabled and com.combat.time_to_sortie:
            return False  # the combat module goes first; it may need fleet 1
        if self._repair_damaged():
            return True

        conf = cfg.config.sparkle
        fleet = self._fleet()
        pool = self._movable_ships()
        target = planner.pick_target(
            pool,
            conf.target_morale,
            conf.min_level,
            current_flagship=fleet.ships[0] if fleet.ships else None,
        )

        self.member_ids &= {ship.production_id for ship in fleet.ships}  # moved away by others

        if target is None:
            # Everything is sparkled: the ships sparkle put in fleet 1 give their equipment back.
            if self._unload_leaving(fleet, set()):
                return True
            self._release_quests()
            Log.log_msg("Sparkle: no destroyer needs sparkle now.")
            self.next_check = datetime.now() + IDLE_WAIT
            return False
        if shp.ships.is_ship_pool_full():
            Log.log_warn("Sparkle: port is full, cannot sortie.")
            self.next_check = datetime.now() + IDLE_WAIT
            return False

        plan = self._plan(target, pool)
        if plan is None:
            self.next_check = datetime.now() + IDLE_WAIT
            return True
        # Ships of an earlier sparkle that are not in the new fleet: unload them first, one step.
        if self._unload_leaving(fleet, {ship.production_id for ship in plan.ships}):
            return True
        if not self._is_loaded(fleet, plan):
            Log.log_msg(
                "Sparkle: fleet 1 -> "
                + ", ".join(
                    f"{s.name} Lv{s.level} M{s.morale} {[e.model_id for e in s.equipments]}"
                    for s in plan.ships
                )
            )
            if not self._apply(plan):
                self.next_check = datetime.now() + IDLE_WAIT
                return True
        self.member_ids = {ship.production_id for ship in plan.ships}

        self._resupply()
        sortied = self._sortie()
        if sortied:
            self.sorties += 1
            ship = shp.ships.get_ship_from_production_id(target.production_id)
            Log.log_success(
                f"Sparkle: sortie {self.sorties} done, {ship.name} Lv{ship.level} "
                f"morale {ship.morale}/{conf.target_morale}."
            )
        else:
            Log.log_warn("Sparkle: sortie to 1-1 failed; trying again later.")
            self.next_check = datetime.now() + IDLE_WAIT
        return True

    # ───────────── state ─────────────

    def _fleet(self) -> Fleet:
        return flt.fleets.fleets[flt.fleets.ACTIVE_FLEET_KEY][FLEET_ID]

    def _movable_ships(self):
        """Ships that may join fleet 1: those of fleet 1, and those in no fleet and not repairing."""
        fleet_ids = {ship.production_id for ship in self._fleet().ships}
        other_ids = {ship.production_id for ship in flt.fleets.ships_in_fleets} - fleet_ids
        repairing = set(rep.repair.ships_under_repair)
        return [
            ship
            for ship in shp.ships.ship_pool.values()
            if ship.production_id in fleet_ids
            or (ship.production_id not in other_ids and ship.production_id not in repairing)
        ]

    def _equipment_counts(self, keep_ex_of=()):
        """model id -> count of the equipment fleet_switcher may move for fleet 1."""
        protected = set()
        for fleet in flt.fleets.expedition_fleets:
            protected.update(ship.production_id for ship in fleet.ships)
        protected.update(rep.repair.ships_under_repair)

        equipments = list(equ.equipment.equipment_pool[equ.equipment.FREE])
        for ship in shp.ships.ship_pool.values():
            if ship.production_id in protected:
                continue
            equipments.extend(ship.equipments)
            if (
                ship.slot_ex is not None
                and ship.production_id not in keep_ex_of  # stays where it is
            ):
                equipments.append(ship.slot_ex)
        return planner.count_models(equipments)

    # ───────────── fleet switching ─────────────

    def _plan_fleet(self, target, pool):
        conf = cfg.config.sparkle
        fleet = self._fleet()
        current_ids = {ship.production_id for ship in fleet.ships}
        escorts = []
        if target.level < conf.escort_below_level and conf.escort_count > 0:
            escorts = planner.pick_escorts(
                pool,
                target,
                shp.ships.get_ship_family_id,
                count=conf.escort_count,
                level=conf.escort_level,
                current_ids=current_ids,
            )
            if len(escorts) < conf.escort_count:
                Log.log_warn(
                    f"Sparkle: only {len(escorts)} idle Lv{conf.escort_level} destroyers "
                    f"for escorts (wanted {conf.escort_count})."
                )

        members = [target] + escorts
        counts = self._equipment_counts(
            keep_ex_of={ship.production_id for ship in members}
        )
        plan = Fleet(FLEET_ID, FleetEnum.COMBAT, False)
        for index, ship in enumerate(members):
            is_target = index == 0
            models = planner.choose_equipment(
                ship,
                counts,
                self._can_equip,
                self._scorer(planner.attack_score if is_target else planner.defense_score),
                preferred=conf.attack_equipment if is_target else conf.defense_equipment,
            )
            temp_ship = copy.deepcopy(ship)  # slot_ex stays as it is
            temp_ship.equipments = [Equipment(model_id=model_id) for model_id in models]
            plan.add_ship(temp_ship)
        return plan

    @staticmethod
    def _scorer(score):
        cache = {}

        def score_of(model_id):
            if model_id not in cache:
                stats = Equipment(model_id=model_id).static_data or {}
                cache[model_id] = score(stats)
            return cache[model_id]

        return score_of

    @staticmethod
    def _can_equip(ship, model_id):
        equipment = Equipment(model_id=model_id)
        return len(equ.equipment.is_available_equipments(ship, [equipment])) == 1

    @staticmethod
    def _is_loaded(fleet, plan) -> bool:
        if [s.production_id for s in fleet.ships] != [s.production_id for s in plan.ships]:
            return False
        for active, wanted in zip(fleet.ships, plan.ships):
            have = sorted(e.model_id for e in active.equipments if e.model_id > 0)
            want = sorted(e.model_id for e in wanted.equipments)
            if have != want:
                return False
        return True

    def _plan(self, target, pool):
        """The fleet 1 to sail with ``target``, or None when the free equipment data cannot be loaded."""
        if not equ.equipment.free_equipment_initialized:
            stub = Fleet(FLEET_ID, FleetEnum.COMBAT, False)
            stub.add_ship(target)
            if not fsw.fleet_switcher._ensure_free_equipment_data_loaded([stub]):
                Log.log_error("Sparkle: free equipment data could not be loaded.")
                return None
            nav.navigate.to("home")
        return self._plan_fleet(target, pool)

    def _unload_leaving(self, fleet, staying_ids) -> bool:
        """
        Unload every equipment of the sparkle ships of fleet 1 that are not in ``staying_ids``;
        the other ships keep theirs. True when the game was touched.
        """
        leaving = [
            ship
            for ship in fleet.ships
            if ship.production_id in self.member_ids
            and ship.production_id not in staying_ids
        ]
        self.repair_ids.update(
            ship.production_id for ship in leaving if self._needs_repair(ship)
        )
        loaded = [ship for ship in leaving if ship.has_equipment()]
        if not loaded:
            self.member_ids -= {ship.production_id for ship in leaving}
            return False

        Log.log_msg(
            "Sparkle: unloading the equipment of "
            + ", ".join(ship.name for ship in loaded)
            + " before they leave fleet 1."
        )
        leaving_ids = {ship.production_id for ship in loaded}
        plan = Fleet(FLEET_ID, FleetEnum.COMBAT, False)
        for ship in fleet.ships:
            temp_ship = copy.deepcopy(ship)
            if ship.production_id in leaving_ids:
                temp_ship.equipments = []
                if temp_ship.slot_ex is not None:
                    temp_ship.slot_ex = Equipment()
            plan.add_ship(temp_ship)
        if not self._apply(plan):
            self.next_check = datetime.now() + IDLE_WAIT
        return True

    def _apply(self, plan) -> bool:
        if flt.fleets.combined_flag not in (None, FleetModeEnum.STANDARD):
            fsw.fleet_switcher.set_combined_mode(FleetModeEnum.STANDARD)
        if not fsw.fleet_switcher.apply([plan]):
            Log.log_error("Sparkle: fleet switch failed.")
            nav.navigate.to("home")
            return False
        # refresh_home already waits for and processes the new PORT data; waiting for
        # PORT again here would sit out the 30 s API timeout.
        nav.navigate.to("refresh_home")
        if not fsw.fleet_switcher.verify_equipment_plan():
            Log.log_warn("Sparkle: fleet 1 equipment differs from the plan; sailing anyway.")
        return True

    # ───────────── repair ─────────────

    @staticmethod
    def _needs_repair(ship) -> bool:
        damage = ship.damage
        if damage is None or damage in (DamageStateEnum.RETREATED, DamageStateEnum.REPAIRING):
            return False
        return damage >= REPAIR_DAMAGE

    def _repair_damaged(self) -> bool:
        """
        Repair the damaged sparkle ships that left fleet 1, through the repair module.
        Ships still in fleet 1 wait until they are unloaded and leave. True when the game was touched.
        """
        fleet_ids = {ship.production_id for ship in self._fleet().ships}
        ships = [
            ship
            for pid in self.repair_ids - fleet_ids
            if (ship := shp.ships.get_ship_from_production_id(pid)) is not None
            and self._needs_repair(ship)
        ]
        self.repair_ids &= fleet_ids  # the others are handled now or no longer damaged
        if not ships:
            return False
        repair_now = getattr(rep.repair, "repair_ships_now", None)
        if repair_now is None:
            return False  # no such repair module yet: passive repair takes care of them
        Log.log_msg("Sparkle: repairing " + ", ".join(ship.name for ship in ships) + ".")
        result = repair_now(ships)
        for ship in ships:
            state = result.get(ship.production_id)
            if state is True:
                Log.log_msg(f"Sparkle: {ship.name} repaired with a bucket.")
            elif state is None:
                Log.log_msg(f"Sparkle: no free dock for {ship.name}; passive repair will handle it.")
            else:
                Log.log_msg(f"Sparkle: {ship.name} in a dock until {state}.")
        nav.navigate.to("home")
        return True

    # ───────────── quests ─────────────

    def _manage_quests(self):
        """
        Turn in done quests and take the sortie quests 1-1 can progress, with the quest
        module's own rules (expedition quests stay, the quest slot limit holds). Runs on
        the first sparkle sortie and then when the quest module says a check is due.
        The sortie quests left active are kept through the expedition checks.
        Needs the 1-1 sortie settings in place (sortie queue, map data, fleet 1).
        """
        quest = qst.quest
        if not quest.enabled:
            return
        if self.quests_checked and not quest.need_to_check(None):
            return
        quest.goto()
        quest.manage_quests(CONTEXT_SORTIE, fast_check=False)
        sts.stats.quest.times_checked += 1
        self.quests_checked = True
        quest.keep_active_ids = {
            q.quest_id for q in quest.active_quest_list if q.category.is_sortie()
        }
        if quest.keep_active_ids:
            Log.log_msg(
                "Sparkle: sortie quests kept active: "
                + ", ".join(q.name for q in quest.active_quest_list if q.quest_id in quest.keep_active_ids)
            )

    def _release_quests(self):
        """No more sparkle sorties for now: the quest module may deactivate them again."""
        qst.quest.keep_active_ids = set()
        self.quests_checked = False

    # ───────────── resupply and sortie ─────────────

    def _resupply(self):
        fleet = self._fleet()
        was_enabled = fleet.enabled
        fleet.enabled = True
        try:
            if res.resupply.need_to_resupply:
                res.resupply.goto()
                res.resupply.resupply_fleets()
        finally:
            fleet.enabled = was_enabled

    def _sortie(self) -> bool:
        """Sail fleet 1 to 1-1 once with the default combat settings; the combat settings are restored after."""
        combat_cfg = cfg.config.combat
        saved_cfg = dict(vars(combat_cfg))
        saved_lbas = lbas.lbas.enabled
        saved_enabled = com.combat.enabled
        saved_next = com.combat.next_sortie_time
        saved_queue = list(com.combat.get_sortie_queue())
        try:
            combat_cfg._enabled = True  # fleets.combat_fleets reads it
            combat_cfg.sortie_map = SPARKLE_MAP
            combat_cfg.config_override(JsonData.load_json(COMBAT_CONFIG + "default.json"))
            combat_cfg.fleet_mode = FleetModeEnum.STANDARD.value
            com.combat.enabled = True
            com.combat.load_map_data(combat_cfg.sortie_map)
            # night battle at every node (boss included), as the user asked
            combat_cfg.node_night_battles = [
                f"{name}:True" for name in com.combat.map_data.nodes
            ]
            com.combat.set_sortie_queue([combat_cfg.sortie_map])  # quests read it
            self._manage_quests()
            com.combat.goto()
            return bool(com.combat.conduct_sortie())
        finally:
            vars(combat_cfg).clear()
            vars(combat_cfg).update(saved_cfg)
            lbas.lbas.enabled = saved_lbas
            com.combat.enabled = saved_enabled
            com.combat.next_sortie_time = saved_next
            com.combat.set_sortie_queue(saved_queue)


sparkle = SparkleCore()
