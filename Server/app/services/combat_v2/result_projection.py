"""Deterministic Combat V2 compatibility projection for legacy room outputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import SimulationResult
from app.services.combat_v2.simulation_persistence import CompletedBattlePersistenceResult


ProjectionSource = CompletedBattlePersistenceResult | SimulationResult


@dataclass(frozen=True, slots=True)
class ProjectedCombatV2BattleResult:
    """Legacy-compatible projection derived from authoritative Combat V2 output."""

    battle_uuid: str
    room_id: int | None
    winner_team: str
    battle_log: list[dict[str, Any]]
    rounds_done: int
    tactical_markers: list[dict[str, Any]]
    total_ticks: int
    total_events: int
    hero_names: dict[int, str]
    hero_team: dict[int, str]
    team_directive_a: dict[str, Any]
    team_directive_b: dict[str, Any]
    planning_governance: dict[str, Any]


def project_completed_battle_result(
    *,
    initial_state: InitialBattleState,
    completed_result: ProjectionSource,
    hero_names: Mapping[int, str] | None,
    hero_team: Mapping[int, str] | None,
    team_directives: Mapping[str, Mapping[str, Any]] | None,
    planning_governance: Mapping[str, Any] | None,
) -> ProjectedCombatV2BattleResult:
    """Project authoritative Combat V2 output into legacy-compatible room data."""

    simulation_result = _simulation_result(completed_result)
    resolved_hero_names = _resolve_hero_names(
        initial_state=initial_state,
        hero_names=hero_names,
    )
    resolved_hero_team = _resolve_hero_team(
        initial_state=initial_state,
        hero_team=hero_team,
    )
    resolved_team_directives = _resolve_team_directives(
        initial_state=initial_state,
        team_directives=team_directives,
    )
    return ProjectedCombatV2BattleResult(
        battle_uuid=initial_state.battle_uuid,
        room_id=initial_state.room_id,
        winner_team=str(simulation_result.winner_team),
        battle_log=project_battle_log(
            initial_state=initial_state,
            completed_result=simulation_result,
            hero_names=resolved_hero_names,
            hero_team=resolved_hero_team,
        ),
        rounds_done=project_rounds_done(
            initial_state=initial_state,
            completed_result=simulation_result,
        ),
        tactical_markers=project_tactical_markers(
            initial_state=initial_state,
            completed_result=simulation_result,
            hero_names=resolved_hero_names,
            hero_team=resolved_hero_team,
        ),
        total_ticks=int(simulation_result.total_ticks),
        total_events=int(simulation_result.total_events),
        hero_names=resolved_hero_names,
        hero_team=resolved_hero_team,
        team_directive_a=resolved_team_directives["a"],
        team_directive_b=resolved_team_directives["b"],
        planning_governance=dict(planning_governance or {}),
    )


def project_battle_log(
    *,
    initial_state: InitialBattleState,
    completed_result: ProjectionSource,
    hero_names: Mapping[int, str] | None,
    hero_team: Mapping[int, str] | None,
) -> list[dict[str, Any]]:
    """Project Combat V2 events into a deterministic legacy-style battle log."""

    simulation_result = _simulation_result(completed_result)
    resolved_hero_names = _resolve_hero_names(
        initial_state=initial_state,
        hero_names=hero_names,
    )
    resolved_hero_team = _resolve_hero_team(
        initial_state=initial_state,
        hero_team=hero_team,
    )
    participants_by_id = {
        participant.combatant_id: participant
        for participant in initial_state.participants
    }
    return [
        _project_battle_log_event(
            event=event,
            participants_by_id=participants_by_id,
            hero_names=resolved_hero_names,
            hero_team=resolved_hero_team,
        )
        for event in sorted(simulation_result.events, key=lambda item: item.sort_key)
    ]


def project_rounds_done(
    *,
    initial_state: InitialBattleState,
    completed_result: ProjectionSource,
) -> int:
    """Map Combat V2 ticks to legacy-compatible rounds.

    Combat V2 currently has no exact semantic equivalent to the old tactical
    simulator's round count. The MVP compatibility rule is one projected round
    per completed Combat V2 tick, with zero-tick battles staying at zero.
    """

    del initial_state
    simulation_result = _simulation_result(completed_result)
    return max(0, int(simulation_result.total_ticks))


def project_tactical_markers(
    *,
    initial_state: InitialBattleState,
    completed_result: ProjectionSource,
    hero_names: Mapping[int, str] | None,
    hero_team: Mapping[int, str] | None,
) -> list[dict[str, Any]]:
    """Return stable MVP tactical markers for legacy recap compatibility."""

    _simulation_result(completed_result)
    del initial_state
    del completed_result
    del hero_names
    del hero_team
    return []


def _simulation_result(completed_result: ProjectionSource) -> SimulationResult:
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    if isinstance(completed_result, CompletedBattlePersistenceResult):
        completed_result = completed_result.simulation_result
    reject_experimental_result(completed_result)
    if isinstance(completed_result, SimulationResult):
        return completed_result
    raise TypeError(
        "Combat V2 result projection requires SimulationResult or CompletedBattlePersistenceResult."
    )


def _resolve_hero_names(
    *,
    initial_state: InitialBattleState,
    hero_names: Mapping[int, str] | None,
) -> dict[int, str]:
    resolved = {
        int(participant.hero_id): str(participant.display_name)
        for participant in sorted(initial_state.participants, key=lambda item: item.hero_id)
    }
    for hero_id, display_name in sorted((hero_names or {}).items()):
        resolved[int(hero_id)] = str(display_name)
    return resolved


def _resolve_hero_team(
    *,
    initial_state: InitialBattleState,
    hero_team: Mapping[int, str] | None,
) -> dict[int, str]:
    resolved = {
        int(participant.hero_id): str(participant.team_id)
        for participant in sorted(initial_state.participants, key=lambda item: item.hero_id)
    }
    for hero_id, team_id in sorted((hero_team or {}).items()):
        resolved[int(hero_id)] = str(team_id)
    return resolved


def _resolve_team_directives(
    *,
    initial_state: InitialBattleState,
    team_directives: Mapping[str, Mapping[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    resolved = {
        "a": dict(initial_state.team_directives.get("a", {})),
        "b": dict(initial_state.team_directives.get("b", {})),
    }
    for team_id, payload in (team_directives or {}).items():
        if team_id not in ("a", "b"):
            continue
        resolved[team_id] = dict(payload or {})
    return resolved


def _project_battle_log_event(
    *,
    event: BattleEvent,
    participants_by_id: Mapping[str, CombatantSnapshot],
    hero_names: Mapping[int, str],
    hero_team: Mapping[int, str],
) -> dict[str, Any]:
    actor_combatant_id = event.actor_combatant_id
    actor_snapshot = participants_by_id.get(actor_combatant_id or "")
    actor_label = _combatant_label(
        combatant_id=actor_combatant_id,
        snapshot=actor_snapshot,
        hero_names=hero_names,
    )
    actor_team_id = _combatant_team(
        combatant_id=actor_combatant_id,
        snapshot=actor_snapshot,
        hero_team=hero_team,
    )

    primary_target_id = event.target_ids[0] if event.target_ids else None
    target_snapshot = participants_by_id.get(primary_target_id or "")
    target_label = _combatant_label(
        combatant_id=primary_target_id,
        snapshot=target_snapshot,
        hero_names=hero_names,
    )
    target_team_id = _combatant_team(
        combatant_id=primary_target_id,
        snapshot=target_snapshot,
        hero_team=hero_team,
    )
    target_labels = [
        _combatant_label(
            combatant_id=target_id,
            snapshot=participants_by_id.get(target_id),
            hero_names=hero_names,
        )
        for target_id in event.target_ids
    ]
    payload = dict(event.payload)
    amount = _payload_number(payload)
    source_skill_id = _payload_int(payload, "source_skill_id", "skill_id", "skill_instance_id")
    source_skill_code = _payload_str(payload, "source_skill_code", "skill_code")
    effect_instance_id = _payload_str(payload, "effect_instance_id")
    source_kind = _payload_str(payload, "source_kind")

    return {
        "seq": int(event.seq),
        "tick": int(event.tick),
        "time_ms": int(event.time_ms),
        "phase": event.phase,
        "event": event.event_type.value.lower(),
        "event_type": event.event_type.value,
        "actor": actor_label,
        "actor_combatant_id": actor_combatant_id,
        "actor_team": actor_team_id,
        "target": target_label,
        "target_combatant_id": primary_target_id,
        "target_team": target_team_id,
        "targets": target_labels,
        "amount": amount,
        "note": _project_note(
            event=event,
            actor_label=actor_label,
            target_label=target_label,
        ),
        "source_skill_id": source_skill_id,
        "source_skill_code": source_skill_code,
        "effect_instance_id": effect_instance_id,
        "source_kind": source_kind,
    }


def _combatant_label(
    *,
    combatant_id: str | None,
    snapshot: CombatantSnapshot | None,
    hero_names: Mapping[int, str],
) -> str | None:
    if combatant_id is None:
        return None
    if snapshot is None:
        return combatant_id
    return str(hero_names.get(snapshot.hero_id) or snapshot.display_name or combatant_id)


def _combatant_team(
    *,
    combatant_id: str | None,
    snapshot: CombatantSnapshot | None,
    hero_team: Mapping[int, str],
) -> str | None:
    if combatant_id is None:
        return None
    if snapshot is None:
        return None
    return str(hero_team.get(snapshot.hero_id) or snapshot.team_id)


def _project_note(
    *,
    event: BattleEvent,
    actor_label: str | None,
    target_label: str | None,
) -> str:
    actor = actor_label or "System"
    target = target_label or actor
    payload = dict(event.payload)
    amount = _payload_number(payload)
    skill_code = _payload_str(payload, "source_skill_code", "skill_code") or "skill"
    effect_label = _effect_label(payload)
    control_label = _control_label(payload)
    winner_team = _payload_str(payload, "winner_team")
    if event.event_type == CombatV2EventType.BATTLE_STARTED:
        return "Battle started."
    if event.event_type == CombatV2EventType.SPAWN:
        return f"{actor} spawned."
    if event.event_type == CombatV2EventType.EFFECTIVE_COMBAT_STATS:
        return f"{actor} effective combat stats recorded (telemetry)."
    if event.event_type == CombatV2EventType.SKILL_CAST_START:
        return f"{actor} started {skill_code}."
    if event.event_type == CombatV2EventType.SKILL_CAST_COMMIT:
        return f"{actor} committed {skill_code}."
    if event.event_type == CombatV2EventType.SKILL_CAST_END:
        return f"{actor} finished {skill_code}."
    if event.event_type == CombatV2EventType.SKILL_INTERRUPTED:
        if control_label:
            return f"{actor} was interrupted during {skill_code} by {control_label}."
        return f"{actor} was interrupted during {skill_code}."
    if event.event_type == CombatV2EventType.STAMINA_SPENT:
        return f"{actor} spent {_format_amount(amount)} stamina on {skill_code}."
    if event.event_type == CombatV2EventType.COOLDOWN_STARTED:
        return f"{actor} started cooldown for {skill_code}."
    if event.event_type == CombatV2EventType.BUFF_APPLIED:
        return f"{target} gained {effect_label} from {skill_code}."
    if event.event_type == CombatV2EventType.BUFF_REFRESHED:
        return f"{target} refreshed {effect_label} from {skill_code}."
    if event.event_type == CombatV2EventType.BUFF_EXPIRED:
        return f"{target} lost {effect_label}."
    if event.event_type == CombatV2EventType.DEBUFF_APPLIED:
        return f"{target} suffered {effect_label} from {skill_code}."
    if event.event_type == CombatV2EventType.DEBUFF_REFRESHED:
        return f"{target} refreshed {effect_label} from {skill_code}."
    if event.event_type == CombatV2EventType.DEBUFF_EXPIRED:
        return f"{target} cleared {effect_label}."
    if event.event_type == CombatV2EventType.CONTROL_APPLIED:
        return f"{target} was {_control_phrase(control_label)} by {skill_code}."
    if event.event_type == CombatV2EventType.CONTROL_REFRESHED:
        return f"{target} remained {_control_phrase(control_label)} by {skill_code}."
    if event.event_type == CombatV2EventType.CONTROL_EXPIRED:
        return f"{target} recovered from {control_label or effect_label}."
    if event.event_type == CombatV2EventType.DAMAGE:
        if _payload_str(payload, "source_kind") == "periodic":
            return f"{actor} dealt {_format_amount(amount)} periodic damage to {target}."
        if _payload_str(payload, "attack_type") == "skill":
            return f"{actor} dealt {_format_amount(amount)} damage to {target} with {skill_code}."
        return f"{actor} dealt {_format_amount(amount)} damage to {target}."
    if event.event_type == CombatV2EventType.HEAL:
        return f"{actor} healed {target} for {_format_amount(amount)} from {skill_code}."
    if event.event_type == CombatV2EventType.ATTACK:
        return f"{actor} attacked {target}."
    if event.event_type == CombatV2EventType.ATTACK_START:
        return f"{actor} started an attack on {target}."
    if event.event_type == CombatV2EventType.BASIC_ATTACK_START:
        return f"{actor} started a basic attack."
    if event.event_type == CombatV2EventType.MISS:
        return f"{actor} missed {target}."
    if event.event_type == CombatV2EventType.DODGE:
        return f"{target} dodged {actor}."
    if event.event_type == CombatV2EventType.MOVE:
        return f"{actor} moved."
    if event.event_type == CombatV2EventType.TARGET_LOCKED:
        return f"{actor} targeted {target}."
    if event.event_type == CombatV2EventType.TARGET_LOST:
        return f"{actor} lost target {target}."
    if event.event_type == CombatV2EventType.DEATH:
        return f"{target} died."
    if event.event_type == CombatV2EventType.KILL:
        return f"{actor} killed {target}."
    if event.event_type == CombatV2EventType.BATTLE_ENDED:
        end_reason = _payload_str(payload, "end_reason") or "unknown"
        return f"Battle ended by {end_reason}. Winner: {winner_team or 'unknown'}."
    return f"{actor} {event.event_type.value.lower()}."


def _effect_label(payload: Mapping[str, Any]) -> str:
    stat_key = _payload_str(payload, "stat_key")
    if stat_key:
        return stat_key
    control_state = _payload_str(payload, "control_state")
    if control_state:
        return control_state
    effect_type = _payload_str(payload, "effect_type")
    if effect_type and effect_type not in {"buff", "debuff", "control"}:
        return effect_type
    effect_target = _payload_str(payload, "effect_target")
    if effect_target:
        return effect_target
    if effect_type:
        return effect_type
    return "effect"


def _control_label(payload: Mapping[str, Any]) -> str | None:
    return _payload_str(payload, "interrupted_by_control", "control_state", "effect_type")


def _control_phrase(control_label: str | None) -> str:
    if control_label == "stun":
        return "stunned"
    if control_label == "root":
        return "rooted"
    if control_label == "silence":
        return "silenced"
    if control_label == "fear":
        return "feared"
    if control_label == "dominate":
        return "dominated"
    return control_label or "controlled"


def _payload_str(payload: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        text = str(value)
        if text:
            return text
    return None


def _payload_int(payload: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return int(value)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        try:
            return int(str(value))
        except (TypeError, ValueError):
            continue
    return None


def _payload_number(payload: Mapping[str, Any]) -> int | float | None:
    value = payload.get("amount")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if isinstance(value, float) and value.is_integer() else value
    return None


def _format_amount(amount: int | float | None) -> str:
    if amount is None:
        return "0"
    if isinstance(amount, float) and amount.is_integer():
        return str(int(amount))
    return str(amount)


__all__ = [
    "ProjectedCombatV2BattleResult",
    "project_battle_log",
    "project_completed_battle_result",
    "project_rounds_done",
    "project_tactical_markers",
]
