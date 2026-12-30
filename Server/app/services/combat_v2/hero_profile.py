"""Owner-only projections. Never part of initial state, public events or RNG identity."""
from __future__ import annotations

from types import SimpleNamespace
from app.core.item_stat_map import ITEM_BONUS_STAT_MAP
from app.services.combat_v2 import defense_config, stamina_runtime
from app.services.combat_v2.profile_catalog import ASSESSABLE, MODES, digest, labels, number, publish_actions
from app.services.combat_v2.skill_runtime import classify_skill
from app.services.combat_v2.hero_combat_input import (
    PRIMARY_KEYS, PVP_LEGACY, RAID_LEGACY, PvpProjectionContext, RaidProjectionContext,
    SpawnInput, capture_hero_combat_input, freeze,
)
from app.services.combat_v2.hero_combat_resolver import LegacyPvpProjection, resolve_hero_combat
from app.services.combat_v2.perk_modifiers import PerkModifierTotals
from app.services.combat_v2.raid_profile_contract import RAID_FULL


def primary_stats(snapshot):
    """Use the accepted flat/percentage totals, not a second compilation of live content."""
    full = snapshot.hero_stat_contract
    if full:
        base, gear, effective = full["innate"], full["equipment"], full["effective"]
    else:
        base = {k: getattr(snapshot, k + "_base") for k in PRIMARY_KEYS}
        gear = snapshot.equipment_bonus
        flat = {key: value for key, value in snapshot.perk_bonus.items() if not key.endswith("_pct")}
        multipliers = {key: value + 1.0 for key, value in snapshot.perk_bonus.items() if key.endswith("_pct")}
        bonus = LegacyPvpProjection()._merge_stat_bonus_maps(
            hero=SimpleNamespace(stats=SimpleNamespace(**base)), equipment_bonus=gear,
            perk_modifiers=PerkModifierTotals(flat, multipliers))
        effective = {k: base[k] + bonus.get(k, 0) for k in PRIMARY_KEYS}
    return {k: dict(base=base[k], equipment=gear.get(k, 0),
                    perks=effective[k] - base[k] - gear.get(k, 0), effective=effective[k])
            for k in PRIMARY_KEYS}


def offline_candidate(snapshot):
    """Explicit comparison only. No router, admission code or live selector calls this."""
    if snapshot.snapshot_diagnostics.get("source") == "raid_room_lock" and not snapshot.hero_stat_contract:
        raise ValueError("A restricted Raid lacks full-source evidence")
    if snapshot.hero_stat_contract:
        return snapshot.model_copy(deep=True)
    total = primary_stats(snapshot)["stamina"]["effective"]
    if not 0 <= total <= 2**53-1:
        raise ValueError("Unrepresentable stamina capacity")
    data = snapshot.model_dump(mode="python")
    data.update(stamina_base=total, starting_stamina=total)
    for name in ("equipment_bonus", "perk_bonus"):
        data[name] = {k: v for k, v in data[name].items() if k not in ("stamina", "stamina_pct")}
    return type(snapshot).model_validate(data)


SCHEMA = "hero_combat_profile_v1"
OBSERVATION = "combat_observation_v1"
RULES = {"one_v_one": PVP_LEGACY, "five_v_five": PVP_LEGACY, "raid": RAID_LEGACY}


def preview_snapshot(hero, ruleset):
    """Use exactly the existing projection; a mode parameter never authorizes local content."""
    if hero.stats is None:
        raise ValueError("MISSING_INNATE_STATS")
    if ruleset == PVP_LEGACY:
        ctx = PvpProjectionContext(10, f"hero:{hero.id}", "a", 0, SpawnInput(0,0,0),
                                   None, freeze({}), freeze({}))
    elif ruleset in (RAID_LEGACY, RAID_FULL):
        ctx = RaidProjectionContext(0, None)
    else:
        raise ValueError("UNSUPPORTED_PROFILE")
    if ruleset == RAID_FULL:
        from app.services.mvp_raid_input import project_saved_hero
        return project_saved_hero(hero, ctx)
    return resolve_hero_combat(capture_hero_combat_input(hero, profile=ruleset), ctx).to_snapshot()


