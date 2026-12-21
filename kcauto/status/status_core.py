"""Status snapshot: what kcauto is doing now and what it plans to do next.

kcauto writes the snapshot to ``data/temp/status/<config name>.json`` at every phase change of
the main loop, so an outside program (the web UI server) can show it without talking to the
kcauto process. The file is replaced atomically, so a reader never sees half a file.

The module only reads the state of the other modules. Building or writing the snapshot never
raises: a failing section is replaced by ``{"error": "..."}`` and a failing write is logged
at debug level, so the main loop is never interrupted by it.
"""

import atexit
import os
from datetime import datetime, timedelta

from util.json_data import JsonData
from util.activity_reporter import report_module
from util.logger import Log
from version import __version__

SCHEMA_VERSION = 1
STATUS_DIR = "data|temp|status"

# phases of the main loop (kcauto_wrapper)
PHASE_STARTING = "starting"
PHASE_INITIALIZING = "initializing"
PHASE_EXPEDITION = "expedition"
PHASE_FACTORY = "factory"
PHASE_PVP = "pvp"
PHASE_COMBAT = "combat"
PHASE_REPAIR = "repair"
PHASE_SHIP_ROTATION = "ship_rotation"
PHASE_SCHEDULER = "scheduler"
PHASE_IDLE = "idle"
PHASE_SLEEPING = "sleeping"
PHASE_RECOVERING = "recovering"
PHASE_STOPPED = "stopped"


def _iso(dt):
    """Local datetime -> ISO 8601 string with the UTC offset (None stays None)."""
    if not isinstance(dt, datetime):
        return None
    return dt.astimezone().isoformat(timespec="seconds")


def _enum(value):
    if value is None:
        return None
    return getattr(value, "name", str(value))


def _section(builder):
    try:
        return builder()
    except Exception as e:  # one broken section must not hide the others
        return {"error": f"{type(e).__name__}: {e}"}


