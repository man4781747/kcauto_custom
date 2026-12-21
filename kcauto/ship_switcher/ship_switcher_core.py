"""Driver of the fleet composition screen: mechanism only, no policy.

It knows how to put a ship in a slot, remove a ship, and pick a row of the ship / equipment lists.
*What* the fleet should look like is decided by fleet_switcher (presets, ship rotation); this module
reads no config, no rules, and does nothing after the clicks (the caller refreshes the home screen etc.).
Working out which clicks are needed to reach a target fleet is fleet_switcher's job.
"""

from util.pyvisauto import Region, FindFailed

import fleet.fleet_core as flt

import nav.nav as nav
import ships.equipment_core as equ
import ships.ships_core as shp
from ships.ship import Ship
import util.kca as kca_u
from constants import EXACT, NEAR_EXACT
from util.logger import Log


class ShipSwitcherCore(object):
    current_page = 1

    SHIP_MODE = 1
    EQUIPMENT_MODE = 2
    EQUIPMENT_SHIP_MODE = 3
    REINFORCEMENT_MODE = 4

    def __init__(self):
        Log.log_debug_1("Initializing Ship Switcher core.")

    def goto(self):
        nav.navigate.to("fleetcomp")
        self.reset_page()

    def reset_page(self):
        """Forget the list page: call it whenever a list is (re)opened from its first page."""
        self.current_page = 1

    def switch_slot(self, slot, ship: Ship):
        """
        method to switch a slot to a specified ship
        Args:
            slot (int): slot number to switch, from 1 to 6, 7 for flagship reinforcement slot
            ship (Ship): ship to switch in, if None, will remove the ship in this slot
        """
        if ship is not None and ship.api_id == 0:
            Log.log_warn("No ship specified to switch in.")
            return False

        if not self._select_switch_button(slot):
            return False

        if ship is None:
            self._select_remove_button()
        else:
            ship_idx = self._get_ship_list_index(ship)
            self._reset_shiplist()
            self.select_replacement_row(ship_idx, ship)
            if not self._switch_ship():
                return False
        return True

    # ───────────── GUI operations (unchanged) ─────────────
    def _get_ship_list_index(self, ship: Ship):
        ship_list = self._local_ships_sorted_by_levels

        for i in range(len(ship_list)):
            if ship_list[i].production_id == ship.production_id:
                return i

        raise ValueError("Can not find the specified ship")

    def _select_switch_button(self, slot_id):

        Log.log_debug_1(f"Selecting switch button for slot {slot_id}.")

        kca = kca_u.kca
        button = "shipswitcher|shiplist_button.png"

        if slot_id == 7:
            # the next arrow scrolls the slots so slot 7 sits where slot 5 was
            panel = Region(550, 295, 513 + 125, 2 * 168 + 55)
            before = kca.snapshot(panel)
            kca.click(Region(668, 650, 32, 32))
            if not kca.wait_region_change(panel, before, timeout=5, raise_on_fail=False):
                Log.log_warn("Slot panel did not scroll to the reinforcement slot.")
            slot_id = 5
        else:
            # The flagship slot always has a change button: once it shows,
            # the fleet panel is drawn and an absent button means there is
            # really none for slot_id.
            kca.poll_until(
                lambda: kca.exists(self._slot_button_region(1), button), 5
            )

        slot_button_region = self._slot_button_region(slot_id)
        try:
            match = kca.find(slot_button_region, button)
        except FindFailed:
            return False

        # the list slides in over the button
        kca.click_and_wait(match, vanish=(slot_button_region, button), timeout=10)
        kca.r["top"].hover()

        return True

    @staticmethod
    def _slot_button_region(slot_id):
        zero_idx = slot_id - 1
        return Region(
            550 + ((zero_idx % 2) * 513),
            295 + ((zero_idx // 2) * 168),
            125,
            55,
        )

    def _select_remove_button(self):
        slot_button_region = Region(1100, 650, 100, 50)
        kca_u.kca.click_existing(
            slot_button_region, "shipswitcher|shiplist_shipremove_button.png"
        )
        kca_u.kca.wait_vanish(
            slot_button_region, "shipswitcher|shiplist_shipremove_button.png"
        )
        kca_u.kca.r["top"].hover()

    SHIPLIST_SORTS = ("level", "class", "new")

    def _current_shiplist_sort(self):
        """Sort shown by the ship list ('level', 'class', 'new'), or None."""
        for i, name in enumerate(self.SHIPLIST_SORTS):
            if kca_u.kca.exists(
                "upper_right", f"shipswitcher|shiplist_sort_{name}.png", cached=i > 0
            ):
                return name
        return None

    def _reset_shiplist(self):
        """Show all ships sorted by level; waits for the list to open first."""
        kca = kca_u.kca
        tab_all = "shipswitcher|shiplist_quick_tab_all.png"
        tab_none = "shipswitcher|shiplist_quick_tab_none.png"
        kca.wait_any([("upper_right", tab_all), ("upper_right", tab_none)], timeout=10)

        if not kca.exists("upper_right", tab_all, EXACT):
            try:
                match = kca.find("upper_right", tab_none, NEAR_EXACT, cached=True)
                if not kca.click_and_wait(
                    match,
                    expect=lambda: kca.exists("upper_right", tab_all, EXACT),
                    timeout=3,
                    raise_on_fail=False,
                ):
                    Log.log_warn("Ship list 'all' tab did not light up.")
            except FindFailed:
                pass

        # The arrow steps through the sorts one per click; wait for each
        # step to show before clicking again so it cannot overshoot.
        for _ in range(len(self.SHIPLIST_SORTS) + 1):
            current = self._current_shiplist_sort()
            if current == "level":
                return
            kca.click_existing(
                "upper_right", "shipswitcher|shiplist_sort_arrow.png", cached=True
            )
            kca.poll_until(lambda: self._current_shiplist_sort() != current, 2)
        raise FindFailed("Ship list did not switch to level sort.")

    def select_replacement_row(self, row_idx, ship: Ship = None, mode=SHIP_MODE):
        target_page = (row_idx // 10) + 1

        if mode == self.SHIP_MODE:
            if ship == None:
                Log.log_msg(
                    f"Selecting {row_idx}"
                    f"(From pg{self.current_page} to pg{target_page})."
                )
            else:
                Log.log_msg(
                    f"Selecting lvl{ship.level} {ship.name} "
                    f"(pg{target_page}#{row_idx})."
                )

            tot_pages = (shp.ships.ship_count - 1) // 10 + 1
            offset_mode = nav.navigate_list.OP_MODE_SHIPCOMP

            row_region = Region(590, 225 + (row_idx % 10 * 43), 435, 34)

        elif mode == self.EQUIPMENT_MODE:
            Log.log_debug_1(
                f"Selecting {row_idx}(From pg{self.current_page} to pg{target_page})."
            )

            tot_pages = (
                len(equ.equipment.equipment_pool[equ.equipment.FREE]) - 1
            ) // 10 + 1
            offset_mode = nav.navigate_list.OP_MODE_EQUIPMENT

            row_region = Region(590, 195 + 5 + (row_idx % 10 * 45), 435, 34)

        elif mode == self.REINFORCEMENT_MODE:
            self.current_page = 1
            Log.log_debug_1(
                f"Selecting {row_idx}(From pg{self.current_page} to pg{target_page})."
            )
            if ship == None:
                Log.log_error("Ship must be specified for reinforcement mode.")
            tot_pages = (
                len(equ.equipment.get_reinforce_equipment_list(ship)) - 1
            ) // 10 + 1
            Log.log_debug_1(f"Total pages for reinforcement equipment: {tot_pages}")

            offset_mode = nav.navigate_list.OP_MODE_EQUIPMENT

            row_region = Region(590, 195 + 5 + (row_idx % 10 * 45), 435, 34)
        elif mode == self.EQUIPMENT_SHIP_MODE:
            self.current_page = equ.equipment.current_ship_list_page
            equ.equipment.current_ship_list_page = target_page
            Log.log_msg(
                f"Selecting lvl{ship.level} {ship.name}"
                f"(From pg{self.current_page} to pg{target_page}#{row_idx})."
            )

            tot_pages = (len(flt.fleets.ships_not_in_fleets) - 1) // 10 + 1

            offset_mode = nav.navigate_list.OP_MODE_EQUIPMENT_SHIP

            row_region = Region(187, 201 + (row_idx % 10 * 45), 260, 37)

        if mode != self.SHIP_MODE:
            # SHIP_MODE callers waited for the list in _reset_shiplist
            kca_u.kca.sleep(0.5)

        nav.navigate_list.to_page(
            tot_pages, self.current_page, target_page, offset_mode
        )
        self.current_page = target_page

        kca_u.kca.click(row_region)
        kca_u.kca.r["top"].hover()

        if mode == self.SHIP_MODE:
            kca_u.kca.wait("lower_right", "shipswitcher|shiplist_shipmenu.png")
        elif mode == self.EQUIPMENT_MODE:
            kca_u.kca.wait("lower_right", "shipswitcher|shiplist_shipswitch_button.png")
        elif mode == self.REINFORCEMENT_MODE:
            kca_u.kca.wait("lower_right", "shipswitcher|shiplist_shipswitch_button.png")

    def _switch_ship(self):
        kca = kca_u.kca
        unable = "shipswitcher|shiplist_shipswitch_button_unable.png"
        switch = "shipswitcher|shiplist_shipswitch_button.png"

        found = kca.wait_any(
            [("lower_right", unable), ("lower_right", switch)],
            timeout=5,
            similarity=NEAR_EXACT,
            raise_on_fail=False,
        )
        if found is None:
            Log.log_warn("Switch button not found after retries.")
            return False
        if found == 0:
            Log.log_warn("Could not switch to selected ship.")
            return False

        match = kca.find("lower_right", switch, NEAR_EXACT, cached=True)
        # not repeated: a second click would land on the fleet screen
        kca.click_and_wait(
            match, expect=("right", "shipswitcher|shiplist_button.png"),
            timeout=30, retries=0,
        )
        kca.r["top"].hover()
        return True

    @property
    def _local_ships_sorted_by_levels(self) -> list[Ship]:

        temp_list = sorted(
            shp.ships.ship_pool.values(),
            key=lambda item: (item.sort_id, item.production_id),
        )
        temp_list = sorted(temp_list, key=lambda s: s.level, reverse=True)

        return temp_list

    @property
    def _local_ships_sorted_by_class(self) -> list[Ship]:
        return sorted(
            [shp.ships.ship_pool[s] for s in shp.ships.ship_pool],
            key=lambda ship: (ship.sort_id, ship.production_id),
        )


ship_switcher = ShipSwitcherCore()
