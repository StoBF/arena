from __future__ import annotations

import json

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.replay_debug_export import (
    build_compact_replay_debug_trace,
    write_compact_replay_debug_trace,
)


def _event(
    *,
    seq: int,
    tick: int,
    event_type: CombatV2EventType,
    actor_id: str | None = None,
    target_ids: list[str] | None = None,
    payload: dict | None = None,
) -> BattleEvent:
    return BattleEvent(
        battle_uuid="debug-export-test",
        seq=seq,
        tick=tick,
        time_ms=tick * 100,
        phase="ENGAGEMENT",
        event_type=event_type,
        actor_combatant_id=actor_id,
        target_ids=list(target_ids or []),
        payload=dict(payload or {}),
    )


def _initial_state() -> dict:
    return {
        "participants": [
            {"combatant_id": "a0", "starting_hp": 100, "max_hp": 100},
            {"combatant_id": "b0", "starting_hp": 120, "max_hp": 120},
        ],
    }


def test_compact_replay_debug_trace_contains_requested_fields() -> None:
    trace = build_compact_replay_debug_trace(
        battle_uuid="debug-export-test",
        initial_state=_initial_state(),
        events=[
            _event(
                seq=0,
                tick=1,
                event_type=CombatV2EventType.MOVE,
                actor_id="a0",
                payload={
                    "movement_reason": "engage",
                    "distance_to_target_cm": 450,
                    "preferred_range_cm": 130,
                    "basic_attack_range_cm": 130,
                    "current_move_speed_cm_per_tick": 55,
                },
            ),
            _event(seq=1, tick=2, event_type=CombatV2EventType.ATTACK, actor_id="a0", target_ids=["b0"]),
            _event(
                seq=2,
                tick=2,
                event_type=CombatV2EventType.DAMAGE,
                actor_id="a0",
                target_ids=["b0"],
                payload={"target_id": "b0", "remaining_hp": 90},
            ),
            _event(
                seq=3,
                tick=20,
                event_type=CombatV2EventType.BATTLE_ENDED,
                payload={"winner_team": "a", "end_reason": "elimination"},
            ),
        ],
    )

    assert trace["winner_team"] == "a"
    assert trace["end_reason"] == "elimination"
    move = trace["rows"][0]
    assert move == {
        "tick": 1,
        "actor_id": "a0",
        "event_type": "MOVE",
        "movement_reason": "engage",
        "distance_to_target_cm": 450,
        "preferred_range_cm": 130,
        "basic_attack_range_cm": 130,
        "current_move_speed_cm_per_tick": 55,
    }
    attack = trace["rows"][1]
    assert attack["hp_by_combatant"] == {"a0": 100, "b0": 120}
    damage = trace["rows"][2]
    assert damage["hp_by_combatant"] == {"a0": 100, "b0": 90}


def test_compact_replay_debug_trace_writes_json(tmp_path) -> None:
    path = write_compact_replay_debug_trace(
        battle_uuid="debug-export-test",
        initial_state=_initial_state(),
        events=[
            _event(
                seq=0,
                tick=1,
                event_type=CombatV2EventType.BATTLE_ENDED,
                payload={"winner_team": "draw", "end_reason": "time_limit"},
            )
        ],
        output_path=tmp_path / "trace.json",
    )

    payload = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert path.endswith("trace.json")
    assert payload["debug_only"] is True
    assert payload["winner_team"] == "draw"
    assert payload["end_reason"] == "time_limit"
