"""H1/H2 management health. No equipment, perks, repair-on-read or combat policy."""
from dataclasses import dataclass
from collections.abc import Mapping

PRIMARY = ("health", "stamina", "defense", "vision", "speed", "agility", "luck", "willpower")
STORAGE_MAX = 2**31 - 1

class ManagementHealthError(ValueError):
    def __init__(self, code: str, field: str):
        self.code, self.field = code, field
        super().__init__(f"{code}: {field}")

def integer(value, field, *, minimum=0, maximum=STORAGE_MAX):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ManagementHealthError("INVALID_HEALTH_INTEGER", field)
    return value

def management_maximum(stats, generation_level, override=None):
    if override is not None:
        return integer(override, "max_hp_override", minimum=1)
    if stats is None:
        raise ManagementHealthError("MISSING_INNATE_STATS", "stats")
    values = {k: integer(stats.get(k) if isinstance(stats, Mapping) else getattr(stats, k, None), k) for k in PRIMARY}
    generation = integer(generation_level, "hero_generation_level", minimum=1)
    return integer(values["health"] + 2 * values["defense"] + 3 * values["willpower"] + 5 * generation, "management_max_hp", minimum=1)

@dataclass(frozen=True)
class ManagementHealth:
    current_hp: int
    max_hp: int

    @property
    def full(self):
        return self.current_hp == self.max_hp

def health_reference(hero):
    maximum = management_maximum(getattr(hero, "stats", None), getattr(hero, "hero_generation_level", None), getattr(hero, "max_hp_override", None))
    current = integer(getattr(hero, "current_hp", None), "current_hp")
    if current > maximum:
        raise ManagementHealthError("HP_EXCEEDS_MANAGEMENT_MAXIMUM", "current_hp")
    return ManagementHealth(current, maximum)
