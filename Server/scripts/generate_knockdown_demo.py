"""Run from Server with PYTHONPATH=. to regenerate the knockdown demo."""
import json
from collections import Counter
from pathlib import Path
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import run_battle

out = Path(__file__).resolve().parents[2] / "artifacts"
raw = json.loads((out / "combat-v2-impact-replay.json").read_text())["initial_state"]
raw.update(battle_uuid="knockdown-real-duel", seed_fingerprint="knockdown-real-duel-seed")
for i, actor in enumerate(raw["participants"]):
    actor.update(max_hp=600, starting_hp=600, health_base=600, attack_power=20 if i == 0 else 13,
                 spawn_x_cm=2200 if i == 0 else 2300, spawn_z_cm=-1200,
                 move_speed_cm_per_tick=60)
state = InitialBattleState.model_validate(raw)
first = run_battle(state, max_ticks=1200)
second = run_battle(state, max_ticks=1200)
assert [e.model_dump(mode="json") for e in first.events] == [e.model_dump(mode="json") for e in second.events]
data = first.model_dump(mode="json")
data["initial_state"] = state.model_dump(mode="json")
(out / "combat-v2-knockdown-replay.json").write_text(json.dumps(data, indent=2))
counts = Counter(e["event_type"] for e in data["events"])
reactions = Counter(e["payload"]["reaction"] for e in data["events"] if e["event_type"] == "HIT_REACTION")
recovered = [e for e in data["events"] if e["event_type"] == "GET_UP_COMPLETE"]
continued = any(e["event_type"] == "ATTACK_START" and e["actor_combatant_id"] == r["payload"]["target_id"] and e["tick"] > r["tick"] for r in recovered for e in data["events"])
metrics = dict(total_ticks=first.total_ticks, end_reason=first.end_reason, event_counts=dict(counts), reactions=dict(reactions), deterministic=True, recovered_actor_attacked_again=continued)
(out / "combat-v2-knockdown-metrics.json").write_text(json.dumps(metrics, indent=2))
for kind in ["KNOCKDOWN", "GET_UP_COMPLETE", "WALL_IMPACT"]:
    sample = next((e for e in data["events"] if e["event_type"] == kind), None)
    (out / ("combat-v2-knockdown-sample-" + kind.lower() + ".json")).write_text(json.dumps(sample, indent=2))
print(json.dumps(metrics, indent=2))
assert counts["KNOCKDOWN"] and counts["GET_UP_COMPLETE"] and continued
assert reactions["flinch"] and reactions["stagger"] and reactions["stagger_knockback"]
