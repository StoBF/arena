"""Local, read-only capture of one real Combat V2 HP-link encounter.

This module has no production call site. The experimental kernel subclasses the
ordinary loop only to observe its completed ticks. Projection never executes an
action, advances a clock, spends a resource, or emits an ordinary event.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from math import isfinite
from typing import Any

from app.services.combat_v2.hp_link_events import (
    HP_LINK_EVENT_CONTRACT_VERSION, HpLinkEventCollector, validate_hp_link_event_contract,
)
from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, HpLinkValidationError, _identifier,
)
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.stamina_runtime import stamina_max


ENCOUNTER_CONTRACT_VERSION = "hp_link_encounter_presentation_v1"
VISUAL_POLICY_VERSION = "action_visual_policy_v1"
_SAFE = 2**53 - 1
_TIMING_KEYS = (
    "startup_ticks", "active_ticks", "recovery_ticks", "active_tick",
    "recovery_until_tick", "attack_interval_ticks", "effective_attack_interval_ticks",
    "cast_time_ticks", "cast_duration_ms", "duration_ms", "movement_duration_ms",
    "hit_stagger_ticks", "hit_stagger_until_tick", "downed_until_tick",
    "knockdown_recovery_until_tick", "get_up_ticks",
)


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _number(value: Any, name: str, *, integer: bool = False, minimum: float = 0) -> int | float:
    if (type(value) not in (int, float) or not isfinite(value)
            or not minimum <= value <= _SAFE or integer and value != int(value)):
        raise HpLinkValidationError(f"invalid encounter {name}")
    return int(value) if integer or value == int(value) else float(value)


def actor_views(context) -> list[dict[str, Any]]:
    """Copy absolute values. No client-side healing or resource reconstruction."""
    rows = []
    for cid in sorted(context.combatants_by_id):
        actor = context.combatants_by_id[cid]
        snapshot = actor.snapshot
        row = {
            "id": cid, "label": snapshot.display_name, "team_id": snapshot.team_id,
            "position_cm": [_number(actor.position_x_cm, "x", integer=True, minimum=-_SAFE), 0,
                            _number(actor.position_z_cm, "z", integer=True, minimum=-_SAFE)],
            "facing_deg": _number(actor.facing_deg, "facing", minimum=-_SAFE),
            "hp": _number(actor.hp, "hp", integer=True),
            "max_hp": _number(snapshot.max_hp, "max_hp", integer=True, minimum=1),
            "stamina": _number(actor.stamina, "stamina"),
            "max_stamina": _number(stamina_max(actor), "max_stamina", minimum=1),
            "present": True,
        }
        if row["hp"] > row["max_hp"] or row["stamina"] > row["max_stamina"]:
            raise HpLinkValidationError("encounter resource exceeds capacity")
        rows.append(row)
    return rows


def _hint(event: dict) -> str:
    value = event["payload"].get("animation_hint", event["presentation_hints"].get("animation_hint"))
    if type(value) is not str or not value:
        raise HpLinkValidationError("action event has no original animation hint")
    return value


def _target(event: dict) -> str:
    target = event["payload"].get("target_id")
    if target is None and len(event["target_ids"]) == 1:
        target = event["target_ids"][0]
    if type(target) is not str or target not in event["target_ids"]:
        raise HpLinkValidationError("action target provenance is ambiguous")
    return target


def project_actions(events: list[dict], *, battle_uuid: str, tick_rate: int,
                    end_tick: int) -> list[dict[str, Any]]:
    """Derive presentation instances solely from original ordinary events.

    This intentionally does not claim server animation duration. Recovery/cast
    deadlines are gameplay facts; short hit/release holds are the named visual
    policy. A noninterrupting hit never changes a cast's lifecycle.
    """
    rows: list[dict[str, Any]] = []
    attack_by_actor: dict[str, dict] = {}
    cast_by_actor: dict[str, dict] = {}
    closed_casts: dict[tuple[str, int], dict] = {}

    def append(event, kind, actor, end, basis, reason):
        tick, seq = event["tick"], event["seq"]
        timing = {key: deepcopy(event["payload"][key]) for key in _TIMING_KEYS
                  if key in event["payload"]}
        for key, value in timing.items():
            _number(value, "timing." + key, integer=True)
        row = {
            "battle_uuid": battle_uuid,
            "instance_id": f"{battle_uuid}:action:{seq}:{actor}",
            "actor_id": actor, "action_type": kind, "animation_hint": _hint(event),
            "start_tick": tick, "start_seq": seq, "end_tick": end,
            "timing_basis": basis, "authoritative_timing": timing,
            "completion_reason": reason, "end_event_seq": None,
            "interrupted_action_id": None, "provenance_seqs": [seq],
        }
        rows.append(row)
        return row

    def close(row, event, reason):
        if row is None:
            return
        # An observed completion wins over a scheduled deadline. In particular,
        # a noninterruptible cast may commit late after knockdown/other locks.
        row["end_tick"] = event["tick"]
        row["end_event_seq"] = event["seq"]
        row["completion_reason"] = reason
        if event["seq"] not in row["provenance_seqs"]:
            row["provenance_seqs"].append(event["seq"])

    for event in events:
        kind, actor = event["event_type"], event["actor_combatant_id"]
        tick, payload = event["tick"], event["payload"]
        if kind == "ATTACK_START" and payload.get("attack_type") == "basic":
            previous = attack_by_actor.get(actor)
            if previous is not None and previous["start_tick"] <= tick < previous["end_tick"]:
                close(previous, event, "superseded_by_server_start")
            recovery = payload.get("recovery_until_tick")
            server_window = type(recovery) is int and recovery > tick
            row = append(event, "attack", actor, recovery if server_window else tick + 6,
                         "server_lifecycle" if server_window else "visual_policy",
                         "scheduled_recovery" if server_window else "visual_window_elapsed")
            # The two starts are original aliases for a single basic action.
            prior = events[event["seq"] - 1] if event["seq"] else None
            if (prior is not None and prior["event_type"] == "BASIC_ATTACK_START"
                    and prior["actor_combatant_id"] == actor and prior["tick"] == tick
                    and prior["payload"] == payload):
                row["provenance_seqs"].insert(0, prior["seq"])
            attack_by_actor[actor] = row
        elif kind == "ATTACK_START" and payload.get("attack_type") == "skill":
            row = cast_by_actor.get(actor)
            if row is None:
                # Direct offensive skills emit their impact start after the
                # original SKILL_CAST_COMMIT, unlike startup parry telegraphs.
                row = next((item for item in reversed(rows)
                            if item["actor_id"] == actor and item["action_type"] == "cast"
                            and item["completion_reason"] == "cast_committed"
                            and item["end_tick"] == tick
                            and events[item["start_seq"]]["payload"].get("skill_id") == payload.get("skill_id")), None)
                if row is None:
                    raise HpLinkValidationError("skill attack alias lacks its cast start")
            original = events[row["start_seq"]]
            if original["payload"].get("skill_id") != payload.get("skill_id"):
                raise HpLinkValidationError("skill attack alias differs from its cast")
            row["provenance_seqs"].append(event["seq"])
        elif kind == "COUNTER_ATTACK_START":
            previous = attack_by_actor.get(actor)
            if previous is not None and previous["start_tick"] <= tick < previous["end_tick"]:
                close(previous, event, "superseded_by_server_start")
            row = append(event, "attack", actor, tick + 6, "visual_policy", "visual_window_elapsed")
            attack_by_actor[actor] = row
        elif kind in ("ATTACK", "COUNTER_ATTACK"):
            row = attack_by_actor.get(actor)
            if row is not None and row["start_tick"] <= tick <= row["end_tick"]:
                row["provenance_seqs"].append(event["seq"])
        elif kind == "ATTACK_CANCELLED":
            skill_cancel = payload.get("attack_variant") == "skill"
            row = cast_by_actor.get(actor) if skill_cancel else attack_by_actor.get(actor)
            if row is None or tick < row["start_tick"] or not skill_cancel and tick > row["end_tick"]:
                raise HpLinkValidationError("attack cancellation has no preceding instance")
            if payload.get("attack_seq") is not None and payload["attack_seq"] not in row["provenance_seqs"]:
                raise HpLinkValidationError("attack cancellation refers to another instance")
            close(row, event, "attack_cancelled:" + str(payload.get("reason", "unspecified")))
            (cast_by_actor if skill_cancel else attack_by_actor).pop(actor, None)
        elif kind == "SKILL_CAST_START":
            duration = _number(payload.get("cast_time_ticks"), "cast duration", integer=True)
            if actor in cast_by_actor:
                raise HpLinkValidationError("cast start lacks completion of preceding cast")
            row = append(event, "cast", actor, tick + duration, "server_lifecycle", "scheduled_cast_commit")
            cast_by_actor[actor] = row
        elif kind == "SKILL_INTERRUPTED":
            row = cast_by_actor.pop(actor, None)
            if row is None:
                raise HpLinkValidationError("cast interruption lacks its start")
            close(row, event, "skill_interrupted:" + str(payload.get("interrupted_by_control", "unspecified")))
            closed_casts[(actor, tick)] = row
        elif kind == "SKILL_CAST_COMMIT":
            row = cast_by_actor.pop(actor, None)
            if row is None:
                raise HpLinkValidationError("cast commit lacks its start")
            close(row, event, "cast_committed")
            append(event, "release", actor, tick + 4, "visual_policy", "visual_window_elapsed")
        elif kind == "SKILL_CAST_END":
            row = cast_by_actor.pop(actor, None)
            if row is not None:
                close(row, event, "cast_ended:" + str(payload.get("reason", "completed")))
            else:
                matching = next((item for item in reversed(rows) if item["actor_id"] == actor
                                 and item["action_type"] == "cast"), None)
                if matching is None:
                    raise HpLinkValidationError("cast end lacks its start")
                matching["provenance_seqs"].append(event["seq"])
        elif kind == "MOVE":
            duration_ms = _number(payload.get("movement_duration_ms"), "movement duration", integer=True)
            duration = duration_ms * tick_rate / 1000
            if duration != int(duration) or duration < 1:
                raise HpLinkValidationError("movement duration must use complete server ticks")
            append(event, "move", actor, tick + int(duration), "server_lifecycle", "movement_window_elapsed")
        elif kind == "HIT_REACTION":
            if payload.get("reaction") == "none":
                continue
            target = _target(event)
            deadline = _number(payload.get("hit_stagger_until_tick", tick), "stagger deadline", integer=True)
            row = append(event, "hit", target, max(tick + 3, deadline), "visual_policy", "visual_window_elapsed")
            if payload.get("interrupts_cast") is True:
                prior = closed_casts.get((target, tick))
                if prior is None:
                    raise HpLinkValidationError("interrupting reaction lacks explicit cast interruption")
                row["interrupted_action_id"] = prior["instance_id"]
        elif kind in ("KNOCKDOWN", "GET_UP_START", "DEATH"):
            target = _target(event) if kind == "KNOCKDOWN" else actor
            if kind == "KNOCKDOWN":
                end = _number(payload.get("downed_until_tick"), "downed deadline", integer=True)
                row = append(event, "knockdown", target, end, "server_lifecycle", "scheduled_get_up")
            elif kind == "GET_UP_START":
                end = _number(payload.get("knockdown_recovery_until_tick"), "recovery deadline", integer=True)
                row = append(event, "get_up", target, end, "server_lifecycle", "scheduled_recovery")
            else:
                row = append(event, "death", target, end_tick + 1, "visual_policy", "terminal_pose_hold")
                prior = cast_by_actor.pop(target, None) or attack_by_actor.pop(target, None)
                if (prior is not None and prior["start_tick"] <= tick
                        and (prior["action_type"] == "cast" or tick < prior["end_tick"])):
                    close(prior, event, "death")
                    row["interrupted_action_id"] = prior["instance_id"]
        elif kind == "GET_UP_COMPLETE":
            prior = next((item for item in reversed(rows) if item["actor_id"] == actor
                          and item["action_type"] == "get_up"), None)
            if prior is None:
                raise HpLinkValidationError("get-up completion lacks its start")
            close(prior, event, "get_up_complete")
        elif kind == "BATTLE_ENDED":
            # Scheduled commit is not a completion event: a cast can remain
            # pending beyond it while the kernel skips a disabled actor.
            for prior in cast_by_actor.values():
                close(prior, event, "battle_ended")
            cast_by_actor.clear()
            for prior in rows:
                if prior["action_type"] != "death" and prior["start_tick"] <= tick < prior["end_tick"]:
                    close(prior, event, "battle_ended")
    for row in rows:
        if row["end_tick"] < row["start_tick"]:
            raise HpLinkValidationError("action lifecycle runs backwards")
        row["provenance_seqs"] = sorted(set(row["provenance_seqs"]))
    return rows


class EncounterCapture:
    """Trusted observation journal bound to one actual live kernel context."""

    def __init__(self, context):
        if (context.current_tick != 0 or context.hp_link_state is None
                or type(context.hp_link_event_capture) is not HpLinkEventCollector
                or context.hp_link_state.last_processed_tick != -1):
            raise HpLinkValidationError("encounter capture must start before the first fixture tick")
        self._context = context
        self._collector = context.hp_link_event_capture
        self._initial = deepcopy(actor_views(context))
        self._frames: list[dict] = []
        self._ordinary: list[dict] = []
        self._packet: dict | None = None

    @property
    def fixture_experiment(self):
        return HP_LINK_FIXTURE_MARKER

    def observe(self, context, *, terminal: bool = False):
        if context is not self._context or context.hp_link_event_capture is not self._collector:
            raise HpLinkValidationError("capture belongs to another encounter")
        ordinary = [event.model_dump(mode="json") for event in context.events]
        if ordinary[:len(self._ordinary)] != self._ordinary:
            raise HpLinkValidationError("observed ordinary event history changed")
        if [row["seq"] for row in ordinary] != list(range(len(ordinary))):
            raise HpLinkValidationError("ordinary event sequence is not contiguous")
        for event in ordinary:
            if event["battle_uuid"] != context.battle_uuid or event["time_ms"] != event["tick"] * 1000 // context.tick_rate:
                raise HpLinkValidationError("ordinary event belongs to a different clock")
        actors = actor_views(context)
        if [(row["id"], row["label"], row["team_id"], row["max_hp"], row["max_stamina"]) for row in actors] != [
            (row["id"], row["label"], row["team_id"], row["max_hp"], row["max_stamina"]) for row in self._initial
        ]:
            raise HpLinkValidationError("encounter original actor roster changed")
        frame = {"tick": context.current_tick, "boundary": "terminal" if terminal else "tick",
                 "ordinary_seq_after": len(ordinary), "hp_transition_count": len(self._collector.events),
                 "actors": deepcopy(actors)}
        if self._frames and self._frames[-1]["tick"] == context.current_tick:
            if not terminal:
                raise HpLinkValidationError("duplicate completed tick observation")
            self._frames[-1] = frame
        elif context.current_tick == len(self._frames):
            self._frames.append(frame)
        else:
            raise HpLinkValidationError("encounter frame history has a missing tick")
        self._ordinary = deepcopy(ordinary)
        self._packet = None

    def project(self, *, case_id="authentic_abc_melee", label="One authoritative A/B/C encounter"):
        context = self._context
        _identifier(case_id, "encounter case_id")
        _identifier(label, "encounter label")
        if not context.terminal or not self._frames or self._frames[-1]["boundary"] != "terminal":
            raise HpLinkValidationError("encounter capture is incomplete")
        if self._ordinary != [event.model_dump(mode="json") for event in context.events]:
            raise HpLinkValidationError("ordinary provenance changed after capture")
        if self._frames[-1]["actors"] != actor_views(context):
            raise HpLinkValidationError("actor state changed after terminal observation")
        contract = validate_hp_link_event_contract(context, self._collector.export(context))
        if (any(source.status != "ended" for source in context.hp_link_state.sources.values())
                or any(link.status != "cancelled" for link in context.hp_link_state.links.values())):
            raise HpLinkValidationError("encounter ended before HP-link terminal history")
        hp_events = [event.to_dict() for event in contract.events]
        ordering = ([{"kind": "ordinary", "index": index, "seq": event["seq"], "subsequence": 0}
                     for index, event in enumerate(self._ordinary)] +
                    [{"kind": "hp_link", "index": index, "seq": event["seq"],
                      "subsequence": event["transition"]["sequence"]} for index, event in enumerate(hp_events)])
        ordering.sort(key=lambda row: (row["seq"], 0 if row["kind"] == "hp_link" else 1, row["subsequence"]))
        packet = {
            "contract_version": ENCOUNTER_CONTRACT_VERSION, "fixture_experiment": HP_LINK_FIXTURE_MARKER,
            "hp_link_contract_version": HP_LINK_EVENT_CONTRACT_VERSION,
            "case_id": case_id, "label": label, "battle_uuid": context.battle_uuid,
            "tick_rate": context.tick_rate, "start_tick": 0, "end_tick": context.current_tick,
            "complete_history": True, "visual_policy_version": VISUAL_POLICY_VERSION,
            "initial_actors": deepcopy(self._initial), "ordinary_events": deepcopy(self._ordinary),
            "hp_link_events": hp_events, "frames": deepcopy(self._frames),
            "actions": project_actions(self._ordinary, battle_uuid=context.battle_uuid,
                                       tick_rate=context.tick_rate, end_tick=context.current_tick),
            "ordering": ordering,
            "provenance": {"producer": "CombatV2SimulationKernel", "capture": "post_tick_observer_v1",
                           "ordinary_sha256": _digest(self._ordinary), "hp_link_sha256": _digest(hp_events)},
            "limitations": [
                "Animation durations are visual policy unless timing_basis is server_lifecycle.",
                "A noninterrupting hit temporarily has visual priority; an active cast resumes its original phase.",
                "Per-tick frames are completed authoritative boundaries, not a general simulation checkpoint.",
                "No public replay loading, simulation restart, root motion, IK or smooth-blend claim.",
            ],
        }
        self._packet = deepcopy(packet)
        return deepcopy(packet)


def validate_encounter_contract(capture: EncounterCapture, payload: Any) -> dict:
    """Validate against retained server authority, never against self-asserted JSON.

    The client validates its structural projection separately. This API requires
    the original capture object and recomputes the exact projection from its live
    context/journal; a detached payload cannot authorize itself.
    """
    if type(capture) is not EncounterCapture or type(payload) is not dict:
        raise HpLinkValidationError("typed trusted encounter capture and object required")
    expected = capture.project()
    try:
        if _json(payload) != _json(expected):
            raise HpLinkValidationError("encounter packet differs from original server capture")
    except (ValueError, TypeError, OverflowError) as exc:
        raise HpLinkValidationError("invalid encounter packet") from exc
    return deepcopy(expected)


class EncounterCaptureKernel(CombatV2SimulationKernel):
    """Local-only observer; the inherited run/decision/transition code is intact."""

    def __init__(self, *, max_ticks=81, capture_enabled=True):
        if type(capture_enabled) is not bool:
            raise TypeError("capture_enabled must be bool")
        super().__init__(max_ticks=max_ticks)
        self.capture_enabled = capture_enabled
        self.capture: EncounterCapture | None = None
        self.final_integrity: dict | None = None

    def run_battle(self, initial_state, **kwargs):
        if self.capture_enabled and kwargs.get("hp_link_fixture") is None:
            raise HpLinkValidationError("combined encounter capture requires an explicit HP-link fixture")
        return super().run_battle(initial_state, **kwargs)

    def _process_tick(self, context):
        if self.capture_enabled and self.capture is None:
            self.capture = EncounterCapture(context)
        super()._process_tick(context)
        if self.capture_enabled:
            self.capture.observe(context)

    def _build_result(self, context):
        result = super()._build_result(context)
        # This is test evidence only, deliberately outside the presentation packet.
        self.final_integrity = deepcopy({
            "rng": context.rng.getstate(),
            "actors": {cid: asdict(actor) for cid, actor in context.combatants_by_id.items()},
            "hp_link_state": context.hp_link_state.local_dump() if context.hp_link_state else None,
            "next_sequence": context.emitter.next_sequence,
        })
        if self.capture_enabled:
            if self.capture is None:
                raise HpLinkValidationError("capture requires a nonempty genuine encounter")
            self.capture.observe(context, terminal=True)
        return result


__all__ = ["ENCOUNTER_CONTRACT_VERSION", "VISUAL_POLICY_VERSION", "EncounterCaptureKernel",
           "EncounterCapture", "project_actions", "actor_views", "validate_encounter_contract"]
