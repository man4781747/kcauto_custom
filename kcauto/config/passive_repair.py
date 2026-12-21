from config.config_base import ConfigBase
from kca_enums.damage_states import DamageStateEnum


class ConfigPassiveRepair(ConfigBase):
    """Repair dock settings (passive_repair.*).

    Besides passive repair of idle ships, this holds the rules shared by every
    repair: keeping a dock free with buckets, repairing expedition fleets
    before they are sent and repairing sparkle ships. Configs written before
    those rules existed lack their keys; compatibility_fix fills them from the
    template, and the defaults below cover a config built by hand.
    """

    _enabled = False
    _repair_threshold = 0
    _slots_to_reserve = 0
    _keep_one_dock_free = True
    _keep_free_min_minutes = 30
    _expedition_enabled = True
    _expedition_threshold = DamageStateEnum.MINOR
    _expedition_bucket_minutes = 30
    _sparkle_threshold = DamageStateEnum.MODERATE
    _sparkle_bucket_threshold = DamageStateEnum.MODERATE
    _sparkle_bucket_minutes = 60
    _sparkle_max_docks = 3

    def __init__(self, config):
        super().__init__(config)
        self.enabled = config["passive_repair.enabled"]
        self.repair_threshold = config["passive_repair.repair_threshold"]
        self.slots_to_reserve = config["passive_repair.slots_to_reserve"]
        self.keep_one_dock_free = config.get("passive_repair.keep_one_dock_free", True)
        self.keep_free_min_minutes = config.get(
            "passive_repair.keep_free_min_minutes", 30
        )
        self.expedition_enabled = config.get("passive_repair.expedition_enabled", True)
        self.expedition_threshold = config.get(
            "passive_repair.expedition_threshold", 2
        )
        self.expedition_bucket_minutes = config.get(
            "passive_repair.expedition_bucket_minutes", 30
        )
        self.sparkle_threshold = config.get("passive_repair.sparkle_threshold", 3)
        self.sparkle_bucket_threshold = config.get(
            "passive_repair.sparkle_bucket_threshold", 3
        )
        self.sparkle_bucket_minutes = config.get(
            "passive_repair.sparkle_bucket_minutes", 60
        )
        self.sparkle_max_docks = config.get("passive_repair.sparkle_max_docks", 3)

    @staticmethod
    def _bool(value, name):
        if type(value) is not bool:
            raise ValueError(f"Specified value for {name} is not a boolean.")
        return value

    @staticmethod
    def _minutes(value, name):
        if type(value) is not int or value < 0:
            raise ValueError(
                f"Specified value for {name} is not a whole number of minutes."
            )
        return value

    @staticmethod
    def _damage(value, name):
        if type(value) is not int or not 1 <= value <= 4:
            raise ValueError(f"Invalid damage state for {name} (1-4).")
        return DamageStateEnum(value)

    @property
    def enabled(self):
        return self._enabled

    @enabled.setter
    def enabled(self, value):
        if type(value) is not bool:
            raise ValueError(
                "Specified value for repair passive enabled is not a boolean."
            )
        self._enabled = value

    @property
    def repair_threshold(self):
        return self._repair_threshold

    @repair_threshold.setter
    def repair_threshold(self, value):
        if not DamageStateEnum.contains_value(value):
            raise ValueError("Invalid Dmaage State")
        self._repair_threshold = DamageStateEnum(value)

    @property
    def slots_to_reserve(self):
        return self._slots_to_reserve

    @slots_to_reserve.setter
    def slots_to_reserve(self, value):
        if not 0 <= value <= 3:
            raise ValueError("Invalid number of slots to reserve")
        self._slots_to_reserve = value

    @property
    def keep_one_dock_free(self):
        """When every dock is busy, use a bucket on the dock with the longest
        repair left (if over keep_free_min_minutes) so one dock stays free."""
        return self._keep_one_dock_free

    @keep_one_dock_free.setter
    def keep_one_dock_free(self, value):
        self._keep_one_dock_free = self._bool(value, "keep one dock free")

    @property
    def keep_free_min_minutes(self):
        return self._keep_free_min_minutes

    @keep_free_min_minutes.setter
    def keep_free_min_minutes(self, value):
        self._keep_free_min_minutes = self._minutes(value, "keep free min minutes")

    @property
    def expedition_enabled(self):
        """Repair damaged expedition ships before their fleet is sent."""
        return self._expedition_enabled

    @expedition_enabled.setter
    def expedition_enabled(self, value):
        self._expedition_enabled = self._bool(value, "expedition repair")

    @property
    def expedition_threshold(self):
        return self._expedition_threshold

    @expedition_threshold.setter
    def expedition_threshold(self, value):
        self._expedition_threshold = self._damage(value, "expedition threshold")

    @property
    def expedition_bucket_minutes(self):
        """An expedition ship whose repair takes longer than this gets a bucket."""
        return self._expedition_bucket_minutes

    @expedition_bucket_minutes.setter
    def expedition_bucket_minutes(self, value):
        self._expedition_bucket_minutes = self._minutes(
            value, "expedition bucket minutes"
        )

    @property
    def sparkle_threshold(self):
        return self._sparkle_threshold

    @sparkle_threshold.setter
    def sparkle_threshold(self, value):
        self._sparkle_threshold = self._damage(value, "sparkle threshold")

    @property
    def sparkle_bucket_threshold(self):
        """A sparkle ship gets a bucket only from this damage level..."""
        return self._sparkle_bucket_threshold

    @sparkle_bucket_threshold.setter
    def sparkle_bucket_threshold(self, value):
        self._sparkle_bucket_threshold = self._damage(value, "sparkle bucket threshold")

    @property
    def sparkle_bucket_minutes(self):
        """...and when its repair takes longer than this (rule A does not apply)."""
        return self._sparkle_bucket_minutes

    @sparkle_bucket_minutes.setter
    def sparkle_bucket_minutes(self, value):
        self._sparkle_bucket_minutes = self._minutes(value, "sparkle bucket minutes")

    @property
    def sparkle_max_docks(self):
        """Docks sparkle ships may take at most; one dock is always left to others."""
        return self._sparkle_max_docks

    @sparkle_max_docks.setter
    def sparkle_max_docks(self, value):
        if type(value) is not int or not 0 <= value <= 4:
            raise ValueError("Specified value for sparkle max docks is not 0-4.")
        self._sparkle_max_docks = value
