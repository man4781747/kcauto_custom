"""
Sparkle planner: which ship to sparkle next, who sails with it, and what they carry.

Sparkling here means sailing a ship as the flagship of fleet 1 to 1-1 until its
morale reaches the target. A low-level target gets two level-1 destroyers as escorts
that carry defensive equipment, and the target carries the strongest attack
equipment it can.

The functions only read Ship-like objects (ship_type, level, morale, damage,
production_id, api_id, slot_num) and callables given by the caller, so they can be
checked without a running client.
"""

from kca_enums.damage_states import DamageStateEnum
from kca_enums.ship_types import ShipTypeEnum

# Below this the ship is fatigued; it is left to rest (morale comes back to 40 by itself).
MIN_SORTIE_MORALE = 40
# The worst damage a ship may have to sail.
MAX_SORTIE_DAMAGE = DamageStateEnum.MINOR


def attack_score(stats: dict) -> int:
    """Attack value of an equipment from its master data (api_mst_slotitem)."""
    return (stats.get("api_houg", 0) or 0) + (stats.get("api_raig", 0) or 0)


def defense_score(stats: dict) -> int:
    """Defense value of an equipment from its master data (api_mst_slotitem)."""
    return (stats.get("api_souk", 0) or 0) + (stats.get("api_houk", 0) or 0)


def _damage_ok(ship) -> bool:
    damage = ship.damage
    if damage is None:
        return True
    if damage in (DamageStateEnum.RETREATED, DamageStateEnum.REPAIRING):
        return False
    return damage <= MAX_SORTIE_DAMAGE


def can_sail(ship) -> bool:
    """The ship is healthy and rested enough to sortie."""
    return (
        ship.morale is not None and ship.morale >= MIN_SORTIE_MORALE and _damage_ok(ship)
    )


def _type_ok(ship, ship_types) -> bool:
    return ship.ship_type in ship_types


def needs_sparkle(ship, target_morale, min_level, ship_types=(ShipTypeEnum.DD,)) -> bool:
    """The ship is one of those to sparkle and its morale is still below the target."""
    return (
        _type_ok(ship, ship_types)
        and ship.level >= min_level
        and ship.morale is not None
        and ship.morale < target_morale
    )


def pick_target(
    pool, target_morale, min_level, ship_types=(ShipTypeEnum.DD,), current_flagship=None
):
    """
    The ship to sparkle next, or None.

    pool: the ships that may be moved (not in another fleet, not repairing)
    current_flagship: the flagship of fleet 1; when it still needs sparkle it is kept,
                      so the fleet is not switched for nothing.
    Highest level first; ties by production id.
    """
    candidates = [
        ship
        for ship in pool
        if needs_sparkle(ship, target_morale, min_level, ship_types) and can_sail(ship)
    ]
    if not candidates:
        return None
    if current_flagship is not None:
        for ship in candidates:
            if ship.production_id == current_flagship.production_id:
                return ship
    candidates.sort(key=lambda ship: (-ship.level, ship.production_id))
    return candidates[0]


def pick_escorts(pool, target, family_of, count=2, level=1, current_ids=()):
    """
    Up to ``count`` destroyers of ``level`` to sail with ``target``; fewer when the pool
    does not have them. No two ships of one family sail together (the game refuses it).
    Ships already in fleet 1 are preferred (no switch needed), then higher morale.
    """
    taken_families = {family_of(target.api_id)}
    candidates = [
        ship
        for ship in pool
        if ship.production_id != target.production_id
        and ship.ship_type == ShipTypeEnum.DD
        and ship.level == level
        and can_sail(ship)
    ]
    candidates.sort(
        key=lambda ship: (
            ship.production_id not in current_ids,
            -(ship.morale or 0),
            ship.production_id,
        )
    )
    escorts = []
    for ship in candidates:
        if len(escorts) >= count:
            break
        family = family_of(ship.api_id)
        if family in taken_families:
            continue
        taken_families.add(family)
        escorts.append(ship)
    return escorts


def choose_equipment(ship, counts, can_equip, score_of, preferred=()):
    """
    Model ids to put in the slots of ``ship`` (at most ``ship.slot_num``), best first.

    counts:    model id -> how many can still be used; the chosen ones are taken off
    can_equip: (ship, model_id) -> bool
    score_of:  model_id -> int; only models scoring above 0 are used
    preferred: model ids from the config; when given, only these are used, in this order
    """
    if preferred:
        order = [model_id for model_id in preferred]
    else:
        order = sorted(
            (model_id for model_id in counts if score_of(model_id) > 0),
            key=lambda model_id: (-score_of(model_id), model_id),
        )
    order = [model_id for model_id in order if can_equip(ship, model_id)]

    chosen = []
    for model_id in order:
        while len(chosen) < (ship.slot_num or 0) and counts.get(model_id, 0) > 0:
            chosen.append(model_id)
            counts[model_id] -= 1
        if len(chosen) >= (ship.slot_num or 0):
            break
    return chosen


def count_models(equipments) -> dict:
    """model id -> count, for Equipment-like objects (model_id); empty ones skipped."""
    counts = {}
    for equipment in equipments:
        model_id = getattr(equipment, "model_id", 0) or 0
        if model_id > 0:
            counts[model_id] = counts.get(model_id, 0) + 1
    return counts
