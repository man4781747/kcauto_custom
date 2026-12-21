import traceback
from util.pyvisauto import FindFailed
from time import sleep

import startup.kcauto as _
import args.args_core as arg
from constants import LOOP_BREAK_SECONDS
from util.exceptions import ApiException, Catbomb201Exception, ChromeCrashException
from util.logger import Log
from util.recovery import Recovery
import ships.equipment_core as equ
import status.status_core as stt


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
                _.kcauto.hook_health_check()
                _.kcauto.check_config()
                if _.kcauto.scheduler_kca_active:
                    Log.log_debug_1("New kca_loop started")

                    stt.status.set_phase(stt.PHASE_INITIALIZING)
                    _.kcauto.initialization_check()
                    stt.status.set_phase(stt.PHASE_EXPEDITION)
                    _.kcauto.run_expedition_logic()
                    stt.status.set_phase(stt.PHASE_FACTORY)
                    _.kcauto.run_factory_logic()
                    stt.status.set_phase(stt.PHASE_PVP)
                    _.kcauto.run_pvp_logic()
                    stt.status.set_phase(stt.PHASE_COMBAT)
                    _.kcauto.run_combat_logic()
                    _.kcauto.run_sparkle_logic()

                    stt.status.set_phase(stt.PHASE_REPAIR)
                    _.kcauto.run_repair_logic(passive_only=True)
                    stt.status.set_phase(stt.PHASE_SHIP_ROTATION)
                    _.kcauto.run_ship_rotation_logic()
                    _.kcauto.check_end_loop_at_port()
                    _.kcauto.print_stats()
                stt.status.set_phase(stt.PHASE_SCHEDULER, write=False)
                _.kcauto.run_scheduler()
                stt.status.set_idle(LOOP_BREAK_SECONDS)
                sleep(LOOP_BREAK_SECONDS)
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
