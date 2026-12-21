from config.config_base import ConfigBase


class ConfigSparkle(ConfigBase):
    """Auto sparkle: sail destroyers to 1-1 until their morale reaches target_morale."""

    _enabled = False
    _target_morale = 75
    _min_level = 16
    _escort_below_level = 45
    _escort_level = 1
    _escort_count = 2
    _attack_equipment = []
    _defense_equipment = []

    def __init__(self, config):
        super().__init__(config)
        self.enabled = config.get("sparkle.enabled", False)
        self.target_morale = config.get("sparkle.target_morale", 75)
        self.min_level = config.get("sparkle.min_level", 16)
        self.escort_below_level = config.get("sparkle.escort_below_level", 45)
        self.escort_level = config.get("sparkle.escort_level", 1)
        self.escort_count = config.get("sparkle.escort_count", 2)
        self.attack_equipment = config.get("sparkle.attack_equipment", [])
        self.defense_equipment = config.get("sparkle.defense_equipment", [])

    @staticmethod
    def _int(name, value, low, high):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(
                f"Specified value for sparkle.{name} must be an integer from {low} to {high}."
            )
        return value

    @staticmethod
    def _model_ids(name, value):
        """A list of equipment model ids; numbers written as strings (the CUI list editor) are accepted."""
        ids = []
        for v in value if type(value) is list else [None]:
            if type(v) is str and v.strip().isdigit():
                v = int(v.strip())
            if type(v) is not int or v <= 0:
                raise ValueError(
                    f"Specified value for sparkle.{name} must be a list of equipment model ids."
                )
            ids.append(v)
        return ids

    @property
    def enabled(self):
        return self._enabled

    @enabled.setter
    def enabled(self, value):
        if type(value) is not bool:
            raise ValueError("Specified value for sparkle.enabled is not a boolean.")
        self._enabled = value

    @property
    def target_morale(self):
        return self._target_morale

    @target_morale.setter
    def target_morale(self, value):
        self._target_morale = self._int("target_morale", value, 50, 100)

    @property
    def min_level(self):
        return self._min_level

    @min_level.setter
    def min_level(self, value):
        self._min_level = self._int("min_level", value, 1, 185)

    @property
    def escort_below_level(self):
        return self._escort_below_level

    @escort_below_level.setter
    def escort_below_level(self, value):
        self._escort_below_level = self._int("escort_below_level", value, 1, 186)

    @property
    def escort_level(self):
        return self._escort_level

    @escort_level.setter
    def escort_level(self, value):
        self._escort_level = self._int("escort_level", value, 1, 185)

    @property
    def escort_count(self):
        return self._escort_count

    @escort_count.setter
    def escort_count(self, value):
        self._escort_count = self._int("escort_count", value, 0, 5)

    @property
    def attack_equipment(self):
        return self._attack_equipment

    @attack_equipment.setter
    def attack_equipment(self, value):
        self._attack_equipment = self._model_ids("attack_equipment", value)

    @property
    def defense_equipment(self):
        return self._defense_equipment

    @defense_equipment.setter
    def defense_equipment(self, value):
        self._defense_equipment = self._model_ids("defense_equipment", value)
