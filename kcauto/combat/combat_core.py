from datetime import datetime, timedelta
from operator import sub
import time

import api.api_core as api
import combat.event_reset as erst
import combat.lbas_core as lbas
import config.config_core as cfg
import fleet.fleet_core as flt
import repair.repair_core as rep
import ships.ships_core as shp
import stats.stats_core as sts
import util.kca as kca_u
from combat.map_data import MapData
from combat.node import MapNode, EmptyNode
from combat.screen_shot import ScreenShot
from config.macro import GIMMICK, GIMMICK_TEMPLATE
from constants import DEFAULT, NEAR_EXACT
from util.core_base import CoreBase
from util.json_data import JsonData
from util.kc_time import KCTime
from util.logger import Log
from kca_enums.damage_states import DamageStateEnum
from kca_enums.event_difficulties import EventDifficultyEnum
from kca_enums.fatigue_states import FatigueStateEnum
from kca_enums.formations import FormationEnum
from kca_enums.kcsapi_paths import KCSAPIEnum
from kca_enums.maps import MapEnum
from kca_enums.ship_types import ShipTypeEnum
from kca_enums.sorite_rank import SortieRankEnum


class CombatCore(CoreBase):
    COMBAT_APIS = {
        KCSAPIEnum.SORTIE_NEXT,
        KCSAPIEnum.SORTIE_BATTLE,
        KCSAPIEnum.SORTIE_NIGHTBATTLE,
        KCSAPIEnum.SORTIE_AIRBATTLE,
        KCSAPIEnum.SORTIE_LD_AIRBATTLE,
        KCSAPIEnum.SORTIE_LD_SHOOTING,
        KCSAPIEnum.SORTIE_N2D,
        KCSAPIEnum.SORTIE_NIGHT_ONLY,
        KCSAPIEnum.SORTIE_ECF_BATTLE,
        KCSAPIEnum.SORTIE_ECF_NIGHTBATTLE,
        KCSAPIEnum.SORTIE_CF_BATTLE,
        KCSAPIEnum.SORTIE_CF_NIGHTBATTLE,
        KCSAPIEnum.SORTIE_CF_AIRBATTLE,
        KCSAPIEnum.SORTIE_CF_WATERBATTLE,
        KCSAPIEnum.SORTIE_CF_LD_AIRBATTLE,
        KCSAPIEnum.SORTIE_CF_LD_SHOOTING,
        KCSAPIEnum.SORTIE_CF_N2D,
        KCSAPIEnum.SORTIE_CF_NIGHT_ONLY,
        KCSAPIEnum.SORTIE_CF_EACH_NIGHT_ONLY,
        KCSAPIEnum.SORTIE_CF_ECF_BATTLE,
        KCSAPIEnum.SORTIE_CF_ECF_AIRBATTLE,
        KCSAPIEnum.SORTIE_CF_ECF_WATERBATTLE,
        KCSAPIEnum.SORTIE_CF_ECF_LD_AIRBATTLE,
        KCSAPIEnum.SORTIE_CF_ECF_LD_SHOOTING,
        KCSAPIEnum.PORT,
    }
    RESULT_APIS = {KCSAPIEnum.SORTIE_RESULT, KCSAPIEnum.SORTIE_CF_RESULT}
    SHIPDECK_API = {KCSAPIEnum.SORTIE_SHIPDECK}
    EQUIP_API = {KCSAPIEnum.SORTIE_END}
    MAP_API = {KCSAPIEnum.MAP_INFO_JSON}
    API_COMBAT_PHASES_TYPE1 = (
        "api_hougeki",
        "api_hougeki1",
        "api_hougeki2",
        "api_hougeki3",
    )
    API_COMBAT_PHASES_TYPE2 = ("api_opening_atack", "api_raigeki")
    API_COMBAT_PHASES_TYPE3 = ("api_kouku", "api_kouku2")
    NODE_TYPE_END = 0
    NODE_TYPE_COMBAT = 1
    NODE_TYPE_COMBAT_FINISH = 2
    NODE_TYPE_SELECT = 3
    NODE_TYPE_NOTHING = 4
    NODE_TYPE_FORMATION_SKIP = 5
    # Boss node: wait until the battle screen is ready (or stops moving) instead of a fixed 8 s.
    BOSS_SCREEN_TIMEOUT = 20
    BOSS_SCREEN_STABLE_SECONDS = 1.5
    BOSS_SCREEN_STABLE_RATIO = 0.001
    # Between nodes: look at the screen once no game API came for this long
    # (was 5 s, which every node waited out at least twice).
    NODE_API_QUIET_SECONDS = 1
    # Back at port: how long to wait for the port (or an expedition result over it)
    # to show, and how many clicks the expedition result screens may take.
    PORT_SCREEN_TIMEOUT = 20
    EXPEDITION_RESULT_MAX_CLICKS = 6
    BOSS_SCREEN_PROMPT = "prompt"  # next.png or the night battle prompt
    BOSS_SCREEN_STILL = "still"  # the boss dialogue, waiting for a click
    MAP_NODE = 0
    RANKENUM = 1
    GIMMICK_CLEAR_REMAINING = "clear_remaining"
    GIMMICK_TIMESTAMP = "timestamp"
    GIMMICK_MAP_STAGE_REQUIRE = "map_stage_required"
    GIMMICK_MIN_RANK = "min_rank"
    GIMMICK_NODE_JSON = "node_json"
    # After a battle: stop clicking through the result on any of these.
    AFTER_RESULT_CHECKS = (
        ("left", "nav|home_menu_sortie.png"),
        ("lower_right", "combat|combat_flagship_dmg.png"),
        ("lower", "combat|fcf_retreat_ship.png"),
        ("kc", "combat|combat_retreat.png"),
    )

    module_name = "combat"
    module_display_name = "Combat"
    available_maps = {}
    next_sortie_time = datetime.now()
    select_nodes = []
    node_edges = None
    map_data = None
    current_node: MapNode = None
    nodes_run = []
    combat_nodes_run = []
    rescued_ships = []
    boss_api = False
    map_cleared = False
    sortie_queue = []
    first_init = True
    combat_api_listener_enable = True
    # Set once the port API came in during a sortie: the sortie is over, whatever
    # the screen shows (an expedition result can cover the port right away).
    port_reached = False
    last_battle: dict[str, SortieRankEnum | MapNode] = {}

    gimmick_list = {}
    gimmick_attampt = None

    def __init__(self):
        """
        Method to init combat module
        Args:
            sortie_map (str): The current sortie map, ex: "3-5", if input is empty, reload setting in config only
        """
        self.update_from_config()
        self.gimmick_init()

    def update_from_config(self):
        super().update_from_config()
        if self.enabled:
            self.set_next_sortie_time()

    def update_from_combat_map(self, value):
        """
        Method to update the utility data for combat module
        only runs in auto select sortie map mode

        Args:
            value (str): The current sortie map, ex: "3-5"
        """
        """No map has been selected yet, it will be selected by auto map select in quest module"""
        if value == "":
            return

        if self.enabled:
            quest_name_len = len(value.split("-")[-1])
            if quest_name_len > 1:
                value = value[: -quest_name_len - 1]

            self.load_map_data(MapEnum(value))
            self.set_next_sortie_time()
        else:
            raise ValueError(
                "Using auto select sortie map mode but combat module disabled"
            )

    def update_combat_map_list(self, data):
        Log.log_debug_1("Updating Combat map data from API.")
        self.available_maps = {}
        event_map_id_start = None
        for map_data in data:
            api_id = map_data["api_id"]
            if api_id < 400:
                map_enum = MapEnum(f"B-{str(api_id)[0]}-{str(api_id)[1]}")

                self.available_maps[map_enum.world_and_map] = {
                    "enum": map_enum,
                    "cleared": map_data["api_cleared"] == 1,
                }

                MULTI_STAGE_MAP_ID = [72, 73, 75, 56]
                if api_id in MULTI_STAGE_MAP_ID:
                    self.available_maps[map_enum.world_and_map]["gauge_num"] = (
                        map_data["api_gauge_num"]
                        if "api_required_defeat_count" in map_data
                        else self.last_gauge(map_enum)
                    )

            else:
                if event_map_id_start is None:
                    event_map_id_start = api_id
                event_map_delta = api_id - event_map_id_start + 1
                map_enum = MapEnum(f"B-E-{event_map_delta}")

                self.available_maps[map_enum.world_and_map] = {
                    "enum": map_enum,
                    "cleared": map_data.get("api_cleared", 0) == 1,
                    "lbas_bases": map_data.get("api_air_base_decks", []),
                    "difficulty": EventDifficultyEnum(
                        map_data["api_eventmap"]["api_selected_rank"]
                    ),
                    "gauge_num": map_data["api_gauge_num"],
                }

    def last_gauge(self, enum: MapEnum):

        if enum.world_and_map_enum == MapEnum.W5_6 :
            return 3
        elif enum.world_and_map_enum == MapEnum.W7_2 :
            return 2
        elif enum.world_and_map_enum == MapEnum.W7_3 :
            return 2
        elif enum.world_and_map_enum == MapEnum.W7_5 :
            return 3
        else:
            return 0

    def should_and_able_to_sortie(self, ignore_supply=False):
        """
        @note Port api needs to be updated before using this function
        """
        if not self.enabled or not self.time_to_sortie:
            return False
        if cfg.config.combat.port_check:
            if shp.ships.is_ship_pool_full():
                Log.log_msg("Port is full.")
                self.set_next_sortie_time(15)
                return False
        if (
            cfg.config.combat.sortie_map == MapEnum.auto_map_select
        ):  # No map available in auto sortie map select mode
            return False
        if cfg.config.combat.sortie_map.world == "E":
            if shp.ships.is_ship_pool_full(is_event=True):
                Log.log_warn("Port is too full for event map.")
                self.set_next_sortie_time(15)
                return False
        if cfg.config.combat.check_fatigue:
            # fleet update
            for fleet in flt.fleets.combat_fleets:
                if fleet.highest_fatigue > FatigueStateEnum.NO_FATIGUE:
                    Log.log_warn("Combat fleet is fatigued.")
                    self.set_next_sortie_time(49 - fleet.lowest_morale)
                    return False
        for fleet in flt.fleets.combat_fleets:
            if fleet.under_repair:
                Log.log_warn("Combat fleet is under repair.")
                self.set_next_sortie_time(rep.repair.soonest_complete_time)
                return False
            if fleet.needs_repair:
                Log.log_warn("Combat fleet needs repair.")
                if rep.repair.docks_are_available:
                    self.set_next_sortie_time()
                else:
                    self.set_next_sortie_time(rep.repair.soonest_complete_time)
                return False
            if fleet.needs_resupply and ignore_supply == False:
                Log.log_warn("Combat fleet needs resupply.")
                return False
        return True

    def set_next_sortie_time(self, value=timedelta(seconds=0), override=False):
        if isinstance(value, timedelta):
            proposed_sortie_time = datetime.now() + value
        elif isinstance(value, datetime):
            proposed_sortie_time = value
        elif isinstance(value, int):
            proposed_sortie_time = datetime.now() + timedelta(minutes=value)
        if proposed_sortie_time > self.next_sortie_time or override:
            self.next_sortie_time = proposed_sortie_time
            Log.log_msg(
                f"Next sortie at {KCTime.datetime_to_str(self.next_sortie_time)}"
            )

    def _validate_sortie_map(self, sortie_map):
        if sortie_map.world_and_map in self.available_maps:
            return True
        return False

    @property
    def _sortie_map_is_cleared(self):
        if self.available_maps[cfg.config.combat.sortie_map.world_and_map]["cleared"]:
            return True
        return False

    @property
    def sortie_map_stage(self):
        return self.available_maps[cfg.config.combat.sortie_map.world_and_map][
            "gauge_num"
        ]

    def load_map_data(self, sortie_map):
        if self.map_data is None or self.map_data.enum != sortie_map.world_and_map:
            Log.log_debug_1("Loading map with " + str(sortie_map.world_and_map))
            data = JsonData.load_json(f"data|combat|{sortie_map.world_and_map}.json")
            self.map_data = MapData(sortie_map, data)

    @property
    def time_to_sortie(self):
        if datetime.now() >= self.next_sortie_time:
            return True
        return False

    def conduct_sortie(self):
        return self._conduct_sortie(cfg.config.combat.sortie_map)

    def _conduct_sortie(self, sortie_map: MapEnum):
        if not self._validate_sortie_map(sortie_map):
            Log.log_warn(f"Map {sortie_map.world_and_map} is not available.")

            if sortie_map.is_eo:
                Log.log_warn(
                    f"EO map {sortie_map.world_and_map} is not available, likely due to not meeting requirements."
                )

                if cfg.config.combat.sortie_map_read_only == MapEnum.auto_map_select:
                    Log.log_msg(
                        "Auto map select mode is on, attempting to finish precondition map."
                    )
                    self.insert_sortie_queue(
                        MapEnum(
                            "B-" + str(sortie_map.world) + "-" + str(sortie_map.map - 1)
                        )
                    )
            else:
                Log.log_error(f"Disabling combat module.")
                self.enabled = False

            return False
        self._select_world(sortie_map)
        time_to_rest = lbas.lbas.manage_lbas()
        if time_to_rest:
            Log.log_warn("LBAS is fatigued.")
            self.set_next_sortie_time(time_to_rest)
            return False
        self._select_map(sortie_map)
        if self._begin_sortie():
            self.nodes_run = []
            self.combat_nodes_run = []
            self.rescued_ships = []
            sts.stats.combat.combat_sorties += 1
            self._handle_combat(sortie_map)
            self.check_clear_stop()
            if self.enabled:
                self.set_next_sortie_time()
            return True
        return False

    def _select_world(self, sortie_map):
        kca_u.kca.click_existing("lower", f"combat|c_world_{sortie_map.world}.png")

    def _select_map(self, sortie_map):
        if sortie_map.world == "E":
            self._select_event_map(sortie_map)
        else:
            self._select_normal_map(sortie_map)

    def _select_normal_map(self, sortie_map):
        if self.map_data.page == 2:
            kca_u.kca.click_existing("right", "combat|c_world_eo_arrow.png")
        kca_u.kca.r["top"].hover()
        kca_u.kca.click_existing("kc", f"combat|c_world_{sortie_map.world_and_map}.png")
        kca_u.kca.r["top"].hover()

    def _select_event_map(self, sortie_map):
        cur_page = 1
        if sortie_map.world == "E":
            while cur_page < self.map_data.page:
                kca_u.kca.r["top"].hover()
                kca_u.kca.wait_and_click(
                    "kc", f"combat|_event_next_page_{cur_page}.png", 5 , DEFAULT
                )
                cur_page += 1
        kca_u.kca.r["top"].hover()
        kca_u.kca.wait_and_click(
            "kc", f"combat|_event_world_{sortie_map.world_and_map}.png", 5, NEAR_EXACT
        )
        if erst.reset.need_to_reset:
            erst.reset.reset_event_difficulty()
        else:
            while not kca_u.kca.exists("lower_right", "global|sortie_select.png"):
                kca_u.kca.r["center"].click()
                kca_u.kca.sleep(1)
        kca_u.kca.r["top"].hover()

    def _begin_sortie(self):
        if kca_u.kca.click_existing("lower_right", "global|sortie_select.png"):
            kca_u.kca.r["top"].hover()
            kca_u.sleep(2)

            sortie_button_asset = "combat|combat_start.png"
            if lbas.lbas.enabled and len(lbas.lbas.assignable_lbas_groups) > 0:
                sortie_button_asset = "combat|combat_start_lbas.png"

            if flt.fleets.strike_force_fleet:
                kca_u.kca.wait_and_click("upper_right", "fleet|fleet_3.png")

            if kca_u.kca.click_existing("lower_right", sortie_button_asset):
                for fleet in flt.fleets.combat_fleets:
                    Log.log_msg(fleet)
                    Log.log_msg(fleet.detailed_fleet_status)
                Log.log_msg("Starting sortie.")
                return True
            Log.log_warn("Cannot start combat.")
        return False

    def check_clear_stop(self):
        if cfg.config.combat.clear_stop and (self._sortie_map_is_cleared or self.map_cleared):
            Log.log_msg(f"Map has been cleared.")
            self.enabled = False
        self.map_cleared = False

    def _handle_combat(self, sortie_map):

        # Sortie start
        self.port_reached = False
        kca_u.kca.r["top"].hover()
        result = api.api.update_from_api(
            {KCSAPIEnum.SORTIE_START, KCSAPIEnum.MAP_INFO_JSON}, process_all=False
        )
        lbas.lbas.assign_lbas(self.map_data)

        conducting_sortie = True
        while conducting_sortie == True:
            # Go to next acrion needed node
            node_type = self._cycle_between_nodes(sortie_map)

            if (
                node_type == self.NODE_TYPE_COMBAT
                or node_type == self.NODE_TYPE_COMBAT_FINISH
                or node_type == self.NODE_TYPE_FORMATION_SKIP
            ):
                Log.log_debug_1(f"Node type combat {self.current_node.name}.")

                if node_type == self.NODE_TYPE_COMBAT:
                    self._resolve_smoke_prompt()

                    self._resolve_formation_prompt()
                    # api.api.update_from_api(self.COMBAT_APIS, need_all=False)

                self.combat_nodes_run.append(self.current_node)

                if self.current_node.boss_node or self.boss_api:
                    self._handle_boss_screen()

                while True:
                    shot = self._screen()
                    if shot.exists("lower_right_corner", "global|next.png"):
                        break
                    if shot.exists("kc", "global|combat_nb_fight.png"):
                        Log.log_debug_1("Night battle prompt.")

                        self._resolve_night_battle_prompt()
                        # if self._resolve_night_battle_prompt():
                        # api.api.update_from_api(self.COMBAT_APIS, need_all=False)

                        kca_u.kca.r["lbas"].hover()

                # api update
                node_type = self._cycle_between_nodes(sortie_map)

                Log.log_debug_1("Battle animations complete.")

                sts.stats.combat.nodes_fought += 1
                for fleet in flt.fleets.combat_fleets:
                    kca_u.kca.wait("lower_right_corner", "global|next.png")
                    kca_u.kca.r["center"].click()
                    kca_u.kca.r["lbas"].hover()
                    kca_u.kca.wait("kc", "combat|mvp_marker.png")
                    fleet.visual_health_check(kca_u.kca.r["check_damage_combat"])
                    Log.log_msg(fleet)
                    Log.log_msg(fleet.detailed_fleet_status)
                # One capture per round for the four checks; the checks after the
                # loop use the same capture, so the screen that ended the loop
                # is the one they see.
                shot = None
                while not self.port_reached:
                    shot = self._screen()
                    if any(shot.exists(*check) for check in self.AFTER_RESULT_CHECKS):
                        break
                    kca_u.kca.r["combat_click"].click()
                    kca_u.kca.sleep(0.3, 0.5)  # 0.3-0.8 s between clicks, like a person
                    self._drain_node_apis(timeout=0.2)

                if self.port_reached:
                    # The port API came in: back home, even if an expedition
                    # result screen already covers the port menu.
                    Log.log_debug_1("Port API received: back to port.")
                    conducting_sortie = False
                elif shot.exists("lower", "combat|fcf_retreat_ship.png"):
                    Log.log_error("FCF prompt is not supported yet. T^T")
                    # self._resolve_fcf_prompt()
                elif shot.exists("kc", "combat|combat_retreat.png"):
                    Log.log_debug_1("Continue sortie prompt.")
                    if self._resolve_continue_sortie_prompt():
                        Log.log_debug_1("Continue button pressed")
                        # api.api.update_from_api({KCSAPIEnum.SORTIE_SHIPDECK})
                    else:
                        kca_u.kca.wait("left", "nav|home_menu_sortie.png")
                        conducting_sortie = False
                elif shot.exists("lower_right", "combat|combat_flagship_dmg.png"):
                    Log.log_debug_1("Flagship heavily damaged.")
                    conducting_sortie = False
                elif shot.exists("left", "nav|home_menu_sortie.png"):
                    Log.log_debug_1("Back to port.")
                    conducting_sortie = False

            elif node_type == self.NODE_TYPE_SELECT:
                Log.log_msg(f"Node type select {self.current_node.name}.")
                next_node = cfg.config.combat.node_selects.get(
                    self.current_node.name, None
                )
                if not next_node:
                    raise ValueError("Node select not defined.")
                else:
                    Log.log_msg(f"Selecting node {next_node}")
                    self.map_data.nodes[next_node].select()
            elif node_type == self.NODE_TYPE_NOTHING:
                Log.log_debug_1(f"Node type nothing {self.current_node.name}.")
                self._update_last_node()
            elif node_type == self.NODE_TYPE_END:
                Log.log_debug_1(f"Node type end {self.current_node.name}.")
                self._update_last_node()
                conducting_sortie = False

            self.gimmick_judge(node_type=node_type)

        self._click_until_port()
        self._finish_at_port()
        Log.log_msg(f"Sortie handling complete.")

        return

    def _click_until_port(self):

        while not self.port_reached:
            api_result = api.api.update_from_api(
                {KCSAPIEnum.PORT} | self.EQUIP_API,
                process_all=True,
                timeout=5,
            )

            if KCSAPIEnum.PORT.name in api_result:
                self.port_reached = True
                break

            if kca_u.kca.exists("left", "nav|home_menu_sortie.png"):
                break

            kca_u.kca.r["combat_click"].click()

    def _finish_at_port(self):
        """Back at port. An expedition that came home during the sortie can show
        its result screen (the gear "next" button) over the port right away:
        click through it, then receive any expedition still flagged."""
        at_home = ("left", "nav|home_menu_sortie.png")
        result_next = ("lower_right_corner", "global|next.png")
        kca = kca_u.kca
        seen = {}

        def settled():
            shot = self._screen()
            seen["home"] = shot.exists(*at_home)
            seen["result"] = not seen["home"] and shot.exists(*result_next)
            return seen["home"] or seen["result"]

        kca.poll_until(settled, self.PORT_SCREEN_TIMEOUT)
        if seen.get("result"):
            Log.log_msg("Expedition result shown at port; receiving it.")
            if kca.click_until(
                kca.r["shipgirl"],
                at_home,
                per_try_wait=3,
                max_tries=self.EXPEDITION_RESULT_MAX_CLICKS,
                raise_on_fail=False,
            ):
                sts.stats.expedition.expeditions_received += 1
                import quest.quest_core as qst

                qst.quest.is_quest_dom_cache_dirty = True
            else:
                Log.log_warn("Expedition result screen did not close.")
        if kca.exists(*at_home):
            kca.receive_expedition()

    def _screen(self):
        """One capture of the game screen for several checks (see ScreenShot)."""
        return ScreenShot()

    def _drain_node_apis(self, timeout):
        """Read the game APIs of a sortie; note when the port API came in."""
        api_result = api.api.update_from_api(
            self.COMBAT_APIS
            | self.RESULT_APIS
            | self.SHIPDECK_API
            | self.EQUIP_API
            | self.MAP_API,
            process_all=False,
            needed_all=False,
            timeout=timeout,
        )
        if KCSAPIEnum.PORT.name in api_result:
            self.port_reached = True
        return api_result

    def _cycle_between_nodes(self, sortie_map):
        Log.log_debug_1("Between nodes.")

        while True:
            api_result = {"mock": "data"}
            while api_result != {}:
                api_result = self._drain_node_apis(self.NODE_API_QUIET_SECONDS)

            if self.port_reached:
                # Back at port: whatever shows now (an expedition result has a
                # "next" button too) is not a battle.
                Log.log_debug_1("Port API received: the sortie is over.")
                return self.NODE_TYPE_END

            # one capture for every check of this round
            shot = self._screen()
            if shot.exists("kc", "combat|compass.png"):
                Log.log_msg("Spinning compass.")
                kca_u.kca.click_existing("kc", "combat|compass.png", cached=True)
                kca_u.kca.r["top"].hover()
            elif shot.exists(
                "formation_line_ahead", "fleet|formation_line_ahead.png"
            ) or shot.exists(
                "formation_combined_fleet_1", "fleet|formation_combined_fleet_1.png"
            ):
                return self.NODE_TYPE_COMBAT
            elif shot.exists("lower_right_corner", "global|next.png"):
                return self.NODE_TYPE_COMBAT_FINISH
            elif self.current_node.selection_node:
                return self.NODE_TYPE_SELECT
            elif shot.exists("lower_right_corner", "global|next_alt.png"):
                # resource node end
                return self.NODE_TYPE_END
            elif shot.exists("kc", "global|combat_nb_fight.png"):
                return self.NODE_TYPE_FORMATION_SKIP
            elif shot.exists("left", "nav|home_menu_sortie.png"):
                # back at home already
                return self.NODE_TYPE_END

    def _resolve_smoke_prompt(self):

        if self.current_node.name in cfg.config.combat.node_smoke:
            Log.log_msg("Smoke activated in config")
            if kca_u.kca.click_existing("lower", "fleet|smoke_disable.png"):
                Log.log_debug_1("Smoke activated")
            else:
                Log.log_debug_1("Smoke button not found")

    def _resolve_formation_prompt(self):
        Log.log_debug_1("Resolving formation prompt.")

        formation = (
            FormationEnum.COMBINED_FLEET_4
            if flt.fleets.combined_fleet
            else FormationEnum.VANGUARD
        )

        # if vanguard is not availible(not during a event)
        if not (
            kca_u.kca.exists("formation_vanguard", "fleet|formation_vanguard.png")
            or kca_u.kca.exists(
                "formation_combined_fleet_4", "fleet|formation_combined_fleet_4.png"
            )
        ):
            formation = (
                FormationEnum.COMBINED_FLEET_4
                if flt.fleets.combined_fleet
                else FormationEnum.LINE_AHEAD
            )

        if self.current_node.name in cfg.config.combat.node_formations:
            Log.log_debug_1("Formation specified in config")
            formation = cfg.config.combat.node_formations[self.current_node.name]
        elif len(self.combat_nodes_run) + 1 in cfg.config.combat.node_formations:
            # formation resolution occurs before the combat_nodes_run list is
            # updated, so account for the 1-offset
            Log.log_debug_1("Formation specified combat # in config")
            formation = cfg.config.combat.node_formations[
                len(self.combat_nodes_run) + 1
            ]
        elif self.current_node.sub_node:
            Log.log_debug_1("Node is sub node")
            formation = (
                FormationEnum.COMBINED_FLEET_1
                if flt.fleets.combined_fleet
                else FormationEnum.LINE_ABREAST
            )
        elif self.current_node.air_node:
            Log.log_debug_1("Node is air node")
            formation = (
                FormationEnum.COMBINED_FLEET_3
                if flt.fleets.combined_fleet
                else FormationEnum.DIAMOND
            )
        elif self.current_node.boss_node:
            Log.log_debug_1("Node is boss node")
            formation = (
                FormationEnum.COMBINED_FLEET_4
                if flt.fleets.combined_fleet
                else FormationEnum.LINE_AHEAD
            )

        Log.log_msg(f"Selecting formation {formation.display_name}.")
        kca_u.kca.click_existing(
            f"formation_{formation.value}", f"fleet|formation_{formation.value}.png"
        )
        kca_u.kca.r["lbas"].hover()
        return formation

    def _handle_boss_screen(self):
        """Boss node: dismiss the boss dialogue if it shows; leave the result
        and the night battle prompt to the code after."""
        screen = self._wait_boss_screen()
        if screen == self.BOSS_SCREEN_PROMPT:
            return
        if screen == self.BOSS_SCREEN_STILL:
            kca_u.kca.sleep(1, 1)  # 1-2 s, like a person reading the dialogue
        if not self._boss_screen_has_prompt():  # never click on a prompt
            Log.log_msg("Dismissing boss dialogue.")
            kca_u.kca.r["center"].click()

    def _boss_screen_has_prompt(self, shot=None):
        shot = shot or self._screen()
        return shot.exists("lower_right_corner", "global|next.png") or shot.exists(
            "kc", "global|combat_nb_fight.png"
        )

    def _wait_boss_screen(self):
        """Poll the boss battle screen until the result (next.png) or the
        night battle prompt shows, or the screen stays still for
        BOSS_SCREEN_STABLE_SECONDS (the boss dialogue waiting for a click).
        After BOSS_SCREEN_TIMEOUT seconds it gives up with a warning and the
        sortie goes on as before.

        Returns:
            BOSS_SCREEN_PROMPT, BOSS_SCREEN_STILL, or None on timeout.
        """
        kca = kca_u.kca
        state = {"last": None, "still_since": None, "screen": None}

        def ready():
            shot = self._screen()  # one capture for both prompts and the still check
            if self._boss_screen_has_prompt(shot):
                state["screen"] = self.BOSS_SCREEN_PROMPT
                return True
            now = time.monotonic()
            snap = shot.gray
            last, state["last"] = state["last"], snap
            if (
                last is not None
                and kca.changed_ratio(last, snap) <= self.BOSS_SCREEN_STABLE_RATIO
            ):
                if state["still_since"] is None:
                    state["still_since"] = now
                if now - state["still_since"] >= self.BOSS_SCREEN_STABLE_SECONDS:
                    state["screen"] = self.BOSS_SCREEN_STILL
                    return True
                return False
            state["still_since"] = None
            return False

        if kca.poll_until(ready, self.BOSS_SCREEN_TIMEOUT):
            return state["screen"]
        Log.log_warn(
            f"Boss node screen not ready after {self.BOSS_SCREEN_TIMEOUT}s; going on."
        )
        return None

    def _resolve_night_battle_prompt(self):
        Log.log_debug_1("Resolve night battle prompt.")
        night_battle = False

        if self.current_node.name in cfg.config.combat.node_night_battles:
            Log.log_debug_1("NB specified in config")
            night_battle = cfg.config.combat.node_night_battles[self.current_node.name]
        elif len(self.combat_nodes_run) in cfg.config.combat.node_night_battles:
            Log.log_debug_1("NB specified combat # in config")
            night_battle = cfg.config.combat.node_night_battles[
                len(self.combat_nodes_run)
            ]
        elif self.current_node.boss_node:
            Log.log_debug_1("Node is boss node")
            night_battle = True

        if night_battle:
            Log.log_msg("Entering night battle.")
            kca_u.kca.click_existing("kc", "global|combat_nb_fight.png", cached=True)
        else:
            Log.log_msg("Declining night battle.")
            kca_u.kca.click_existing("kc", "global|combat_nb_retreat.png", cached=True)
        kca_u.kca.r["lbas"].hover()

        return night_battle

    def _resolve_continue_sortie_prompt(self):
        Log.log_debug_1("Resolve continue sortie prompt.")
        # api.api.update_from_api(self.COMBAT_APIS, process_all=True)
        continue_sortie = True
        retreat_limit = cfg.config.combat.retreat_limit
        if self.current_node.name in cfg.config.combat.push_nodes:
            Log.log_msg(f"{self.current_node} is specified as a push node.")
        else:
            for fleet in flt.fleets.combat_fleets:
                if fleet.weakest_state >= retreat_limit:
                    Log.log_warn(
                        f"Fleet {fleet.fleet_id} has ships with "
                        f"{retreat_limit.display_name} damage or above."
                    )
                    continue_sortie = False
                elif fleet.visual_health["heavy"] > 0:
                    Log.log_warn(
                        f"Fleet {fleet.fleet_id} has a critically damaged ship "
                        "not calculated from the API."
                    )
                    continue_sortie = False
            if self.current_node.name in cfg.config.combat.retreat_points:
                Log.log_debug_1("Retreat specified in config.")
                continue_sortie = False
            if len(self.combat_nodes_run) in cfg.config.combat.retreat_points:
                Log.log_debug_1("Retreat specified combat # in config.")
                continue_sortie = False

        if continue_sortie:
            Log.log_msg("Continuing sortie.")
            kca_u.kca.click_existing("kc", "combat|combat_continue.png", cached=True)
        else:
            Log.log_msg("Retreating from sortie.")
            kca_u.kca.click_existing("kc", "combat|combat_retreat.png", cached=True)
        kca_u.kca.r["lbas"].hover()

        return continue_sortie

    def _resolve_fcf_prompt(self):
        Log.log_debug_1("Resolve FCF prompt.")
        min_combat_nodes_before_fcf = 1  # extrapolate this out to config
        use_fcf = False

        if len(self.combat_nodes_run) < min_combat_nodes_before_fcf:
            return False

        heavy_damage_counter = 0
        damaged_ship = None
        damaged_ship_idx = None
        escort_ship = None
        escort_ship_idx = None

        for ship_idx, ship in enumerate(flt.fleets.combat_ships):
            if ship_idx == len(flt.fleets.combat_fleets[0].ships):
                # do not count the damage stage of the escort fleet flagship
                # as it is un-sinkable and un-retreatable
                pass
            if ship.damage is DamageStateEnum.HEAVY:
                Log.log_debug_1(f"{ship.name} is heavily damaged.")
                heavy_damage_counter += 1
                damaged_ship = ship
                damaged_ship_idx = ship_idx

        if heavy_damage_counter == 1:
            last_combat_fleet_ships = flt.fleets.combat_fleets[-1].ships
            for ship_idx, ship in enumerate(last_combat_fleet_ships):
                if (
                    ship.ship_type is ShipTypeEnum.DD
                    and ship.damage <= DamageStateEnum.SCRATCH
                ):
                    Log.log_debug_1(f"Found {ship.name} as escort ship.")
                    escort_ship = ship
                    escort_ship_idx = ship_idx
                    break
            if not escort_ship or not escort_ship_idx:
                raise ValueError("Valid FCF retreat escort ship not found.")

            Log.log_msg(
                f"Retreating {damaged_ship.name} with {escort_ship.name} using FCF."
            )
            kca_u.kca.click_existing(
                "lower", "combat|fcf_retreat_ship.png", cached=True
            )

            flt.fleets.combat_ships[damaged_ship_idx].hp = -1
            last_combat_fleet_ships[escort_ship_idx].hp = -1
            sts.stats.combat.fcfs_done += 1
            use_fcf = True
        else:
            Log.log_msg("Not retreating ships using FCF.")
            kca_u.kca.click_existing(
                "lower", "combat|fcf_continue_fleet.png", cached=True
            )
        kca_u.kca.r["lbas"].hover()

        return use_fcf

    def predict_battle(self, data):
        Log.log_debug_1("Predicting battle from data.")
        if "api_flavor_info" in data:
            Log.log_debug_1("Boss node detected via API.")
            self.boss_api = True
            # if 'api_midnight_flag' in data:
            #     print(f"nightbattle: {data['api_midnight_flag']}")

        new_hps = (
            list(data["api_f_nowhps"] + data["api_f_nowhps_combined"])
            if flt.fleets.combined_fleet
            else list(data["api_f_nowhps"])
        )
        new_hps = self._calculate_hps(new_hps, data)
        Log.log_debug_1(f"Calculated HPs: {new_hps}")
        fleet_1_size = len(flt.fleets.combat_fleets[0].ships)
        flt.fleets.combat_fleets[0].update_ship_hps(new_hps[0:fleet_1_size])
        Log.log_msg(flt.fleets.combat_fleets[0])
        if flt.fleets.combined_fleet:
            flt.fleets.combat_fleets[1].update_ship_hps(new_hps[fleet_1_size:])
            Log.log_msg(flt.fleets.combat_fleets[1])

    def process_battle_result(self, data):
        Log.log_debug_1("Processing battle results.")
        if "api_first_clear" in data:
            cleared = data["api_first_clear"] == 1
            if cleared:
                Log.log_debug_1("Map has been cleared.")
                self.map_cleared = True
        if "api_get_ship" in data:
            dropped_ship_id = data["api_get_ship"]["api_ship_id"]
            # Add temp empty local static data ship to ship pool,
            # data will be updated when back to port
            ship = shp.ships.create_ship(
                static_data=shp.ships.get_ship_static_data(None, api_id=dropped_ship_id)
            )
            self.rescued_ships.append(ship)
            Log.log_success(f"Rescued {ship.name} (#{ship.sortno}).")
            sts.stats.combat.ships_rescued += 1

        if "api_win_rank" in data:
            self.last_battle[self.RANKENUM] = SortieRankEnum[data["api_win_rank"]]
            self._update_last_node()
            Log.log_msg(
                f"Battle rank in node {self.current_node}: {self.last_battle[self.RANKENUM].in_str}"
            )

    def _update_last_node(self):
        self.last_battle[self.MAP_NODE] = self.current_node
        Log.log_debug_1(f"Last node updated to {self.current_node}")

    def _calculate_hps(self, new_hps, data):
        for phase in self.API_COMBAT_PHASES_TYPE1:
            if phase in data and data[phase] is not None:
                new_hps = self._calculate_hps_from_type1(new_hps, data[phase])
        for phase in self.API_COMBAT_PHASES_TYPE2:
            if phase in data and data[phase] is not None:
                new_hps = self._calculate_hps_from_type2(new_hps, data[phase])
        for phase in self.API_COMBAT_PHASES_TYPE3:
            if phase in data and data[phase]["api_stage3"] is not None:
                new_hps = self._calculate_hps_from_type3(new_hps, data[phase])
        return new_hps

    def _calculate_hps_from_type1(self, hps, api_data):
        hps = list(hps)
        e_actions = api_data["api_at_eflag"]
        dmgs = api_data["api_damage"]
        targets = api_data["api_df_list"]
        for idx, e_action in enumerate(e_actions):
            if e_action == 0:
                continue
            for t_idx, target in enumerate(targets[idx]):
                hps[target] -= dmgs[idx][t_idx]
        return hps

    def _calculate_hps_from_type2(self, hps, api_data):
        hps = list(hps)
        dmgs = api_data["api_fdam"]
        return list(map(sub, hps, dmgs))

    def _calculate_hps_from_type3(self, hps, api_data):
        hps = list(hps)
        dmgs = (
            list(
                api_data["api_stage3"]["api_fdam"]
                + api_data["api_stage3_combined"]["api_fdam"]
            )
            if flt.fleets.combined_fleet
            else list(api_data["api_stage3"]["api_fdam"])
        )
        return list(map(sub, hps, dmgs))

    def goto_next_node(self, edge):
        next_node = self._get_next_node_from_edge(edge)
        Log.log_msg(f"Going to Node {next_node}")
        self.current_node = next_node
        self.nodes_run.append(next_node)

    def _get_next_node_from_edge(self, edge):
        return self.map_data.edges[edge][1]

    def duplicate_front_to_back_sortie_queue(self):
        if self.sortie_queue:
            self.sortie_queue.append(self.sortie_queue[0])
            Log.log_debug_1(
                f"Duplicated front to back in sortie queue: {self.sortie_queue}"
            )

    def insert_sortie_queue(self, sortie_map: MapEnum, allow_duplicate=False):
        """
        method for other modules to push a sortie_map to the start of sortie_queue in combat module
        Args:
            sortie_map (str): A sortie_map, ex: "1-1"
            allow_duplicate (bool): when false, will prioritize the existing map in the queue than inserting a duplicate to the front, when true, will insert a duplicate to the front even if the same map already exists in the queue
        """
        if not allow_duplicate and sortie_map in self.sortie_queue:
            Log.log_debug_1(
                f"Sortie map {sortie_map.value} already in queue, not inserting duplicate."
            )
            # put the existing map to the front
            self.sortie_queue.remove(sortie_map)
        self.sortie_queue.insert(0, sortie_map)
        Log.log_debug_1(
            f"Inserted {sortie_map.value} to sortie queue {self.sortie_queue}"
        )

    def set_sortie_queue(self, sortie_queue=[]):
        """
        method for other modules to set the sortie_queue in combat module
        Args:
            sortie_queue (str list): A list of sortie_map, ex: ["1-1", "2-3"]
        """
        self.sortie_queue = sortie_queue.copy()
        Log.log_debug_1(f"Set sortie queue {self.sortie_queue}")

    def get_sortie_queue(self) -> list[MapEnum]:
        """
        method for other modules to read the sortie_queue in combat module
        """
        return self.sortie_queue

    def pop_sortie_queue(self):
        """
        method to pop the head of sortie_queue
        """
        if len(self.sortie_queue) > 0:
            self.sortie_queue.pop(0)
            Log.log_debug_1(f"Sortie queue updated:{self.sortie_queue}")
        else:
            Log.log_error(f"Cannot pop an empty sortie queue.")

        return self.sortie_queue

    def gimmick_init(self):
        """
        method to initialize the gimmick system
        """
        self.gimmick_list_init()
        self.gimmick_reset()

    def gimmick_list_init(self):
        """
        method to initialize the gimmick list
        """
        try:
            data = JsonData.load_json(GIMMICK)
        except FileNotFoundError:
            data = JsonData.load_json(GIMMICK_TEMPLATE)
        self.gimmick_list = data

    def gimmick_reset(self):
        """
        method to reset the gimmick list each month
        """

        template = JsonData.load_json(GIMMICK_TEMPLATE)

        for map in self.gimmick_list:
            if not KCTime.is_same_month(
                self.gimmick_list[map][self.GIMMICK_TIMESTAMP], time.time()
            ):
                self.gimmick_list[map][self.GIMMICK_CLEAR_REMAINING] = template[map][
                    self.GIMMICK_CLEAR_REMAINING
                ]
                self.gimmick_list[map][self.GIMMICK_TIMESTAMP] = time.time()
                Log.log_success(f"Gimmick reset for {map}.")

    def check_gimmick(self, map_enum: MapEnum):
        """
        method to check what gimmick available for the current sortie map
        return None if no gimmick is available

        input:
            map_enum (MapEnum): The current sortie map
        """

        self.gimmick_attampt = None
        map = map_enum.without_quest_and_node_enum

        for gimmick_map_str in self.gimmick_list:
            gimmick_map_enum = MapEnum(gimmick_map_str).without_quest_and_node_enum
            if gimmick_map_enum == map:
                if (
                    self.sortie_map_stage
                    >= self.gimmick_list[gimmick_map_str][
                        self.GIMMICK_MAP_STAGE_REQUIRE
                    ]
                ):
                    if (
                        self.gimmick_list[gimmick_map_str][self.GIMMICK_CLEAR_REMAINING]
                        > 0
                    ):
                        self.gimmick_attampt = MapEnum(gimmick_map_str)
                        Log.log_msg(f"Attempt for {self.gimmick_attampt} gimmick.")
                        return MapEnum(gimmick_map_str)
                    else:
                        Log.log_success(
                            f"Gimmick already solved for map {map_enum.value}."
                        )
                        return None
                else:
                    Log.log_warn(f"Gimmick for map {map_enum.value} not available yet.")
                    return None

        Log.log_error(f"No gimmick for map {map_enum.value}.")
        return None

    def gimmick_judge(self, node_type: int):

        if self.gimmick_attampt == None:
            return

        current_map = self.map_data.enum

        # check if current map has gimmick
        if (
            current_map.without_quest_and_node_enum
            == self.gimmick_attampt.without_quest_and_node_enum
        ):
            if (
                node_type == self.NODE_TYPE_COMBAT
                or node_type == self.NODE_TYPE_COMBAT_FINISH
            ):
                if self.last_battle[self.MAP_NODE].name == self.gimmick_attampt.variant:
                    Log.log_msg(f"Battled in gimmick node {self.gimmick_attampt}")

                    if self.last_battle[self.RANKENUM].is_at_least(
                        SortieRankEnum[
                            self.gimmick_list[self.gimmick_attampt.display_name][
                                self.GIMMICK_MIN_RANK
                            ]
                        ]
                    ):
                        Log.log_success(f"Gimmick solved for map {current_map.value}.")
                        self.gimmick_list[self.gimmick_attampt.display_name][
                            self.GIMMICK_CLEAR_REMAINING
                        ] -= 1
                        JsonData.dump_json(self.gimmick_list, GIMMICK)

            elif node_type == self.NODE_TYPE_END:
                if self.current_node.name == self.gimmick_attampt.variant:
                    Log.log_msg(f"Reached gimmick node {self.gimmick_attampt}")
                    self.gimmick_list[self.gimmick_attampt.display_name][
                        self.GIMMICK_CLEAR_REMAINING
                    ] -= 1
                    JsonData.dump_json(self.gimmick_list, GIMMICK)

    def gimmick_startup_judge(self, file_name):

        for display_name in self.gimmick_list:
            Log.log_debug_1(
                f"Checking gimmick for map {display_name}, checking file {self.gimmick_list[display_name][self.GIMMICK_NODE_JSON]}, filename is {file_name}"
            )

            if (
                self.gimmick_list[display_name][self.GIMMICK_NODE_JSON] == file_name
                and self.gimmick_list[display_name][self.GIMMICK_CLEAR_REMAINING] > 0
            ):
                self.gimmick_list[display_name][self.GIMMICK_CLEAR_REMAINING] = 0
                JsonData.dump_json(self.gimmick_list, GIMMICK)

                Log.log_success(f"Gimmick solved for map {display_name} detected.")


combat = CombatCore()
