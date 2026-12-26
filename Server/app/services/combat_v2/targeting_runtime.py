"""Deterministic Combat V2 target scoring and selection helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from dataclasses import dataclass
from typing import Literal

from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.threat_runtime import threat_against_combatant


EnemyTargetPurpose = Literal["attack", "control", "pressure"]
AllyTargetPurpose = Literal["heal", "buff"]
RoleFamily = Literal["vanguard", "striker", "controller", "support", "other"]


@dataclass(frozen=True, slots=True)
class EnemyTargetScore:
    """Explicit deterministic score components for one enemy target.

    Components are intentionally bounded and additive:
    - directive bonuses: explicit planning/order target intent
    - continuity: current target stability
    - local/protect threat: enemies hurting self or protected ally
    - role bias: simple role-specific preference
    - vulnerability/casting: opportunistic focus
    - distance penalty: keeps pathing practical and stable
    """

    target_id: str
    total: int
    directive_priority: int = 0
    directive_control: int = 0
    continuity: int = 0
    self_threat: int = 0
    protected_ally_threat: int = 0
    role_bias: int = 0
    vulnerability: int = 0
    casting_bonus: int = 0
    distance_penalty: int = 0


@dataclass(frozen=True, slots=True)
class AllyTargetScore:
    """Explicit deterministic score components for one ally target."""

    target_id: str
    total: int
    missing_hp: int = 0
    protected_ally_bonus: int = 0
    incoming_threat: int = 0
    role_bias: int = 0
    self_bias: int = 0
    distance_penalty: int = 0


@causal_producer
def select_best_enemy_target(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
    preferred_target: CombatantRuntime | None = None,
    purpose: EnemyTargetPurpose = "attack",
) -> CombatantRuntime | None:
    """Return the highest-scoring alive enemy target in deterministic order."""

    enemies = context.alive_combatants(context.enemy_team_id(actor.snapshot.team_id))
    if context.arena_tactics is not None:
        enemies = [enemy for enemy in enemies if enemy.snapshot.combatant_id in actor.visible_target_ids]
    perception = getattr(context, "perception_runtime", None)
    if perception is not None and perception.has_evaluated_team(actor.snapshot.team_id):
        enemies = [
            enemy
            for enemy in enemies
            if perception.is_enemy_visible(actor=actor, enemy=enemy)
        ]
    if not enemies:
        return None
    ordered = sorted(
        enemies,
        key=lambda enemy: _enemy_sort_key(
            score_enemy_target(
                context=context,
                actor=actor,
                target=enemy,
                preferred_target=preferred_target,
                purpose=purpose,
            ),
            actor=actor,
            target=enemy,
        ),
    )
    return ordered[0] if ordered else None


@causal_producer
def select_best_ally_target(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
    purpose: AllyTargetPurpose,
) -> CombatantRuntime | None:
    """Return the highest-scoring ally target in deterministic order."""

    allies = [
        ally
        for ally in context.alive_combatants(actor.snapshot.team_id)
        if _is_valid_ally_candidate(actor=actor, ally=ally, purpose=purpose)
    ]
    if not allies:
        return None
    ordered = sorted(
        allies,
        key=lambda ally: _ally_sort_key(
            score_ally_target(
                context=context,
                actor=actor,
                target=ally,
                purpose=purpose,
            ),
            actor=actor,
            target=ally,
        ),
    )
    return ordered[0] if ordered else None


@causal_producer
def score_enemy_target(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    preferred_target: CombatantRuntime | None = None,
    purpose: EnemyTargetPurpose = "attack",
) -> EnemyTargetScore:
    """Score one enemy target with bounded, deterministic integer components."""

    role_family = _role_family(actor.snapshot.primary_role)
    priority_target_id = _priority_target_combatant_id(context=context, actor=actor)
    control_target_id = _control_target_combatant_id(context=context, actor=actor)
    protected_ally_id = _protected_ally_combatant_id(context=context, actor=actor)
    continuity = 120 if _combatant_id(preferred_target) == target.snapshot.combatant_id else 0
    directive_priority = 400 if priority_target_id == target.snapshot.combatant_id else 0
    directive_control = (
        260
        if purpose == "control" and control_target_id == target.snapshot.combatant_id
        else 0
    )
    self_threat = min(
        220,
        threat_against_combatant(
            target=actor,
            source_combatant_id=target.snapshot.combatant_id,
        ) * 2,
    )
    protected_ally_threat = min(
        260,
        _protected_ally_threat(
            context=context,
            protected_ally_id=protected_ally_id,
            source_combatant_id=target.snapshot.combatant_id,
        ) * 2,
    )
    vulnerability = _enemy_vulnerability_score(actor=actor, target=target, role_family=role_family)
    casting_bonus = _enemy_casting_bonus(role_family=role_family, target=target, purpose=purpose)
    role_bias = _enemy_role_bias(
        context=context,
        actor=actor,
        target=target,
        role_family=role_family,
        purpose=purpose,
    )
    distance_penalty = min(180, _distance_cm(actor, target) // 5)
    total = (
        directive_priority
        + directive_control
        + continuity
        + self_threat
        + protected_ally_threat
        + vulnerability
        + casting_bonus
        + role_bias
        - distance_penalty
    )
    return EnemyTargetScore(
        target_id=target.snapshot.combatant_id,
        total=total,
        directive_priority=directive_priority,
        directive_control=directive_control,
        continuity=continuity,
        self_threat=self_threat,
        protected_ally_threat=protected_ally_threat,
        role_bias=role_bias,
        vulnerability=vulnerability,
        casting_bonus=casting_bonus,
        distance_penalty=distance_penalty,
    )


@causal_producer
def score_ally_target(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    purpose: AllyTargetPurpose,
) -> AllyTargetScore:
    """Score one ally target with bounded, deterministic integer components."""

    protected_ally_id = _protected_ally_combatant_id(context=context, actor=actor)
    missing_hp = max(0, int(target.snapshot.max_hp) - int(target.hp))
    missing_hp_score = min(320, missing_hp * 5) if purpose == "heal" else 0
    protected_ally_bonus = 200 if protected_ally_id == target.snapshot.combatant_id else 0
    incoming_threat = min(220, _total_incoming_threat(target=target))
    role_bias = _ally_role_bias(actor=actor, target=target, purpose=purpose)
    self_bias = 60 if target.snapshot.combatant_id == actor.snapshot.combatant_id else 0
    distance_penalty = min(120, _distance_cm(actor, target) // 8)
    total = (
        missing_hp_score
        + protected_ally_bonus
        + incoming_threat
        + role_bias
        + self_bias
        - distance_penalty
    )
    return AllyTargetScore(
        target_id=target.snapshot.combatant_id,
        total=total,
        missing_hp=missing_hp_score,
        protected_ally_bonus=protected_ally_bonus,
        incoming_threat=incoming_threat,
        role_bias=role_bias,
        self_bias=self_bias,
        distance_penalty=distance_penalty,
    )


def _enemy_sort_key(
    score: EnemyTargetScore,
    *,
    actor: CombatantRuntime,
    target: CombatantRuntime,
) -> tuple[int, int, str]:
    return (
        -int(score.total),
        _distance_sq(actor, target),
        target.snapshot.combatant_id,
    )


def _ally_sort_key(
    score: AllyTargetScore,
    *,
    actor: CombatantRuntime,
    target: CombatantRuntime,
) -> tuple[int, int, str]:
    return (
        -int(score.total),
        _distance_sq(actor, target),
        target.snapshot.combatant_id,
    )


def _enemy_vulnerability_score(
    *,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    role_family: RoleFamily,
) -> int:
    missing_hp = max(0, int(target.snapshot.max_hp) - int(target.hp))
    from app.services.combat_v2.qualified_contract import active
    if active(actor):
        from app.services.combat_v2.qualified_ai import vulnerability
        missing_ratio = vulnerability(target)
    else:
        missing_ratio = 0 if int(target.snapshot.max_hp) <= 0 else int((missing_hp * 100) / int(target.snapshot.max_hp))
    bonus = min(160, missing_ratio * 2)
    if role_family == "striker" and _role_family(target.snapshot.primary_role) in {"support", "controller"}:
        bonus += 80
    elif role_family == "controller" and _role_family(target.snapshot.primary_role) in {"support", "striker"}:
        bonus += 50
    return int(bonus)


def _enemy_casting_bonus(
    *,
    role_family: RoleFamily,
    target: CombatantRuntime,
    purpose: EnemyTargetPurpose,
) -> int:
    if target.current_cast_skill_id is None or target.state != "casting":
        return 0
    if purpose == "control":
        return 220
    if role_family == "controller":
        return 180
    return 60


def _enemy_role_bias(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    role_family: RoleFamily,
    purpose: EnemyTargetPurpose,
) -> int:
    distance_bias = max(0, 120 - (_distance_cm(actor, target) // 3))
    if role_family == "vanguard":
        protected_ally_id = _protected_ally_combatant_id(context=context, actor=actor)
        ally_threat_bonus = min(
            120,
            _protected_ally_threat(
                context=context,
                protected_ally_id=protected_ally_id,
                source_combatant_id=target.snapshot.combatant_id,
            ),
        )
        return distance_bias + ally_threat_bonus
    if role_family == "striker":
        return max(0, 60 - (_distance_cm(actor, target) // 6))
    if role_family == "controller":
        return 80 if purpose == "control" else 40
    if role_family == "support":
        return max(0, 40 - (_distance_cm(actor, target) // 8))
    return 0


def _ally_role_bias(
    *,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    purpose: AllyTargetPurpose,
) -> int:
    target_role = _role_family(target.snapshot.primary_role)
    if purpose == "heal":
        if target_role == "vanguard":
            return 90
        if target_role == "striker":
            return 50
        if target_role == "support":
            return 40
        return 20
    if target_role == "vanguard":
        return 120
    if target_role == "controller":
        return 70
    if target_role == "support":
        return 50
    if target.snapshot.combatant_id == actor.snapshot.combatant_id:
        return 40
    return 20


def _is_valid_ally_candidate(
    *,
    actor: CombatantRuntime,
    ally: CombatantRuntime,
    purpose: AllyTargetPurpose,
) -> bool:
    if purpose == "heal":
        return int(ally.hp) < int(ally.snapshot.max_hp)
    return ally.snapshot.team_id == actor.snapshot.team_id


def _priority_target_combatant_id(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
) -> str | None:
    if actor.snapshot.order_primary_target not in (None, ""):
        preferred = context.combatant_for_hero_id(actor.snapshot.order_primary_target)
        if preferred is not None and preferred.snapshot.team_id != actor.snapshot.team_id and _is_living(preferred):
            return preferred.snapshot.combatant_id
    preferred = context.combatant_for_hero_id(
        _directive_hero_id(
            actor=actor,
            key="priority_target",
            board_marker_key="primary_target_hero_id",
        )
    )
    if preferred is None or preferred.snapshot.team_id == actor.snapshot.team_id or not _is_living(preferred):
        return None
    return preferred.snapshot.combatant_id


def _control_target_combatant_id(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
) -> str | None:
    preferred = context.combatant_for_hero_id(
        _directive_hero_id(
            actor=actor,
            key="control_target",
            board_marker_key="control_target_hero_id",
        )
    )
    if preferred is None or preferred.snapshot.team_id == actor.snapshot.team_id or not _is_living(preferred):
        return None
    return preferred.snapshot.combatant_id


def _protected_ally_combatant_id(
    *,
    context: SimulationContext,
    actor: CombatantRuntime,
) -> str | None:
    protected = context.combatant_for_hero_id(
        _directive_hero_id(
            actor=actor,
            key="protected_ally",
            board_marker_key="protect_hero_id",
        )
    )
    if protected is None or protected.snapshot.team_id != actor.snapshot.team_id or not _is_living(protected):
        return None
    return protected.snapshot.combatant_id


def _directive_hero_id(
    *,
    actor: CombatantRuntime,
    key: str,
    board_marker_key: str,
) -> int | str | None:
    team_directive = dict(actor.snapshot.team_directive or {})
    board_markers = dict(team_directive.get("board_markers") or {})
    return team_directive.get(key) or board_markers.get(board_marker_key)


def _protected_ally_threat(
    *,
    context: SimulationContext,
    protected_ally_id: str | None,
    source_combatant_id: str,
) -> int:
    if protected_ally_id in (None, ""):
        return 0
    protected_ally = context.combatants_by_id.get(protected_ally_id)
    if protected_ally is None:
        return 0
    return threat_against_combatant(
        target=protected_ally,
        source_combatant_id=source_combatant_id,
    )


def _total_incoming_threat(*, target: CombatantRuntime) -> int:
    return sum(int(value) for value in target.threat_from_combatant_id.values())


def _role_family(primary_role: str | None) -> RoleFamily:
    role = str(primary_role or "").strip().lower()
    if role in {"vanguard", "tank", "guardian"}:
        return "vanguard"
    if role in {"striker", "dps", "assassin"}:
        return "striker"
    if role in {"controller", "control"}:
        return "controller"
    if role in {"support", "healer", "transfer"}:
        return "support"
    return "other"


def _distance_sq(source: CombatantRuntime, target: CombatantRuntime) -> int:
    dx = int(target.position_x_cm) - int(source.position_x_cm)
    dz = int(target.position_z_cm) - int(source.position_z_cm)
    return (dx * dx) + (dz * dz)


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime) -> int:
    from app.services.combat_v2.qualified_contract import active
    if active(source):
        from app.services.combat_v2.qualified_geometry import distance
        return distance(source.position_x_cm,source.position_z_cm,target.position_x_cm,target.position_z_cm)
    return int(round(_distance_sq(source, target) ** 0.5))


def _combatant_id(runtime: CombatantRuntime | None) -> str | None:
    if runtime is None:
        return None
    return runtime.snapshot.combatant_id


def _is_living(combatant: CombatantRuntime) -> bool:
    return combatant.state != "dead" and int(combatant.hp) > 0


__all__ = [
    "AllyTargetScore",
    "EnemyTargetScore",
    "score_ally_target",
    "score_enemy_target",
    "select_best_ally_target",
    "select_best_enemy_target",
]
