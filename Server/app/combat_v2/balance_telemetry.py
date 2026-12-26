"""Server-side balance telemetry helpers for canonical Combat V2 results."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import fmean, mean, median
from typing import Any

from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import SimulationResult


_CONTACT_EVENT_TYPES = frozenset(
    {
        "ATTACK",
        "DAMAGE",
        "PROJECTILE_IMPACT",
        "TARGET_SPOTTED",
        "CONTROL_APPLIED",
        "DEBUFF_APPLIED",
    }
)
_ATTACK_ATTEMPT_EVENT_TYPES = frozenset(
    {
        "ATTACK_START",
        "ATTACK",
        "BASIC_ATTACK_START",
        "MISS",
        "DODGE",
        "SKILL_CAST_COMMIT",
    }
)
_RETREAT_TEXT_VALUES = frozenset(
    {
        "retreat",
        "retreating",
        "fallback",
        "fall_back",
        "kite",
        "kiting",
    }
)


@dataclass(frozen=True, slots=True)
class CombatV2BalanceMetrics:
    """Serializable balance metrics extracted from one authoritative battle run."""

    battle_uuid: str
    tick_rate: int
    total_duration_seconds: float
    time_to_first_contact: float | None
    successful_hits_to_kill: int
    miss_rate: float
    dodge_rate: float
    projectile_travel_ms: float | None
    projectile_travel_samples_ms: tuple[int, ...]
    retreat_events_count: int
    attack_attempts_count: int
    successful_hits_count: int
    miss_events_count: int
    dodge_events_count: int
    winner_team: str
    end_reason: str
    total_ticks: int
    total_events: int

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""

        return {
            "battle_uuid": self.battle_uuid,
            "tick_rate": int(self.tick_rate),
            "total_duration_seconds": float(self.total_duration_seconds),
            "time_to_first_contact": self.time_to_first_contact,
            "successful_hits_to_kill": int(self.successful_hits_to_kill),
            "miss_rate": float(self.miss_rate),
            "dodge_rate": float(self.dodge_rate),
            "projectile_travel_ms": self.projectile_travel_ms,
            "projectile_travel_samples_ms": list(self.projectile_travel_samples_ms),
            "retreat_events_count": int(self.retreat_events_count),
            "attack_attempts_count": int(self.attack_attempts_count),
            "successful_hits_count": int(self.successful_hits_count),
            "miss_events_count": int(self.miss_events_count),
            "dodge_events_count": int(self.dodge_events_count),
            "winner_team": self.winner_team,
            "end_reason": self.end_reason,
            "total_ticks": int(self.total_ticks),
            "total_events": int(self.total_events),
        }

    def to_json(self) -> str:
        """Serialize metrics to stable JSON."""

        return json.dumps(self.to_dict(), sort_keys=True)


@dataclass(frozen=True, slots=True)
class CombatV2Phase6MovementTelemetry:
    """Deterministic tactical movement telemetry for Phase 6 balance fixtures."""

    total_ticks: int
    winner_team: str
    total_damage_by_team: dict[str, int]
    total_move_events: int
    movement_intent_counts: dict[str, int]
    average_distance_to_target: float | None
    attacks_attempted: int
    hits: int
    misses: int
    dodges: int
    deaths: int
    time_to_first_contact_tick: int | None
    first_target_spotted_tick: int | None
    time_to_first_damage_tick: int | None
    path_debug_move_events: int

    def to_dict(self) -> dict[str, Any]:
        """Return a stable JSON-serializable representation."""

        return {
            "total_ticks": int(self.total_ticks),
            "winner_team": self.winner_team,
            "total_damage_by_team": dict(sorted(self.total_damage_by_team.items())),
            "total_move_events": int(self.total_move_events),
            "movement_intent_counts": dict(sorted(self.movement_intent_counts.items())),
            "average_distance_to_target": self.average_distance_to_target,
            "attacks_attempted": int(self.attacks_attempted),
            "hits": int(self.hits),
            "misses": int(self.misses),
            "dodges": int(self.dodges),
            "deaths": int(self.deaths),
            "time_to_first_contact_tick": self.time_to_first_contact_tick,
            "first_target_spotted_tick": self.first_target_spotted_tick,
            "time_to_first_damage_tick": self.time_to_first_damage_tick,
            "path_debug_move_events": int(self.path_debug_move_events),
        }

    def to_json(self) -> str:
        """Serialize metrics to stable JSON."""

        return json.dumps(self.to_dict(), sort_keys=True)


def collect_balance_metrics(
    *,
    initial_state: InitialBattleState,
    simulation_result: SimulationResult,
) -> CombatV2BalanceMetrics:
    """Collect balance metrics from the authoritative Combat V2 event stream."""

    tick_rate = max(1, int(initial_state.tick_rate))
    ordered_events = sorted(simulation_result.events, key=lambda event: event.sort_key)
    first_contact = _first_contact_event(ordered_events)
    projectile_travel_samples = _projectile_travel_samples_ms(ordered_events)
    projectile_travel_ms = (
        float(median(projectile_travel_samples))
        if projectile_travel_samples
        else None
    )

    successful_damage_events = [
        event
        for event in ordered_events
        if _event_type_name(event) == "DAMAGE" and _payload_number(event, "amount") > 0.0
    ]
    miss_events_count = sum(1 for event in ordered_events if _is_miss_event(event))
    dodge_events_count = sum(1 for event in ordered_events if _is_dodge_event(event))
    attack_start_events_count = sum(
        1 for event in ordered_events if _event_type_name(event) == "ATTACK_START"
    )
    legacy_attack_attempt_events_count = sum(
        1 for event in ordered_events if _is_attack_attempt_event(event)
    )
    attack_attempts_count = max(
        attack_start_events_count or legacy_attack_attempt_events_count,
        len(successful_damage_events) + miss_events_count + dodge_events_count,
    )

    return CombatV2BalanceMetrics(
        battle_uuid=simulation_result.battle_uuid,
        tick_rate=tick_rate,
        total_duration_seconds=_seconds_for_tick(
            tick=int(simulation_result.total_ticks),
            tick_rate=tick_rate,
        ),
        time_to_first_contact=(
            _seconds_for_tick(tick=int(first_contact.tick), tick_rate=tick_rate)
            if first_contact is not None
            else None
        ),
        successful_hits_to_kill=_successful_hits_to_kill(ordered_events),
        miss_rate=_safe_rate(miss_events_count, attack_attempts_count),
        dodge_rate=_safe_rate(dodge_events_count, attack_attempts_count),
        projectile_travel_ms=projectile_travel_ms,
        projectile_travel_samples_ms=tuple(projectile_travel_samples),
        retreat_events_count=sum(1 for event in ordered_events if _is_retreat_event(event)),
        attack_attempts_count=attack_attempts_count,
        successful_hits_count=len(successful_damage_events),
        miss_events_count=miss_events_count,
        dodge_events_count=dodge_events_count,
        winner_team=str(simulation_result.winner_team),
        end_reason=str(simulation_result.end_reason),
        total_ticks=int(simulation_result.total_ticks),
        total_events=int(simulation_result.total_events),
    )


def collect_phase6_movement_telemetry(
    *,
    initial_state: InitialBattleState,
    simulation_result: SimulationResult,
) -> CombatV2Phase6MovementTelemetry:
    """Collect tactical movement pacing telemetry from one deterministic battle run."""

    ordered_events = sorted(simulation_result.events, key=lambda event: event.sort_key)
    team_by_combatant_id = {
        participant.combatant_id: str(participant.team_id)
        for participant in initial_state.participants
    }

    move_events = [event for event in ordered_events if _event_type_name(event) == "MOVE"]
    movement_intents = Counter(
        _payload_text(event, "movement_intent")
        or _payload_text(event, "movement_reason")
        or "unknown"
        for event in move_events
    )
    distance_samples = [
        _payload_number(event, "distance_cm")
        for event in move_events
        if _payload_number(event, "distance_cm") > 0.0
    ]
    damage_events = [
        event
        for event in ordered_events
        if _event_type_name(event) == "DAMAGE" and _payload_number(event, "amount") > 0.0
    ]
    total_damage_by_team: Counter[str] = Counter()
    for event in damage_events:
        source_team = team_by_combatant_id.get(str(event.actor_combatant_id or ""), "unknown")
        total_damage_by_team[source_team] += int(round(_payload_number(event, "amount")))

    first_contact = _first_contact_event(ordered_events)
    first_spotted = _first_event_of_type(ordered_events, "TARGET_SPOTTED")
    first_damage = damage_events[0] if damage_events else None
    miss_events_count = sum(1 for event in ordered_events if _is_miss_event(event))
    dodge_events_count = sum(1 for event in ordered_events if _is_dodge_event(event))
    hits = len(damage_events)
    direct_attempt_events_count = sum(
        1
        for event in ordered_events
        if _event_type_name(event) in {"ATTACK", "SKILL_CAST_COMMIT"}
    )
    attacks_attempted = max(
        direct_attempt_events_count,
        hits + miss_events_count + dodge_events_count,
    )

    return CombatV2Phase6MovementTelemetry(
        total_ticks=int(simulation_result.total_ticks),
        winner_team=str(simulation_result.winner_team),
        total_damage_by_team=dict(sorted(total_damage_by_team.items())),
        total_move_events=len(move_events),
        movement_intent_counts=dict(sorted(movement_intents.items())),
        average_distance_to_target=(
            round(float(mean(distance_samples)), 3) if distance_samples else None
        ),
        attacks_attempted=attacks_attempted,
        hits=hits,
        misses=miss_events_count,
        dodges=dodge_events_count,
        deaths=sum(1 for event in ordered_events if _event_type_name(event) == "DEATH"),
        time_to_first_contact_tick=int(first_contact.tick) if first_contact is not None else None,
        first_target_spotted_tick=int(first_spotted.tick) if first_spotted is not None else None,
        time_to_first_damage_tick=int(first_damage.tick) if first_damage is not None else None,
        path_debug_move_events=sum(1 for event in move_events if "path_id" in dict(event.payload)),
    )


def aggregate_balance_metrics(
    metrics: Sequence[CombatV2BalanceMetrics],
    *,
    label: str | None = None,
) -> dict[str, Any]:
    """Aggregate multiple battle metric samples into a JSON-friendly summary."""

    samples = list(metrics)
    summary: dict[str, Any] = {
        "label": label,
        "sample_count": len(samples),
        "winners": dict(Counter(sample.winner_team for sample in samples)),
        "end_reasons": dict(Counter(sample.end_reason for sample in samples)),
        "metrics": {},
    }
    metric_fields = (
        "total_duration_seconds",
        "time_to_first_contact",
        "successful_hits_to_kill",
        "miss_rate",
        "dodge_rate",
        "projectile_travel_ms",
        "retreat_events_count",
        "attack_attempts_count",
        "successful_hits_count",
    )
    for field_name in metric_fields:
        values = [
            float(value)
            for sample in samples
            if (value := getattr(sample, field_name)) is not None
        ]
        summary["metrics"][field_name] = _numeric_summary(values)

    projectile_samples = [
        float(projectile_travel_ms)
        for sample in samples
        for projectile_travel_ms in sample.projectile_travel_samples_ms
    ]
    summary["metrics"]["projectile_travel_samples_ms"] = _numeric_summary(projectile_samples)
    return summary


def _first_contact_event(events: Iterable[BattleEvent]) -> BattleEvent | None:
    for event in events:
        if _event_type_name(event) in _CONTACT_EVENT_TYPES:
            return event
    return None


def _first_event_of_type(events: Iterable[BattleEvent], event_type_name: str) -> BattleEvent | None:
    normalized = event_type_name.strip().upper()
    for event in events:
        if _event_type_name(event) == normalized:
            return event
    return None


def _successful_hits_to_kill(events: Sequence[BattleEvent]) -> int:
    first_death_sort_key: tuple[int, int] | None = None
    first_dead_combatant_id: str | None = None
    for event in events:
        if _event_type_name(event) == "DEATH":
            first_death_sort_key = event.sort_key
            first_dead_combatant_id = event.actor_combatant_id
            break

    hits = 0
    for event in events:
        if first_death_sort_key is not None and event.sort_key > first_death_sort_key:
            break
        if _event_type_name(event) != "DAMAGE":
            continue
        if first_dead_combatant_id is not None and not _event_targets_combatant(
            event=event,
            combatant_id=first_dead_combatant_id,
        ):
            continue
        if _payload_number(event, "amount") > 0.0:
            hits += 1
    return hits


def _projectile_travel_samples_ms(events: Sequence[BattleEvent]) -> list[int]:
    spawned_at_ms_by_projectile_id: dict[str, int] = {}
    samples_ms: list[int] = []
    for event in events:
        projectile_id = _payload_text(event, "projectile_id")
        if not projectile_id:
            continue
        event_type = _event_type_name(event)
        if event_type == "PROJECTILE_SPAWNED":
            spawned_at_ms_by_projectile_id[projectile_id] = int(event.time_ms)
            continue
        if event_type != "PROJECTILE_IMPACT":
            continue
        spawned_at_ms = spawned_at_ms_by_projectile_id.get(projectile_id)
        if spawned_at_ms is None:
            continue
        travel_ms = max(0, int(event.time_ms) - int(spawned_at_ms))
        samples_ms.append(travel_ms)
    return samples_ms


def _is_attack_attempt_event(event: BattleEvent) -> bool:
    event_type = _event_type_name(event)
    if event_type in _ATTACK_ATTEMPT_EVENT_TYPES:
        return True
    action = _payload_text(event, "action") or _payload_text(event, "intent_type")
    return action in {"attack", "basic_attack", "cast_skill"}


def _is_miss_event(event: BattleEvent) -> bool:
    if _event_type_name(event) == "MISS":
        return True
    payload = dict(event.payload)
    if bool(payload.get("missed")):
        return True
    outcome = _payload_text(event, "outcome") or _payload_text(event, "result")
    return outcome in {"miss", "missed"}


def _is_dodge_event(event: BattleEvent) -> bool:
    if _event_type_name(event) == "DODGE":
        return True
    payload = dict(event.payload)
    if bool(payload.get("dodged")):
        return True
    outcome = _payload_text(event, "outcome") or _payload_text(event, "result")
    return outcome in {"dodge", "dodged", "evaded", "evade"}


def _is_retreat_event(event: BattleEvent) -> bool:
    event_type = _event_type_name(event)
    if event_type == "RETREAT":
        return True
    payload = dict(event.payload)
    text_keys = (
        "action",
        "intent_type",
        "movement_mode",
        "reason",
        "decision",
        "state",
    )
    for key in text_keys:
        if _normalized_text(payload.get(key)) in _RETREAT_TEXT_VALUES:
            return True
    reason_tags = payload.get("reason_tags")
    if isinstance(reason_tags, list):
        return any(_normalized_text(tag) in _RETREAT_TEXT_VALUES for tag in reason_tags)
    return False


def _event_targets_combatant(*, event: BattleEvent, combatant_id: str) -> bool:
    if combatant_id in event.target_ids:
        return True
    return _payload_text(event, "target_id") == _normalized_text(combatant_id)


def _event_type_name(event: BattleEvent) -> str:
    raw_event_type = event.event_type
    value = getattr(raw_event_type, "value", raw_event_type)
    return str(value).strip().upper()


def _payload_text(event: BattleEvent, key: str) -> str:
    return _normalized_text(dict(event.payload).get(key))


def _payload_number(event: BattleEvent, key: str) -> float:
    raw_value = dict(event.payload).get(key)
    if raw_value in (None, ""):
        return 0.0
    try:
        return float(raw_value)
    except (TypeError, ValueError):
        return 0.0


def _normalized_text(raw_value: object) -> str:
    return str(raw_value).strip().lower() if raw_value not in (None, "") else ""


def _seconds_for_tick(*, tick: int, tick_rate: int) -> float:
    return round(float(max(0, int(tick))) / float(max(1, int(tick_rate))), 3)


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(float(numerator) / float(denominator), 6)


def _numeric_summary(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "min": None,
            "median": None,
            "mean": None,
            "max": None,
        }
    ordered = sorted(float(value) for value in values)
    return {
        "count": len(ordered),
        "min": round(float(ordered[0]), 6),
        "median": round(float(median(ordered)), 6),
        "mean": round(float(fmean(ordered)), 6),
        "max": round(float(ordered[-1]), 6),
    }


__all__ = [
    "CombatV2BalanceMetrics",
    "CombatV2Phase6MovementTelemetry",
    "aggregate_balance_metrics",
    "collect_balance_metrics",
    "collect_phase6_movement_telemetry",
]
