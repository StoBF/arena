"""Versioned Vault Warden tuning and deterministic mechanics primitives.

The unpublished r2 snapshot enables only the explicitly version-gated basic
attack and mass hook in Combat V2. The rest remains unintegrated: completing
it requires the action, damage and checkpoint hooks described in the report.
Nothing here should reinterpret r1 replays.
All distances are integer centimetres between actor centres, matching the
basic melee range check, and cone directions are frozen at action start.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from typing import Mapping

REVISION = "mvp-vault-warden-r2"
SPECIAL_INTERVAL_SECONDS = Fraction(5)
CORE_DAMAGE_MULTIPLIER = Fraction(6, 5)
KNOCKBACK_RECEIVED_MULTIPLIER = Fraction(3, 5)


@dataclass(frozen=True, slots=True)
class Attack:
    key: str
    damage_multiplier: Fraction
    windup_seconds: Fraction
    active_seconds: Fraction
    recovery_seconds: Fraction
    cooldown_seconds: Fraction
    stamina_fraction: Fraction
    reach_multiplier: Fraction
    shape: str


ATTACKS = {
    "stone_fist": Attack("stone_fist", Fraction(4, 5), Fraction(2, 5), Fraction(1, 10), Fraction(3, 5), Fraction(0), Fraction(0), Fraction(1), "single"),
    "vault_breaker": Attack("vault_breaker", Fraction(5, 4), Fraction(85, 100), Fraction(1, 10), Fraction(11, 10), Fraction(7), Fraction(1, 10), Fraction(1), "single"),
    "stone_sweep": Attack("stone_sweep", Fraction(17, 20), Fraction(1), Fraction(15, 100), Fraction(6, 5), Fraction(11), Fraction(14, 100), Fraction(5, 4), "cone"),
    "fault_slam": Attack("fault_slam", Fraction(11, 10), Fraction(18, 10), Fraction(15, 100), Fraction(18, 10), Fraction(16), Fraction(18, 100), Fraction(2), "circle"),
}
PHASE_WEIGHTS = ((50, 25, 15, 10), (40, 25, 20, 15), (35, 20, 20, 25))
PLATE_REDUCTION = (Fraction(15, 100), Fraction(10, 100), Fraction(5, 100))
EXPOSURE_SECONDS = (Fraction(3, 2), Fraction(3, 2), Fraction(2))


def is_warden_r2(snapshot) -> bool:
    diagnostics = snapshot.snapshot_diagnostics
    return (diagnostics.get("actor_type") == "raid_boss"
            and diagnostics.get("canonical_boss_code") == "mvp_vault_warden"
            and diagnostics.get("content_revision") == REVISION)


def clear_terminal_state(actor) -> None:
    if is_warden_r2(actor.snapshot):
        actor.warden_action_state = {}
        actor.warden_exposure_start_tick = actor.warden_exposure_end_tick = None


def build_boss_combatant() -> dict:
    """Build an unpublished r2 snapshot using the existing mass modifier hook.

    This is intentionally not wired to an installer: the whole requested kit
    is not implemented, so publishing it would falsely promise missing action
    and phase mechanics.
    """
    from app.services.mvp_raid_input import boss_combatant

    result = boss_combatant()
    result["snapshot_diagnostics"]["content_revision"] = REVISION
    result["snapshot_diagnostics"]["presentation_boss_key"] = "raid_boss.vault_warden_v2"
    modifiers = result["passive_modifiers"]
    existing = float(modifiers.get("knockback_received_pct", 0.0))
    modifiers["knockback_received_pct"] = (1.0 + existing) * 0.6 - 1.0
    return result


def prototype_vault_breaker(snapshot) -> object:
    """Return a detached test-only snapshot with the one experimental skill.

    Not used by the catalog or the ordinary r2 snapshot until its full kit,
    replay contract and balance have been validated.
    """
    from app.services.combat_v2.runtime_models import CompiledEffect, CompiledSkill
    from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM

    attack = ATTACKS["vault_breaker"]
    skill = CompiledSkill(skill_instance_id=900_100_001, catalog_skill_id=900_100_001,
        skill_code="vault_breaker", name="Vault Breaker", family="raid_warden_v2",
        source_type="BOSS", target_type="SINGLE", target_team="ENEMY", cast_type="CAST",
        cast_time_ticks=9, cooldown_ticks=70,
        stamina_cost=stamina_cost(attack, int(snapshot.stamina_base), 0),
        range_cm=min(BASIC_MELEE_ATTACK_RANGE_CM, int(snapshot.basic_attack_range_cm)),
        requires_vision=True, interruptible=True,
        effects=[CompiledEffect(effect_type="damage", effect_target="health")],
        metadata={"melee": True, "impact_multiplier": 1.0, "warden_action": "vault_breaker"})
    return snapshot.model_copy(update={"skills": [*snapshot.skills, skill]})


def prototype_warden_specials(snapshot) -> object:
    """Detached test fixture; never added to the published r2 snapshot."""
    from app.services.combat_v2.runtime_models import CompiledEffect, CompiledSkill
    from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM
    snapshot = prototype_vault_breaker(snapshot)
    reach = min(BASIC_MELEE_ATTACK_RANGE_CM, int(snapshot.basic_attack_range_cm))
    skills = list(snapshot.skills)
    for index, key in enumerate(("stone_sweep", "fault_slam"), start=2):
        attack = ATTACKS[key]
        radius = round(reach * attack.reach_multiplier)
        geometry = ({"aoe_shape": "cone", "target_anchor": "primary_target",
                     "aoe_length_cm": radius, "aoe_angle_deg": 120}
                    if key == "stone_sweep" else
                    {"aoe_shape": "circle", "target_anchor": "caster", "aoe_radius_cm": radius})
        skills.append(CompiledSkill(skill_instance_id=900_100_000 + index,
            catalog_skill_id=900_100_000 + index, skill_code=key, name=key,
            family="raid_warden_v2", source_type="BOSS", target_type="AOE", target_team="ENEMY",
            cast_type="CAST", cast_time_ticks=ceil_ticks(attack.windup_seconds, 10),
            cooldown_ticks=ceil_ticks(attack.cooldown_seconds, 10),
            stamina_cost=stamina_cost(attack, int(snapshot.stamina_base), 0),
            range_cm=radius, requires_vision=True, interruptible=True,
            effects=[CompiledEffect(effect_type="damage", effect_target="health")],
            metadata={"melee": True, "impact_multiplier": 1.0, "warden_action": key, **geometry}))
    return snapshot.model_copy(update={"skills": skills})


def ceil_ticks(seconds: Fraction, tick_rate: int) -> int:
    if tick_rate <= 0 or seconds < 0:
        raise ValueError("tick rate must be positive and duration nonnegative")
    value = seconds * tick_rate
    return (value.numerator + value.denominator - 1) // value.denominator


def timing(attack: Attack, tick_rate: int) -> dict[str, int]:
    return {"windup_ticks": ceil_ticks(attack.windup_seconds, tick_rate),
            "active_ticks": ceil_ticks(attack.active_seconds, tick_rate),
            "recovery_ticks": ceil_ticks(attack.recovery_seconds, tick_rate),
            "cooldown_ticks": ceil_ticks(attack.cooldown_seconds, tick_rate)}


def presentation_geometry(attack: Attack, reach_cm: int, origin: tuple[int, int], facing_deg: int) -> dict:
    radius = attack.reach_multiplier * reach_cm
    return {"shape": attack.shape, "radius_cm": int(radius) if radius.denominator == 1 else float(radius),
            "angle_deg": 120 if attack.shape == "cone" else None, "origin": list(origin),
            "facing_deg": int(facing_deg), "distance_convention": "round_to_even_center_cm"}


def stamina_cost(attack: Attack, maximum: int, basic_cost: int) -> int:
    if maximum < 0 or basic_cost < 0:
        raise ValueError("stamina cannot be negative")
    if attack.key == "stone_fist":
        return basic_cost
    # Skill compiler uses integer round; retain a minimum cost for positive ratios.
    return max(1, round(attack.stamina_fraction * maximum))


def in_circle(origin: tuple[int, int], point: tuple[int, int], radius_cm: int) -> bool:
    if radius_cm < 0:
        raise ValueError("radius cannot be negative")
    dx, dz = point[0] - origin[0], point[1] - origin[1]
    return dx * dx + dz * dz <= radius_cm * radius_cm


def in_frontal_120(direction: tuple[int, int], incoming: tuple[int, int]) -> bool:
    """Closed 120-degree arc; zero/unknown vectors never invent a direction."""
    fx, fz = direction
    dx, dz = incoming
    dot = fx * dx + fz * dz
    return (fx * fx + fz * fz > 0 and dx * dx + dz * dz > 0 and dot > 0
            and 4 * dot * dot >= (fx * fx + fz * fz) * (dx * dx + dz * dz))


def in_frontal_facing_deg(facing_deg: int, incoming: tuple[int, int]) -> bool:
    """Inclusive 120° arc from the authoritative integer actor facing."""
    import math
    if incoming == (0, 0):
        return False
    angle = math.degrees(math.atan2(incoming[1], incoming[0]))
    return abs((angle - int(facing_deg) + 180.0) % 360.0 - 180.0) <= 60.0 + 1e-9


def in_sector(origin: tuple[int, int], direction: tuple[int, int],
              point: tuple[int, int], radius_cm: int) -> bool:
    if not in_circle(origin, point, radius_cm):
        return False
    displacement = (point[0] - origin[0], point[1] - origin[1])
    # The centre is part of the sector if its direction is valid.
    return ((displacement == (0, 0) and direction != (0, 0))
            or in_frontal_120(direction, displacement))


def eligible_in_geometry(attack: Attack, *, origin: tuple[int, int],
                         facing: tuple[int, int], point: tuple[int, int],
                         basic_reach_cm: int, facing_deg: int | None = None) -> bool:
    """Test the same immutable origin/facing/radius that can be sent to replay."""
    if basic_reach_cm < 0:
        raise ValueError("basic reach cannot be negative")
    from app.services.combat_v2.qualified_geometry import distance
    dx, dz = point[0] - origin[0], point[1] - origin[1]
    radius = attack.reach_multiplier * basic_reach_cm
    # The current basic scheduler compares a rounded centre distance, rather
    # than exact Euclidean distance, against R. Its qualified version gives
    # the same round-to-even result without a binary floating intermediate.
    if distance(*origin, *point) > radius:
        return False
    if attack.shape != "cone":
        return True
    return ((dx == 0 and dz == 0 and facing != (0, 0)) or
            (in_frontal_facing_deg(facing_deg, (dx, dz)) if facing_deg is not None else in_frontal_120(facing, (dx, dz))))


@dataclass(slots=True)
class ActionState:
    """Serializable action ownership. This is not a replacement combat loop."""
    action_count: int = 0
    active: dict | None = None
    recovery_until_tick: int = 0
    special_ready_tick: int = 0
    cooldowns: dict[str, int] = field(default_factory=dict)

    def start(self, *, key: str, tick: int, tick_rate: int, stamina: int,
              max_stamina: int, basic_cost: int, intrinsic_damage: int,
              reach_cm: int, origin: tuple[int, int], facing: tuple[int, int],
              target_id: str | None) -> int:
        attack = ATTACKS[key]
        if (tick < 0 or stamina < 0 or stamina > max_stamina or intrinsic_damage < 0
                or reach_cm < 0 or facing == (0, 0)):
            raise ValueError("invalid action inputs")
        if self.active is not None or tick < self.recovery_until_tick:
            raise ValueError("another action owns the actor")
        if tick < self.cooldowns.get(key, 0) or (key != "stone_fist" and tick < self.special_ready_tick):
            raise ValueError("action is cooling down")
        cost = stamina_cost(attack, max_stamina, basic_cost)
        if cost > stamina:
            raise ValueError("insufficient stamina")
        values = timing(attack, tick_rate)
        impact = tick + values["windup_ticks"]
        self.action_count += 1
        self.recovery_until_tick = impact + values["active_ticks"] + values["recovery_ticks"]
        if key != "stone_fist":
            self.cooldowns[key] = tick + values["cooldown_ticks"]
            self.special_ready_tick = tick + ceil_ticks(SPECIAL_INTERVAL_SECONDS, tick_rate)
        self.active = {"action_id": self.action_count, "key": key, "start_tick": tick,
                       "impact_tick": impact, "end_tick": self.recovery_until_tick,
                       "origin": list(origin), "facing": list(facing), "target_id": target_id,
                       "intrinsic_damage": intrinsic_damage, "reach_cm": reach_cm,
                       "resolved": False}
        return stamina - cost

    def impact(self, tick: int) -> dict:
        if self.active is None or self.active["resolved"] or tick != self.active["impact_tick"]:
            raise ValueError("no impact due")
        self.active["resolved"] = True
        return dict(self.active)

    def interrupt(self, tick: int) -> dict:
        if self.active is None or tick < self.active["start_tick"] or tick >= self.recovery_until_tick:
            raise ValueError("no interruptible action")
        action = self.active
        self.active = None
        return action

    def finish(self, tick: int) -> None:
        if self.active is None or tick < self.recovery_until_tick:
            raise ValueError("recovery is not complete")
        self.active = None


@dataclass(slots=True)
class EncounterState:
    """Small serializable state; tick ordering is owned by the caller."""
    phase: int = 0
    exposure_start_tick: int | None = None
    exposure_end_tick: int | None = None

    def advance_phase(self, hp: int, max_hp: int) -> list[int]:
        if max_hp <= 0 or not 0 <= self.phase <= 2:
            raise ValueError("invalid phase or maximum HP")
        if hp <= 0:
            self.exposure_start_tick = self.exposure_end_tick = None
            return []
        transitions: list[int] = []
        if self.phase == 0 and hp * 5 <= max_hp * 3:
            self.phase = 1
            transitions.append(1)
        if self.phase == 1 and hp * 10 <= max_hp * 3:
            self.phase = 2
            transitions.append(2)
        return transitions

    def expose_after_impact(self, tick: int, tick_rate: int) -> None:
        # One interval, no stacking; phase is sampled once at this impact.
        self.exposure_start_tick = tick
        self.exposure_end_tick = tick + ceil_ticks(EXPOSURE_SECONDS[self.phase], tick_rate)

    def exposed(self, tick: int) -> bool:
        return (self.exposure_start_tick is not None and self.exposure_end_tick is not None
                and self.exposure_start_tick <= tick < self.exposure_end_tick)

    def incoming_multiplier(self, tick: int, *, zone: str | None,
                            facing: tuple[int, int], incoming: tuple[int, int] | None,
                            directional_direct: bool) -> Fraction:
        if self.exposed(tick):
            return CORE_DAMAGE_MULTIPLIER if zone == "TORSO" else Fraction(1)
        if directional_direct and incoming is not None and in_frontal_120(facing, incoming):
            return Fraction(1) - PLATE_REDUCTION[self.phase]
        return Fraction(1)


def choose_action(seed: str, decision_index: int, phase: int,
                  eligible: Mapping[str, bool], *, sweep_targets: int = 1) -> str | None:
    """Seeded stable selection over eligible actions; clustered sweep gets +5 weight."""
    if not 0 <= phase <= 2 or decision_index < 0:
        raise ValueError("invalid phase or decision index")
    keys = tuple(ATTACKS)
    weighted = [(key, PHASE_WEIGHTS[phase][index] + (5 if key == "stone_sweep" and sweep_targets > 1 else 0))
                for index, key in enumerate(keys) if eligible.get(key, False)]
    total = sum(weight for _, weight in weighted)
    if not total:
        return None
    digest = sha256(f"{seed}:vault-warden-r2:{decision_index}".encode("utf-8")).digest()
    choice = int.from_bytes(digest, "big") % total
    for key, weight in weighted:
        if choice < weight:
            return key
        choice -= weight
    raise AssertionError("weighted selection must terminate")


def select_experimental_special(context, caster, target):
    """Choose among legal prototype specials and basic using frozen seed/tick."""
    from app.services.combat_v2.effect_runtime import can_basic_attack, current_basic_attack_range_cm
    from app.services.combat_v2.skill_runtime import SkillActionSelection, can_cast_skill, classify_skill
    from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
    from app.services.combat_v2.qualified_geometry import distance
    if target is None:
        return None
    reach = current_basic_attack_range_cm(caster)
    origin = (int(caster.position_x_cm), int(caster.position_z_cm))
    target_pos = (int(target.position_x_cm), int(target.position_z_cm))
    facing = (target_pos[0] - origin[0], target_pos[1] - origin[1])
    eligible = {"stone_fist": bool(can_basic_attack(caster, context.current_tick)
        and context.current_tick >= caster.next_basic_attack_tick and distance(*origin, *target_pos) <= reach)}
    choices = {}
    reserve = basic_attack_stamina_cost("jab")
    for skill in caster.snapshot.skills:
        key = skill.skill_code
        if key not in ("vault_breaker", "stone_sweep", "fault_slam") or skill.metadata.get("warden_action") != key:
            continue
        classification = classify_skill(skill)
        # Distances are rounded integer cm before comparison to a possibly
        # fractional radius, so the largest legal integer is its floor.
        effective_range = int(reach * ATTACKS[key].reach_multiplier)
        preview_skill = skill.model_copy(update={"range_cm": effective_range})
        available = (classification is not None and caster.stamina >= skill.stamina_cost + reserve
                     and distance(*origin, *target_pos) <= effective_range
                     and can_cast_skill(context=context, caster=caster, skill=preview_skill,
                                        classification=classification, target=target))
        eligible[key] = bool(available)
        if available:
            choices[key] = SkillActionSelection(skill, classification, target.snapshot.combatant_id)
    in_sector = sum(eligible_in_geometry(ATTACKS["stone_sweep"], origin=origin, facing=facing,
        point=(int(actor.position_x_cm), int(actor.position_z_cm)), basic_reach_cm=reach)
        for actor in context.alive_combatants(context.enemy_team_id(caster.snapshot.team_id)))
    key = choose_action(f"{context.seed_fingerprint}:{caster.snapshot.combatant_id}",
                        int(context.current_tick), caster.warden_phase, eligible, sweep_targets=in_sector)
    return choices.get(key)