def _actions(snapshot, hero, mode, ruleset):
    from app.services.combat_v2.guard_runtime import can_guard, can_dodge
    from app.services.combat_v2.runtime_models import CombatantRuntime
    available = int(snapshot.starting_stamina)
    actor = CombatantRuntime(snapshot=snapshot, hp=snapshot.starting_hp, stamina=available,
                             position_x_cm=snapshot.spawn_x_cm, position_z_cm=snapshot.spawn_z_cm,
                             facing_deg=snapshot.spawn_facing_deg)
    # Availability is the actual executor's tick-zero gate, not a prediction
    # that the AI sees a threat or will decide to react.
    defensive = {"active_guard": can_guard(actor, 0), "active_dodge": can_dodge(actor, 0)}
    mode_key = ruleset if mode == "raid" else mode
    def action(key, handler, cost, cooldown, target, *, source="core", interrupt=False,
               evidence=None, modes=MODES, minimum=0, skill=None, requires=()):
        prerequisite = max(cost, minimum)
        if mode_key not in modes:
            status, reason = "unavailable", "mode_excluded"
        elif not handler:
            status, reason = "unsupported", "no_handler"
        elif snapshot.starting_hp <= 0 or hero.is_dead or hero.is_permadead:
            status, reason = "blocked", "not_healthy"
        elif available < prerequisite:
            status, reason = "blocked", "insufficient_stamina"
        elif requires and not defensive.get(handler, False):
            status, reason = "blocked", "condition_required"
        else:
            status, reason = "executable", "ready"
        # A local instance number or a translated name is not a new mechanic.
        parameters = skill.model_dump(mode="json", exclude={"name","catalog_skill_id","skill_instance_id","slot_index"}) if skill else None
        return dict(key=key, semantic_major=1, source=source, modes=sorted(modes),
                    trigger="observed_threat" if handler in defensive else None,
                    labels=labels(key, skill.name if skill else key), target=target,
                    cost=cost, minimum_stamina=prerequisite, cooldown_ticks=cooldown,
                    interruptible=interrupt, executor=handler, prerequisites=list(requires),
                    status=status, reason=reason, assessable=handler in ASSESSABLE,
                    evidence=evidence, parameter_revision=digest(
                        [handler, cost, cooldown, target, parameters]))
    rows = [
        action("basic_attack", "basic_attack", stamina_runtime.JAB_COST, snapshot.basic_attack_interval_ticks,
               "SINGLE", evidence="BASIC_ATTACK", requires=("living_target_in_range",)),
        action("active_guard", "active_guard", int(defense_config.GUARD_ENTER_COST),
               defense_config.GUARD_REENTER_LOCKOUT_TICKS, "SELF", minimum=int(defense_config.GUARD_MIN_STAMINA),
               evidence="GUARD_ENTER", requires=("observed_threat", "posture", "reaction_window")),
        action("active_dodge", "active_dodge", int(defense_config.DODGE_ATTEMPT_COST),
               defense_config.DODGE_COOLDOWN_TICKS, "SELF", minimum=int(defense_config.GUARD_MIN_STAMINA),
               evidence="DODGE", requires=("observed_threat", "posture", "reaction_window")),
    ]
    rows[0]["cost_by_variant"] = dict(jab=stamina_runtime.JAB_COST, cross=stamina_runtime.CROSS_COST,
        hook=stamina_runtime.HOOK_COST, heavy=stamina_runtime.HEAVY_COST, tired_light=stamina_runtime.TIRED_LIGHT_COST)
    included = set()
    for skill in snapshot.skills:
        category = classify_skill(skill)
        included.add(skill.skill_instance_id)
        code = skill.skill_code
        row = action(code, category.kind if category else None,
                     stamina_runtime.effective_skill_stamina_cost(skill), skill.cooldown_ticks, skill.target_type,
                     source="skill", skill=skill, interrupt=skill.interruptible, evidence="SKILL_COMMIT" if category else None,
                     modes=MODES - {RAID_LEGACY}, requires=("valid_target", "line_of_sight") if skill.requires_vision
                     else ("valid_target",))
        row.update(legacy_id=skill.catalog_skill_id, source_id=skill.skill_instance_id,
                   cast_ticks=skill.cast_time_ticks, target_team=skill.target_team, range_cm=skill.range_cm)
        rows.append(row)
    for saved in hero.skills:
        if saved.id in included or not getattr(saved, "is_active", True):
            continue
        row = action(saved.skill_code, None, 0, 0, "SINGLE", source="skill", modes=MODES - {RAID_LEGACY})
        row.update(source_id=saved.id, cost=None, cooldown_ticks=None, target=None,
                   minimum_stamina=None, labels=labels(saved.skill_code, saved.skill_code))
        rows.append(row)
    return rows


