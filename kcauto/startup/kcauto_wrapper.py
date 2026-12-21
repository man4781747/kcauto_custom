import traceback
from util.pyvisauto import FindFailed
from time import sleep, monotonic

import startup.kcauto as _
import args.args_core as arg
from constants import LOOP_BREAK_SECONDS
from util.exceptions import ApiException, Catbomb201Exception, ChromeCrashException
from util.logger import Log
from util.recovery import Recovery
import ships.equipment_core as equ
import status.status_core as stt
import util.timing as tm


def kcauto_main():
    """Primary method that contains kcauto and various recovery logic."""
    active_loop = True
    kca_loop = True
    while active_loop:
        try:
            # startup methods
            _.kcauto.start_kancolle()
            _.kcauto.find_kancolle()

            while kca_loop:
                # primary logic
                tm.phase("loop_start")
                _.kcauto.hook_health_check()
                _.kcauto.check_config()
                if _.kcauto.scheduler_kca_active:
                    Log.log_debug_1("New kca_loop started")

                    tm.phase("initialization")
                    stt.status.set_phase(stt.PHASE_INITIALIZING)
                    _.kcauto.initialization_check()
                    tm.phase("expedition")
                    stt.status.set_phase(stt.PHASE_EXPEDITION)
                    _.kcauto.run_expedition_logic()
                    tm.phase("factory")
                    stt.status.set_phase(stt.PHASE_FACTORY)
                    _.kcauto.run_factory_logic()
                    tm.phase("pvp")
                    stt.status.set_phase(stt.PHASE_PVP)
                    _.kcauto.run_pvp_logic()
                    tm.phase("combat")
                    stt.status.set_phase(stt.PHASE_COMBAT)
                    _.kcauto.run_combat_logic()
                    tm.phase("sparkle")
                    _.kcauto.run_sparkle_logic()

                    tm.phase("repair")
                    stt.status.set_phase(stt.PHASE_REPAIR)
                    _.kcauto.run_repair_logic(passive_only=True)
                    tm.phase("ship_rotation")
                    stt.status.set_phase(stt.PHASE_SHIP_ROTATION)
                    _.kcauto.run_ship_rotation_logic()
                    tm.phase("loop_end")
                    _.kcauto.check_end_loop_at_port()
                    _.kcauto.print_stats()
                tm.phase("scheduler")
                stt.status.set_phase(stt.PHASE_SCHEDULER, write=False)
                _.kcauto.run_scheduler()
                stt.status.set_idle(LOOP_BREAK_SECONDS)
                tm.phase("loop_sleep")
                slept_from = monotonic()
                sleep(LOOP_BREAK_SECONDS)
                tm.record("loop_sleep", monotonic() - slept_from)
                tm.loop_end()
        except FindFailed:
            stt.status.set_error("FindFailed")
            Log.log_error("FindFailed stacktrace:")
            print(traceback.format_exc())
            Log.log_error("End stacktrace.")
            if not Recovery.attempt_recovery():
                Log.log_error("Recovery failed. Shutting down kcauto.")
                active_loop = False
        except ApiException:
            stt.status.set_error("ApiException")
            Log.log_error("ApiException stacktrace:")
            print(traceback.format_exc())
            Log.log_error("End stacktrace.")
            if not Recovery.recovery_from_catbomb():
                Log.log_error("Recovery failed. Shutting down kcauto.")
                active_loop = False
        except Catbomb201Exception:
            stt.status.set_error("Catbomb201Exception")
            Log.log_error("Catbomb201Exception stacktrace:")
            print(traceback.format_exc())
            Log.log_error("End stacktrace.")
            if not Recovery.recovery_from_catbomb(catbomb_201=True):
                Log.log_error("Recovery failed. Shutting down kcauto.")
                active_loop = False
        except ChromeCrashException:
            stt.status.set_error("ChromeCrashException")
            Log.log_error("ChromeCrashException stacktrace:")
            print(traceback.format_exc())
            Log.log_error("End stacktrace.")
            if not Recovery.recovery_from_chrome_crash(crash_type=2):
                Log.log_error("Recovery failed. Shutting down kcauto.")
                active_loop = False
