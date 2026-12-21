from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ships.ship import Ship

from ships.equipment import Equipment
from util.json_data import JsonData
from util.logger import Log
from kca_enums.ship_class import ShipClassEnum
from kca_enums.ship_types import ShipTypeEnum
from constants import FLEET_ID_ICON

import nav.nav as nav
import util.kca as kca_u


class EquipmentCore(object):
    FREE = "free"
    ID = "id"

    # Filter menu of the equipment list (改装 > slot), ported from the game
    # client (main.js 6.3.6.0: SlotConst.FILTERING_CATEGORIES /
    # FILTERING_DETAIL_CATEGORIES, SlotMst.equipTypeSp / equipTypeForFilter,
    # SlotUtil.excludeEquipList, TaskChoiceSlotItem._getSource).
    FILTER_ALL_EQUIPPABLE = 0
    FILTER_ALL = 16  # [全装備]: every unequipped item, unequippable ones too
    # filter key -> "filter types" it lists; clicking a category icon picks
    # the whole category (all of its detail entries)
    FILTER_CATEGORY_TYPES = {
        1: (6, 56, 82),
        2: (7, 57, 83, 8, 58, 84),
        3: (10, 85, 9, 94, 11, 25, 26, 45, 59),
        4: (1, 2, 3, 38),
        5: (19, 18, 20, 33),
        6: (4, 95, 81, 21, 36),
        7: (5, 22, 32),
        8: (14, 40, 15),
        9: (12, 13, 93, 51),
        10: (24, 46, 30, 50, 52),
        11: (43, 23, 39, 35, 44),
        12: (47, 91, 48, 49, 53, 41),
        13: (17, 16, 27, 28),
        14: (29, 42, 37, 54, 31, 34),
    }
    # the land-based plane category also lists planes the ship cannot equip
    FILTER_UNPREDICTABLE_CATEGORIES = {12}
    # ships (master id) with per-slot type rules (SlotUtil.excludeEquipList)
    FILTER_SLOT_RULE_SHIPS = {
        553, 554, 622, 623, 624, 662, 663, 668, 743, 744, 745, 748, 749,
        961, 963, 968, 978, 1035, 1071,
    }
    # equipment (model id) the game sorts under another type (equipTypeSp)
    EQUIP_TYPE_SP_BY_MODEL = {
        128: 38, 281: 38, 465: 38, 142: 93, 460: 93, 151: 94, 561: 91,
    }

    equipment_pool: dict[str, list[Equipment]] = {}
    reinforce_general_category = {}
    reinforce_special = {}
    ship_type_static = []
    equipment_special = []

    current_ship_list_page = 1
    current_fleet = 1

    max_equipment_count = 0

    is_custom_fleet_equipment_loaded = False

    EQUIPMENT_NAME_KEY = "api_name"

    SLOT_EX_NOT_AVAILABLE = 0

    def __init__(self):
        self.equipment_pool[self.FREE] = []
        self.equipment_pool[self.ID] = []
        self.free_equipment_initialized = False

        try:
            self.reinforce_general_category = JsonData.load_json(
                "data|temp|reinforce_general_category.json"
            )
            self.reinforce_special = JsonData.load_json(
                "data|temp|reinforce_special.json"
            )
        except FileNotFoundError as e:
            Log.log_error(
                "Reinforce equipment data not found, please start kcauto from splash screen"
            )
            Log.log_error(e)

        try:
            self.update_ship_type_static(JsonData.load_json("data|temp|ship_type.json"))
        except FileNotFoundError as e:
            Log.log_error(
                "Ship type data not found, please start kcauto from splash screen"
            )
            Log.log_error(e)

        try:
            self.update_equipment_special(
                JsonData.load_json("data|temp|equipment_ship_special.json")
            )
        except FileNotFoundError as e:
            Log.log_error(
                "Equipment ship special data not found, please start kcauto from splash screen"
            )
            Log.log_error(e)

        try:
            self.update_equipment_pool(
                JsonData.load_json("data|temp|equipment_list.json")
            )
        except FileNotFoundError as e:
            Log.log_error(
                "Equipment data not found, please start kcauto from splash screen"
            )
            Log.log_error(e)

    def update_ship_type_static(self, ship_type_data):
        # Ship type IDs start at 1, so keep index 0 as a placeholder.
        self.ship_type_static = ["dummy", *ship_type_data]

    def update_equipment_special(self, equipment_special_data):
        self.equipment_special = equipment_special_data

    def update_equipment_pool(self, equipment_data):
        self.equipment_pool[self.ID] = []
        for raw_equipment in equipment_data:
            self.equipment_pool[self.ID].append(
                Equipment(
                    model_id=raw_equipment["api_slotitem_id"],
                    production_id=raw_equipment["api_id"],
                    stars=raw_equipment["api_level"],
                    lock=raw_equipment["api_locked"],
                    ace=raw_equipment.get("api_alv", 0),
                )
            )
        self.equipment_pool[self.ID].append(Equipment())

    def add_equipment_to_pool(self, equipment):
        self.equipment_pool[self.ID].append(equipment)

    def goto(self):
        nav.navigate.to("equipment")
        self.current_ship_list_page = 1
        self.current_fleet = 1

    def goto_fleet(self, fleet_id):
        """method to navigate to the fleet in equipment page, page 'other' as treated as fleet 999

        Args:
            fleet_id (_type_): _description_
        """

        kca_u.kca.wait("left", f"nav|side_menu_equipment_active.png")
        while True:
            kca_u.kca.click_existing("upper_left", f"fleet|fleet_{fleet_id}.png")
            if kca_u.kca.exists(
                "upper_left",
                f"fleet|fleet_{fleet_id}_active.png",
                similarity=FLEET_ID_ICON,
            ):
                break
            kca_u.kca.sleep(1)

        if fleet_id != self.current_fleet:
            self.current_ship_list_page = 1
            self.current_fleet = fleet_id

        return

    def get_reinforce_equipment_list(self, ship: Ship):
        return [
            equipment
            for equipment in self.equipment_pool[self.FREE]
            if self.is_reinforcement_equipment_available(ship, equipment)
        ]

    def is_reinforcement_equipment_available(
        self, ship: Ship, equipment: Equipment
    ) -> bool:
        """Return whether a physical equipment can be used in ship's slot_ex."""

        if not self.is_available_equipments(ship, [equipment]):
            return False

        return self._is_special_reinforce_equipment(ship, equipment)

    def _is_special_reinforce_equipment(self, ship: Ship, equipment: Equipment):
        """method to check if the equipment is a special reinforce equipment for the ship,
            !!DOES NOT CHECK IF THE EQUIPMENT IS AVAILABLE FOR THE SHIP!!
            ONLY PUT AVAILABLE EQUIPMENT IN THIS FUNCTION
        Args:
            ship (Ship): the ship to check
            equipment (Equipment): the equipment to check
        Returns:
            bool: True if the equipment is a special reinforce equipment for the ship, False otherwise
        """

        equipment_str_id = str(equipment.model_id)

        if equipment_str_id in self.reinforce_special:
            if (
                (
                    self.reinforce_special[equipment_str_id].get("api_ship_ids", None)
                    != None
                    and str(ship.api_id)
                    in self.reinforce_special[equipment_str_id]["api_ship_ids"]
                )
                or (
                    self.reinforce_special[equipment_str_id].get("api_ctypes", None)
                    != None
                    and str(ship.ship_class.id)
                    in self.reinforce_special[equipment_str_id]["api_ctypes"]
                )
                or (
                    self.reinforce_special[equipment_str_id].get("api_stypes", None)
                    != None
                    and (
                        str(ship.ship_type.id)
                        in self.reinforce_special[equipment_str_id]["api_stypes"]
                        or str(ShipTypeEnum.WILDCARD.id)
                        in self.reinforce_special[equipment_str_id]["api_stypes"]
                    )
                )
            ):
                if (
                    self.reinforce_special[equipment_str_id]["api_req_level"]
                    > equipment.stars
                ):
                    return False
                else:
                    return True

        if equipment.category in self.reinforce_general_category:
            return True

        return False

    def get_equipment_by_production_id(
        self, equipment_pool: list[Equipment], production_id
    ) -> Equipment:
        """
        method to get the equipment by its production id

        Args:
            equipment_pool (list of equipment obj): the equipment pool to search in
            production_id (int): the equipment production id
        """
        for equipment in equipment_pool:
            if equipment.production_id == production_id:
                return equipment

        for equipment in self.equipment_pool[self.ID]:
            if equipment.production_id == production_id:
                Log.log_warn(
                    f"Cannot find {equipment.name} in specified equipment pool, maybe it is in use"
                )
                return None

        return Equipment(Equipment.UNKNOWN_EQUIPMENT, production_id=production_id)

    def is_available_equipments(self, ship: Ship, equipments: list[Equipment]):
        """method to check if the equipment is available for the ship
        Args:
            ship (Ship): the ship to check
            equipments (List[Equipment]): the equipments to check
        """

        local_equipments = equipments.copy()

        CATEGORY_NOT_AVAILABLE = 0
        ALL_IS_AVAILABLE = None
        target_ship_id = str(ship.api_id)

        # If this ship has a special available equipment category
        if target_ship_id in self.equipment_special:
            for i in range(len(local_equipments) - 1, 0 - 1, -1):
                equipment = local_equipments[i]
                available_equipments_in_category = self.equipment_special[
                    target_ship_id
                ]["api_equip_type"].get(str(equipment.category), CATEGORY_NOT_AVAILABLE)
                if available_equipments_in_category != CATEGORY_NOT_AVAILABLE:
                    if (
                        available_equipments_in_category == ALL_IS_AVAILABLE
                        or equipment.model_id in available_equipments_in_category
                    ):
                        continue

                local_equipments.pop(i)
        else:
            for i in range(len(local_equipments) - 1, 0 - 1, -1):
                equipment = local_equipments[i]
                if (
                    self.ship_type_static[ship.ship_type.id]["api_equip_type"].get(
                        str(equipment.category), 0
                    )
                    == 1
                ):
                    continue
                else:
                    local_equipments.pop(i)

        return local_equipments

    def get_ship_available_equipment_list(self, ship: Ship):
        """helper method to get the list of equipment available for the ship
        Args:
            ship (Ship): the ship to check
        Returns:
            list: a list of equipment available for the ship
        """

        return self.is_available_equipments(ship, self.equipment_pool[self.FREE])

    @staticmethod
    def _api_type(equipment: Equipment):
        static_data = Equipment.equipment_static_data or {}
        api_type = static_data.get(equipment.model_id, {}).get("api_type")
        if not api_type or len(api_type) < 4:
            return None
        return api_type

    def equip_type_sp(self, equipment: Equipment):
        """Type the game sorts the equipment list by, or None if unknown."""
        api_type = self._api_type(equipment)
        if api_type is None:
            return None
        return self.EQUIP_TYPE_SP_BY_MODEL.get(equipment.model_id, api_type[2])

    def equip_type_for_filter(self, equipment: Equipment):
        """Type the game's list filter matches on, or None if unknown."""
        api_type = self._api_type(equipment)
        if api_type is None:
            return None
        equip_type, icon_type = api_type[2], api_type[3]
        if equip_type in (1, 2, 3, 4) and icon_type == 16:
            return 81  # high-angle gun
        if equip_type in (6, 56) and icon_type == 45:
            return 82  # night fighter
        if equip_type in (7, 57) and icon_type == 58:
            return 83  # night dive bomber
        if equip_type in (8, 58) and icon_type == 46:
            return 84  # night torpedo bomber
        if equip_type == 10 and icon_type == 50:
            return 85  # night recon seaplane
        return self.equip_type_sp(equipment)

    def filter_category(self, equipment: Equipment):
        """Filter key (1-14) of the menu category listing equipment, or None."""
        filter_type = self.equip_type_for_filter(equipment)
        for category, types in self.FILTER_CATEGORY_TYPES.items():
            if filter_type in types:
                return category
        return None

    def get_filtered_equipment_list(self, ship: Ship, equipment: Equipment):
        """List the equipment screen shows for a normal slot of ship once the
        filter category of equipment is picked, in the game's order.

        Returns:
            tuple[int, list[Equipment]] | None: (filter key, list), or None
                when the list cannot be predicted and [全装備] should be used.
        """
        category = self.filter_category(equipment)
        if category is None or category in self.FILTER_UNPREDICTABLE_CATEGORIES:
            return None
        if ship.api_id in self.FILTER_SLOT_RULE_SHIPS:
            return None

        types = self.FILTER_CATEGORY_TYPES[category]
        listed = [
            item
            for item in self.is_available_equipments(
                ship, self.equipment_pool[self.FREE]
            )
            if self.equip_type_for_filter(item) in types
        ]
        if any(self.equip_type_sp(item) is None for item in listed):
            return None
        listed.sort(
            key=lambda item: (
                self.equip_type_sp(item),
                item.model_id,
                item.production_id,
            )
        )
        return category, listed

    def is_equipment_pool_full(self):
        """method to check if the equipment pool is full,
        due to current equipment count api limitation, this could be inaccurate
        Returns:
            bool: True if the equipment pool is full, False otherwise
        """

        if len(self.equipment_pool[self.ID]) >= self.max_equipment_count:
            return True
        else:
            return False


equipment = EquipmentCore()