def _identity_fields(s):
    # The Raid bridge adds spawn/arena/side metadata after roster lock. These
    # numeric and capability inputs MUST still agree, including excluded gear.
    return {k:v for k,v in s.model_dump(mode="json").items() if k not in {
        "spawn_x_cm","spawn_z_cm","spawn_facing_deg","snapshot_diagnostics","display_name",
        "combatant_id","team_id","slot_index",
    }}


def make_profile(hero, snapshot, source, mode, ruleset, *, advisory, valid_sources=None):
    if (hero.id, hero.owner_id, hero.owner_epoch) != (source["hero_id"],source["owner_id"],source["owner_epoch"]):
        raise ValueError("PROFILE_OWNER_CHANGED")
    if (snapshot.hero_id, snapshot.user_id) != (hero.id, hero.owner_id):
        raise ValueError("PROFILE_ROSTER_CHANGED")
    stats = primary_stats(snapshot)
    for field in stats.values():
        for value in field.values():
            number(value)
    items = {eq.item_instance_id:eq.item for eq in hero.equipment_items}
    contributions = []
    for row in source["items"]:
        item = items.get(row["item_instance_id"])
        if item is None or item.id != row["template_item_id"]:
            raise ValueError("PROFILE_SOURCE_CHANGED")
        for column, stat in ITEM_BONUS_STAT_MAP.items():
            value = getattr(item, column)
            if value:
                contributions.append(dict(source="item", stat=stat, field=column,
                    amount=number(value), applied=ruleset != RAID_LEGACY,
                    identity=f"item:{row['item_instance_id']}:{row['property_revision']}:{column}"))
    for stat, field in stats.items():
        if field["perks"]:
            contributions.append(dict(source="perk", stat=stat, amount=field["perks"], applied=True,
                                      identity="perks:" + stat))
    actions = _actions(snapshot, hero, mode, ruleset)
    catalog = publish_actions(actions)
    content = dict(publication=catalog.revision,
        actions=[[row["key"],row["semantic_major"],row["parameter_revision"]] for row in actions],
        equipment=[[r["template_item_id"],r["template_revision"],r["property_revision"]] for r in source["items"]],
        modifiers=snapshot.perk_bonus, contributions=contributions)
    derived = {name:getattr(snapshot, name) for name in (
        "attack_power", "accuracy", "evasion", "initiative", "critical_chance_pct",
        "critical_resistance_pct", "armor_efficiency", "move_speed_cm_per_tick",
        "trauma_resistance_pct", "recovery_speed", "vision_range_cm", "basic_attack_interval_ticks")}
    from app.services.hero_hp import hero_view
    recovery = hero_view(hero)
    profile = dict(schema=SCHEMA, mode=mode, ruleset=ruleset, content_revision=digest(content),
        observation_schema=OBSERVATION, hero_id=hero.id, owner_epoch=hero.owner_epoch,
        state_version=hero.state_version, life_version=hero.life_version, stats=stats, derived=derived,
        stored_health=hero.stats.health,
        resources={"hp":dict(current=recovery["current_hp"] if recovery else hero.current_hp, starting=snapshot.starting_hp, maximum=snapshot.max_hp),
                   "stamina":dict(current=None, starting=snapshot.starting_stamina, maximum=snapshot.stamina_base)},
        actions=actions, contributions=contributions, sources=valid_sources if valid_sources is not None else source["items"],
        team_effects=dict(snapshot.team_directive or {}), temporary_effects=[],
        passive_modifiers=snapshot.passive_modifiers, perk_modifiers=snapshot.perk_bonus,
        excluded=["equipment","perks","skills"] if ruleset==RAID_LEGACY else [],
        projection=digest(_identity_fields(snapshot)), advisory=advisory)
    profile["fingerprint"] = digest(profile)
    return profile
