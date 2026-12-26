"""Read current equipment contributions without changing innate or battle state."""
from dataclasses import asdict
from sqlalchemy.orm.util import identity_key
from app.database.models.hero import Hero
from app.core.generation_config import CORE_STATS
from app.core.item_stat_map import equipment_stat_totals
from app.core.derived_stats import compute_derived_for_hero
from app.services.combat_v2.hero_combat_input import (
    PVP_LEGACY, PvpProjectionContext, SpawnInput, capture_hero_combat_input, freeze,
)
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder


async def build_hero_equipment_stats(session, hero_id):
    # A same-session caller may have equipped/unequipped since the last read.
    # Reload the collection; never mutate or sum into HeroStats itself.
    cached = session.identity_map.get(identity_key(Hero, int(hero_id)))
    if cached is not None:
        session.expire(cached, ["equipment_items"])
    hero = (await CombatSnapshotBuilder(session)._load_roster_heroes([int(hero_id)]))[int(hero_id)]
    base = {key: int(getattr(hero.stats, key) or 0) for key in CORE_STATS}
    equipment = equipment_stat_totals(hero.equipment_items)
    effective = {key: base[key] + equipment.get(key, 0) for key in CORE_STATS}
    derived = compute_derived_for_hero(hero, equipment)
    context = PvpProjectionContext(10, f"a-0-hero-{hero.id}", "a", 0, SpawnInput(-2100, 0, 90),
                                   None, freeze({}), freeze({}))
    snapshot = resolve_hero_combat(capture_hero_combat_input(hero, profile=PVP_LEGACY), context).to_snapshot()
    fields = ("max_hp", "armor_efficiency", "critical_chance_pct", "critical_resistance_pct",
              "trauma_resistance_pct", "attack_power", "move_speed_cm_per_tick", "basic_attack_interval_ticks")
    return dict(base=base, equipment=equipment, effective=effective, derived=asdict(derived),
                pvp={key: getattr(snapshot, key) for key in fields})
