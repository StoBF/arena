"""Regenerate and verify the supplied 1v1 impact demonstration from its snapshot.

Run from Server: python -m scripts.validate_combat_v2_impact_replay
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import run_battle


def main() -> None:
    artifact_dir = Path(__file__).resolve().parents[2] / "artifacts"
    replay_path = artifact_dir / "combat-v2-impact-replay.json"
    original = json.loads(replay_path.read_text(encoding="utf-8"))
    initial = InitialBattleState.model_validate(original["initial_state"])
    first, second = run_battle(initial), run_battle(initial)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.end_reason == "elimination"
    replay = first.model_dump(mode="json")
    replay["initial_state"] = initial.model_dump(mode="json")
    replay["initial_state_summary"] = replay["initial_state"]
    replay_path.write_text(json.dumps(replay, indent=2), encoding="utf-8")

    positions = {}
    reactions = []
    forced_moves = []
    by_variant = defaultdict(Counter)
    for event in replay["events"]:
        payload = event["payload"]
        actor = event["actor_combatant_id"]
        if event["event_type"] == "SPAWN":
            positions[actor] = {"x": event["position_x_cm"], "z": event["position_z_cm"]}
        if event["event_type"] == "MOVE":
            assert payload["from"] == positions[actor]
            positions[actor] = payload["to"]
            if payload.get("movement_reason") == "forced_knockback":
                assert payload["movement_intent"] == "forced"
                forced_moves.append(event)
        if event["event_type"] == "HIT_REACTION":
            assert positions[payload["target_id"]] == payload["to_position"]
            assert 0 <= payload["hit_stagger_ticks"] <= 6
            assert 0 <= payload["applied_knockback_cm"] <= payload["requested_knockback_cm"] <= 240
            reactions.append(payload)
            by_variant[payload["attack_variant"]][payload["reaction"]] += 1
    for final in replay["final_combatant_states"]:
        assert positions[final["combatant_id"]] == {"x": final["position_x_cm"], "z": final["position_z_cm"]}
    assert any(p["attack_variant"] == "jab" and p["hit_stagger_ticks"] == 0 for p in reactions)
    assert any(p["attack_variant"] == "hook" and p["applied_knockback_cm"] > 0 for p in reactions)
    assert any(p["attack_variant"] == "counter_punch" and p["hit_stagger_ticks"] > 0 for p in reactions)
    damage_ticks = [e["tick"] for e in replay["events"] if e["event_type"] == "DAMAGE"] + [first.total_ticks]
    metrics = {
        "battle_uuid": first.battle_uuid, "end_reason": first.end_reason,
        "winner_team": first.winner_team, "total_ticks": first.total_ticks,
        "events": first.total_events, "hit_reactions": len(reactions), "forced_moves": len(forced_moves),
        "reactions_by_variant": dict(by_variant),
        "max_stagger_ticks": max(p["hit_stagger_ticks"] for p in reactions),
        "max_requested_knockback_cm": max(p["requested_knockback_cm"] for p in reactions),
        "max_applied_knockback_cm": max(p["applied_knockback_cm"] for p in reactions),
        "max_damage_gap_ticks": max(b - a for a, b in zip(damage_ticks, damage_ticks[1:])),
        "event_sha256": hashlib.sha256(json.dumps(replay["events"], sort_keys=True).encode()).hexdigest(),
        "identical_reruns": True, "all_positions_match": True,
    }
    (artifact_dir / "combat-v2-impact-metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    sample = next(p for p in reactions if p["attack_variant"] == "counter_punch")
    (artifact_dir / "combat-v2-impact-sample.json").write_text(json.dumps(sample, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
