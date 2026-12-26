"""Regenerate deterministic, unscripted active-defense replays. Run from Server."""
import json
from collections import Counter
from pathlib import Path

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import run_battle


def main():
    out = Path(__file__).resolve().parents[2] / "artifacts"
    base = json.loads((out / "combat-v2-knockdown-replay.json").read_text())["initial_state"]
    cases = [
        ("ai", "active-defense-duel", "active-defense-seed", 1000, 0, (25, 13), (12, 15)),
        ("pressure", "active-defense-pressure", "defense-pressure-5", 1000, 0, (35, 25), (6, 9)),
        ("posture", "active-defense-posture", "defense-posture-0", 400, 35, (35, 35), (6, 8)),
        ("jab", "active-defense-jab", "defense-jab-1", 400, 35, (10, 10), (1, 10)),
    ]
    metrics, all_events = {}, []
    for name, uuid, seed, hp, defense, powers, intervals in cases:
        raw = json.loads(json.dumps(base))
        raw.update(battle_uuid=uuid, seed_fingerprint=seed)
        for i, actor in enumerate(raw["participants"]):
            actor.update(max_hp=hp, starting_hp=hp, health_base=hp, agility_base=30, vision_base=30,
                         primary_role="SUPPORT" if name == "jab" and i == 0 else "TANK",
                         attack_power=powers[i], basic_attack_interval_ticks=intervals[i], defense_base=defense)
        state = InitialBattleState.model_validate(raw)
        first = run_battle(state, max_ticks=1200)
        second = run_battle(state, max_ticks=1200)
        assert first.model_dump(mode="json") == second.model_dump(mode="json")
        data = first.model_dump(mode="json")
        data["initial_state"] = raw
        (out / f"combat-v2-defense-{name}-replay.json").write_text(json.dumps(data, indent=2))
        events = data["events"]
        all_events.extend(events)
        counts = Counter(e["event_type"] for e in events)
        breaks = [e for e in events if e["event_type"] == "GUARD_BREAK"]
        continued = all(any(e["event_type"] == "ATTACK" and e["tick"] > b["tick"]
                            and e["actor_combatant_id"] == b["payload"]["target_id"] for e in events) for b in breaks)
        metrics[name] = {"ticks": first.total_ticks, "end_reason": first.end_reason,
                         "deterministic": True, "event_counts": dict(counts),
                         "broken_guard_actor_attacks_again": continued if breaks else None,
                         "residual_block_knockbacks": sum(e["event_type"] == "HIT_REACTION"
                            and bool(e["payload"].get("defense_modifiers"))
                            and e["payload"]["applied_knockback_cm"] > 0 for e in events)}
        print(name, metrics[name], flush=True)
    coverage = {
        "jab_into_guard": any(e["event_type"] == "BLOCK" and e["payload"]["attack_variant"] == "jab" for e in all_events),
        "hook_into_guard": any(e["event_type"] == "BLOCK" and e["payload"]["attack_variant"] == "hook" for e in all_events),
        "perfect_block": any(e["event_type"] == "PERFECT_BLOCK" for e in all_events),
        "posture_break": any(e["event_type"] == "GUARD_BREAK" and e["payload"]["reason"] == "posture_depleted" for e in all_events),
        "counter_after_perfect": any(e["event_type"] == "COUNTER_ATTACK" and e["payload"].get("counter_trigger_reason") == "perfect_block" for e in all_events),
        "residual_knockback": sum(m["residual_block_knockbacks"] for m in metrics.values()) > 0,
        "continued_combat": all(m["broken_guard_actor_attacks_again"] is not False for m in metrics.values()),
    }
    assert all(coverage.values()), coverage
    metrics["coverage"] = coverage
    (out / "combat-v2-defense-metrics.json").write_text(json.dumps(metrics, indent=2))
    for kind in ("BLOCK", "PERFECT_BLOCK", "GUARD_BREAK"):
        sample = next(e for e in all_events if e["event_type"] == kind
                      and (kind != "GUARD_BREAK" or e["payload"]["reason"] == "posture_depleted"))
        (out / f"combat-v2-defense-sample-{kind.lower()}.json").write_text(json.dumps(sample, indent=2))


if __name__ == "__main__":
    main()
