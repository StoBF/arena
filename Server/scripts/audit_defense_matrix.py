"""Unmodified-rules telemetry pass. Run from Server with PYTHONPATH=."""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2 import guard_runtime
from app.services.combat_v2.defense_telemetry import DefenseTelemetry
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_phase8d_liveness_matrix import _five_v_five

OUT = Path(__file__).resolve().parents[2] / "artifacts" / "recovery-audit"
CASES = ("fast_vs_fast", "fast_vs_heavy", "heavy_vs_heavy", "high_agility_defender",
         "high_stability_defender", "low_stamina_defender", "low_hp_defender", "counter_defender", "mixed_5v5")


class AuditedKernel(CombatV2SimulationKernel):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.telemetry = DefenseTelemetry()

    def _process_tick(self, context):
        before = len(context.events)
        guards = [cid for cid, a in context.combatants_by_id.items() if a.guard_active and a.hp > 0]
        alive = sum(a.hp > 0 for a in context.combatants_by_id.values())
        super()._process_tick(context)
        self.telemetry.observe_tick(context, guards, alive, context.events[before:])


def fixture(case, seed):
    if case == "mixed_5v5":
        return _five_v_five(seed, f"defense-audit-{case}-{seed}", "balanced_5v5")
    raw = json.loads((OUT.parent / "combat-v2-defense-ai-replay.json").read_text())["initial_state"]
    raw.update(battle_uuid=f"defense-audit-{case}-{seed}", seed_fingerprint=seed)
    for i, actor in enumerate(raw["participants"]):
        actor.update(max_hp=500, starting_hp=500, health_base=500, attack_power=15,
            agility_base=15, vision_base=15, primary_role="STRIKER", defense_base=10,
            basic_attack_interval_ticks=8, spawn_x_cm=-300 + 100 * i, spawn_z_cm=-1200)
    a, b = raw["participants"]
    if case in {"fast_vs_heavy", "heavy_vs_heavy"}:
        b.update(primary_role="VANGUARD", attack_power=30, agility_base=8, basic_attack_interval_ticks=13)
    if case == "heavy_vs_heavy": a.update(primary_role="VANGUARD", attack_power=30, agility_base=8, basic_attack_interval_ticks=13)
    if case == "high_agility_defender": b.update(agility_base=45, vision_base=30)
    if case == "high_stability_defender": b.update(defense_base=70, primary_role="VANGUARD", passive_modifiers={"impact_resistance_pct": 0.5})
    if case == "low_stamina_defender": b.update(stamina_base=40, starting_stamina=12)
    if case == "low_hp_defender": b.update(starting_hp=100)
    if case == "counter_defender": b.update(primary_role="VANGUARD", agility_base=35, vision_base=30, stamina_base=180, starting_stamina=180)
    return InitialBattleState.model_validate(raw)


def run(state):
    kernel = AuditedKernel(max_ticks=1800 if len(state.participants) > 2 else 1200)
    original = guard_runtime.resolve_defense
    def observe(**kwargs):
        kernel.telemetry.observe_resolution(**kwargs)
        return original(**kwargs)
    with patch.object(guard_runtime, "resolve_defense", observe):
        result = kernel.run_battle(state, enable_decision_trace=True)
    return result, kernel.telemetry


def main():
    OUT.mkdir(exist_ok=True)
    rows = []
    for case in CASES:
        for number in range(3):
            seed = f"defense-audit-{number:03}"
            state = fixture(case, seed)
            first, telemetry = run(state)
            second, repeated = run(state)
            assert first.model_dump(mode="json", exclude={"decision_trace"}) == second.model_dump(mode="json", exclude={"decision_trace"})
            assert first.decision_trace.to_dict() == second.decision_trace.to_dict()
            assert telemetry.result(first.total_ticks) == repeated.result(second.total_ticks)
            row = {"case": case, "seed": seed, "end_reason": first.end_reason,
                   "deterministic": True, **telemetry.result(first.total_ticks)}
            rows.append(row)
            data = first.model_dump(mode="json", exclude={"decision_trace"}); data["initial_state"] = state.model_dump(mode="json")
            data["decision_trace"] = first.decision_trace.to_dict()
            stem = f"{case}-{number}"
            (OUT / f"{stem}-replay.json").write_text(json.dumps(data, indent=2))
            (OUT / f"{stem}-ordering.json").write_text(json.dumps(telemetry.ordering, indent=2))
            (OUT / "matrix.json").write_text(json.dumps(rows, indent=2))
            print(case, number, "ticks", first.total_ticks, "block/perfect", row["normal_blocks"], row["perfect_blocks"], flush=True)
    files = [Path("app/services/combat_v2") / name for name in ("guard_runtime.py", "defense_config.py", "simulation_kernel.py", "damage_resolution.py")]
    (OUT / "baseline-code-hashes.json").write_text(json.dumps({str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, indent=2))


if __name__ == "__main__": main()