class StatusCore(object):
    phase = PHASE_STARTING
    phase_since = None
    next_loop_time = None
    last_error = None
    _path = None

    def __init__(self):
        self.phase_since = datetime.now()
        # normal exit, scheduler "stop kcauto" rule, failed recovery; not a kill
        atexit.register(self.set_phase, PHASE_STOPPED)

    # ------------------------------------------------------------------ #
    # updates from the main loop
    def set_phase(self, phase, write=True):
        if phase != self.phase:
            self.phase = phase
            report_module(phase)
            self.phase_since = datetime.now()
        if write:
            self.write()

    def set_idle(self, seconds):
        self.next_loop_time = datetime.now() + timedelta(seconds=seconds)
        import scheduler.scheduler_core as sch

        self.set_phase(PHASE_IDLE if sch.scheduler.kca_active else PHASE_SLEEPING)

    def set_error(self, error_name):
        self.last_error = {"type": error_name, "at": _iso(datetime.now())}
        self.set_phase(PHASE_RECOVERING)

    # ------------------------------------------------------------------ #
    @property
    def path(self):
        if self._path is None:
            import args.args_core as arg

            parsed = arg.args.parsed_args
            if parsed.cfg_path:
                name = os.path.splitext(os.path.basename(parsed.cfg_path))[0]
            else:
                name = parsed.cfg
            self._path = f"{STATUS_DIR}|{name}.json"
        return self._path

    def write(self):
        try:
            JsonData.dump_json(self.snapshot(), self.path)
        except Exception as e:
            Log.log_debug_1(f"Could not write status snapshot: {e}")

    def snapshot(self):
        modules = _section(self._modules)
        fleets = _section(self._fleets)
        repair = _section(self._repair)
        scheduler = _section(self._scheduler)
        return {
            "schema": SCHEMA_VERSION,
            "version": __version__,
            "pid": os.getpid(),
            "written_at": _iso(datetime.now()),
            "state": {
                "phase": self.phase,
                "phase_since": _iso(self.phase_since),
                "next_loop_at": _iso(self.next_loop_time),
                "last_error": self.last_error,
            },
            "modules": modules,
            "upcoming": _section(
                lambda: self._upcoming(modules, fleets, repair, scheduler)
            ),
            "fleets": fleets,
            "repair": repair,
            "scheduler": scheduler,
            "stats": _section(self._stats),
        }

    # ------------------------------------------------------------------ #
    # sections
    def _modules(self):
        import combat.combat_core as com
        import expedition.expedition_core as exp
        import pvp.pvp_core as pvp
        import quest.quest_core as qst

        ret = {}
        for key, module in (
            ("expedition", exp.expedition),
            ("pvp", pvp.pvp),
            ("combat", com.combat),
            ("quest", qst.quest),
        ):
            ret[key] = {
                "enabled": module.enabled,
                "disabled_since": _iso(module.time_disabled),
            }
        ret["combat"]["next_sortie_at"] = _iso(com.combat.next_sortie_time)
        ret["pvp"]["next_pvp_at"] = _iso(pvp.pvp.next_pvp_time)
        return ret

    def _fleets(self):
        import fleet.fleet_core as flt

        ret = []
        active = flt.fleets.fleets[flt.fleets.ACTIVE_FLEET_KEY]
        for fleet_id in sorted(active):
            fleet = active[fleet_id]
            ret.append(
                {
                    "id": fleet.fleet_id,
                    "type": _enum(fleet.fleet_type),
                    "enabled": fleet.enabled,
                    "at_base": fleet.at_base,
                    "expedition_id": fleet._expedition_id,
                    "return_at": _iso(fleet.return_time),
                    "ships": [
                        {
                            "name": ship.name,
                            "level": getattr(ship, "level", None),
                            "morale": getattr(ship, "morale", None),
                            "damage": _enum(getattr(ship, "damage", None)),
                        }
                        for ship in fleet.ships
                        if ship is not None
                    ],
                }
            )
        return ret

    def _repair(self):
        import repair.repair_core as rep

        now = datetime.now()
        return {
            "docks": rep.repair.docks_count,
            "docks_available": rep.repair.docks_available_count,
            "complete_at": [
                _iso(t)
                for t in sorted(rep.repair.complete_times)
                if isinstance(t, datetime) and t > now
            ],
        }

    def _scheduler(self):
        import scheduler.scheduler_core as sch

        s = sch.scheduler
        stop_at = {id(rule): t for t, rule in s.stop_timers}
        wake_at = {id(rule): t for t, rule in s.wake_timers}
        threshold = {id(rule): n for n, rule in s.run_thresholds}
        misc = {id(rule) for rule in s.misc_rules}

        rules = []
        for rule in s.rules:
            if id(rule) in wake_at:
                state, at = "sleeping", wake_at[id(rule)]
            elif id(rule) in stop_at:
                state, at = "waiting", stop_at[id(rule)]
            elif id(rule) in threshold or id(rule) in misc:
                state, at = "waiting", None
            else:
                state, at = "done", None
            try:
                text = str(rule)
            except Exception:
                text = None
            rules.append(
                {
                    "text": text,
                    "condition": _enum(rule.condition_type),
                    "action": _enum(rule.action),
                    "module": _enum(rule.action_module),
                    "state": state,
                    # stop/sleep time for "waiting", wake time for "sleeping"
                    "at": _iso(at),
                    "run_threshold": threshold.get(id(rule)),
                }
            )
        return {
            "enabled": s.enable,
            "kca_active": s.kca_active,
            "rules": rules,
        }

    def _stats(self):
        import stats.stats_core as sts

        st = sts.stats
        rsc = st.rsc
        return {
            "started_at": _iso(st.start_time),
            "loop_count": st.loop_count,
            "combat_sorties": st.combat.combat_sorties,
            "nodes_fought": st.combat.nodes_fought,
            "ships_rescued": st.combat.ships_rescued,
            "expeditions_sent": st.expedition.expeditions_sent,
            "expeditions_received": st.expedition.expeditions_received,
            "pvp_done": st.pvp.pvp_done,
            "repairs_done": st.repair.repairs_done,
            "buckets_used": st.repair.buckets_used,
            "resupplies_done": st.resupply.resupplies_done,
            "quests_turned_in": st.quest.quests_turned_in,
            "recoveries_done": st.recovery.recoveries_done,
            "resources": {
                "fuel": rsc.fuel,
                "ammo": rsc.ammo,
                "steel": rsc.steel,
                "bauxite": rsc.bauxite,
                "bucket": rsc.bucket,
                "dev_mat": rsc.dev_mat,
            },
        }

    def _upcoming(self, modules, fleets, repair, scheduler):
        """Every known future event, soonest first."""
        events = []

        def add(at, kind, label, **extra):
            if at:
                events.append({"at": at, "kind": kind, "label": label, **extra})

        if isinstance(fleets, list):
            for fleet in fleets:
                if fleet["enabled"] and not fleet["at_base"]:
                    add(
                        fleet["return_at"],
                        "expedition_return",
                        f"Fleet {fleet['id']} returns from expedition"
                        + (
                            f" {fleet['expedition_id']}"
                            if fleet["expedition_id"]
                            else ""
                        ),
                        fleet=fleet["id"],
                    )
        if isinstance(modules, dict) and "error" not in modules:
            if modules["combat"]["enabled"]:
                add(modules["combat"]["next_sortie_at"], "sortie", "Next sortie")
            if modules["pvp"]["enabled"]:
                add(modules["pvp"]["next_pvp_at"], "pvp", "Next PvP")
        if isinstance(repair, dict) and "error" not in repair:
            for at in repair["complete_at"]:
                add(at, "repair_complete", "Repair completes")
        if isinstance(scheduler, dict) and "error" not in scheduler:
            if scheduler["enabled"]:
                for rule in scheduler["rules"]:
                    kind = (
                        "scheduler_wake"
                        if rule["state"] == "sleeping"
                        else "scheduler_rule"
                    )
                    add(rule["at"], kind, rule["text"] or rule["action"])
        add(_iso(self.next_loop_time), "next_loop", "Next loop")

        # ISO strings with the same offset sort like the datetimes they stand for
        events.sort(key=lambda e: e["at"])
        return events


status = StatusCore()
