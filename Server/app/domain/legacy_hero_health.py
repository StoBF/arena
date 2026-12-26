"""Legacy body health only. Never translate these states into Combat V2 injuries."""
from app.database.models.hero import BodyPartStatus, HeroCondition

LEGACY_PARTS = frozenset({"head", "torso", "left_arm", "right_arm", "left_leg", "right_leg"})
LEGACY_STATUSES = frozenset(status.value for status in BodyPartStatus)


def status_value(value) -> str:
    return str(getattr(value, "value", value)).lower()


def legacy_condition(hero, statuses) -> HeroCondition:
    """Aggregate presentation, not a conversion of anatomical injury severity."""
    from app.domain.management_health import health_reference
    health = health_reference(hero)
    if hero.is_dead or hero.is_permadead:
        return HeroCondition.DEAD
    values = {status_value(value) for value in statuses}
    if values & {"crippled", "destroyed"}:
        anatomy = HeroCondition.CRIPPLED
    elif "broken" in values or values - LEGACY_STATUSES:
        anatomy = HeroCondition.SEVERELY_INJURED
    elif "injured" in values:
        anatomy = HeroCondition.WOUNDED
    else:
        anatomy = HeroCondition.HEALTHY
    # Preserve the existing HP condition thresholds as an independent input.
    from app.core.hero_config import CONDITION_THRESHOLDS
    ratio = health.current_hp / health.max_hp
    hp = next((HeroCondition(name) for threshold, name in CONDITION_THRESHOLDS if ratio >= threshold), HeroCondition.DEAD)
    rank = {HeroCondition.HEALTHY: 0, HeroCondition.WOUNDED: 1,
            HeroCondition.SEVERELY_INJURED: 2, HeroCondition.CRIPPLED: 3, HeroCondition.DEAD: 4}
    return max((anatomy, hp), key=rank.__getitem__)
