"""
Pick the ships of an expedition fleet so that the expedition ends in great success.

Only the normal kind of expedition is handled here: every ship has to be sparkled
(morale 50 or more), and the rate grows with the number of ships. Drum and flagship
level expeditions follow other rules and are left to the caller (``gs_type``).

Rate of a normal expedition, as poi-plugin-ezexped computes it:
    all ships sparkled: (15 * ship count + 20) / 0.99 %, capped at 100
    any ship not sparkled: 0 %
so 6 sparkled ships give 100 %, 5 give about 96 % and 4 about 81 %.

The functions here do not touch the game: they only read Ship-like objects
(ship_type, morale, level, fuel_max, ammo_max, production_id, api_id), so they can
be checked without a running client.
"""

from kca_enums.ship_types import ShipTypeEnum

SPARKLE_MORALE = 50
MAX_FLEET_SIZE = 6

GS_TYPE_NORMAL = "normal"
GS_TYPE_DRUM = "drum"
GS_TYPE_FLAGSHIP = "flagship"

# Expedition api ids of the other kinds of great success, from poi-plugin-ezexped.
DRUM_GS_EXPEDITIONS = {21, 24, 37, 38, 40, 44, 142}
FLAGSHIP_GS_EXPEDITIONS = {
    101, 102, 103, 104, 105,
    112, 113, 114, 115,
    41, 43, 45, 46, 32,
    131, 132, 133, 141,
}  # fmt: skip


def gs_type(expedition_id: int) -> str:
    if expedition_id in DRUM_GS_EXPEDITIONS:
        return GS_TYPE_DRUM
    if expedition_id in FLAGSHIP_GS_EXPEDITIONS:
        return GS_TYPE_FLAGSHIP
    return GS_TYPE_NORMAL


def is_sparkled(ship) -> bool:
    return ship.morale is not None and ship.morale >= SPARKLE_MORALE


def normal_gs_rate(ships) -> float:
    """Great success rate (%) of a normal expedition for this fleet."""
    if len(ships) == 0 or not all(is_sparkled(ship) for ship in ships):
        return 0.0
    return min(100.0, (len(ships) * 15 + 20) / 0.99)


def parse_composition(composition: str) -> list:
    """Parse "1CL,2DD,1NA" into [CL, DD, DD, None]: a ship type per slot, None for any type."""
    slots = []
    for part in composition.split(","):
        part = part.strip()
        if not part:
            continue
        count = int(part[0])
        ship_type = ShipTypeEnum[part[1:]]
        slots.extend([None if ship_type == ShipTypeEnum.NA else ship_type] * count)
    return slots


def income_per_hour(exp_data: dict) -> float:
    """Resources (fuel + ammo + steel + bauxite) the expedition brings per hour.

    Used to decide which expedition gets the sparkled ships first when there are
    not enough for all of them: great success adds a share of these resources, so
    the expedition that brings more per hour gains more from it.
    """
    if not exp_data or not exp_data.get("time"):
        return 0.0
    total = sum(exp_data.get(key, 0) or 0 for key in ("fuel", "ammo", "steel", "baux"))
    return total * 60.0 / exp_data["time"]


def supply_cost(ship) -> int:
    """What the ship costs to resupply after the expedition."""
    return (ship.fuel_max or 0) + (ship.ammo_max or 0)


class GreatSuccessPlan:
    def __init__(self, ships, rate):
        self.ships = ships  # flagship first
        self.rate = rate

    @property
    def cost(self):
        return sum(supply_cost(ship) for ship in self.ships)

    @property
    def ship_ids(self):
        return [ship.production_id for ship in self.ships]


def plan_normal_fleet(
    exp_data: dict,
    candidates: list,
    current_ids: set,
    family_of,
) -> "GreatSuccessPlan | None":
    """
    The cheapest sparkled fleet that reaches the highest rate the candidates allow.

    It looks for 6 sparkled ships first (100 %); when that cannot be made up it tries
    one ship less, down to the least the expedition takes. Within a size the fleet
    with the lowest resupply cost wins, and ships already in the fleet are preferred
    when costs tie. None when not even the smallest fleet can be made up.

    exp_data: an entry of data/expedition/expedition.json
    candidates: the ships that may be used, those of the fleet itself included
    current_ids: production ids of the ships in the fleet now
    family_of: api_id -> family id; two ships of one family cannot sail together
    """
    slots = parse_composition(exp_data["reqComposition"])
    if len(slots) > MAX_FLEET_SIZE:
        return None

    sparkled = [ship for ship in candidates if is_sparkled(ship)]

    def sort_key(ship):
        return (supply_cost(ship), ship.production_id not in current_ids, ship.level)

    sparkled.sort(key=sort_key)

    for size in range(MAX_FLEET_SIZE, len(slots) - 1, -1):
        fleet_slots = slots + [None] * (size - len(slots))
        ships = _cheapest_fleet(
            fleet_slots,
            sparkled,
            exp_data.get("reqFlagLevel", 0),
            exp_data.get("reqCombinedLevel", 0),
            family_of,
        )
        if ships is not None:
            return GreatSuccessPlan(ships, normal_gs_rate(ships))
    return None


def _cheapest_fleet(slots, pool, req_flag_level, req_level_sum, family_of):
    """Fill ``slots`` from ``pool`` (sorted cheapest first); flagship first, or None."""
    best = None
    best_cost = None

    for flagship in pool:
        if flagship.level < req_flag_level:
            continue

        remaining = list(slots)
        if flagship.ship_type in remaining:
            remaining.remove(flagship.ship_type)
        elif None in remaining:
            remaining.remove(None)
        else:
            continue  # the flagship fits no slot

        chosen = [flagship]
        families = {family_of(flagship.api_id)}

        def take(fits):
            for ship in pool:
                if ship in chosen or family_of(ship.api_id) in families:
                    continue
                if fits(ship):
                    chosen.append(ship)
                    families.add(family_of(ship.api_id))
                    return True
            return False

        # typed slots first, so a ship of a wanted type is not spent on an open slot
        typed = [slot for slot in remaining if slot is not None]
        open_slots = len(remaining) - len(typed)
        if not all(take(lambda ship, t=slot: ship.ship_type == t) for slot in typed):
            continue
        if not all(take(lambda ship: True) for _ in range(open_slots)):
            continue

        if sum(ship.level for ship in chosen) < req_level_sum:
            continue

        cost = sum(supply_cost(ship) for ship in chosen)
        if best_cost is None or cost < best_cost:
            best, best_cost = chosen, cost

    return best
