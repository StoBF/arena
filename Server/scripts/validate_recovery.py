"""Unscripted AI replays and recovery invariants. Run from Server, PYTHONPATH=."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from scripts.audit_defense_matrix import CASES, fixture

OUT = Path(__file__).resolve().parents[2] / "artifacts" / "recovery-validation"


class CheckedKernel(CombatV2SimulationKernel):
    def __init__(self):
        super().__init__(max_ticks=1800)
        self.violations = []

    def _process_tick(self, context):
        before = len(context.events)
        deadlines = {cid: a.attack_recovery_until_tick for cid, a in context.combatants_by_id.items()}
        super()._process_tick(context)
        for event in context.events[before:]:
            cid, kind, p = event.actor_combatant_id, event.event_type.value, event.payload
            action = kind in {"ATTACK_START", "GUARD_ENTER", "CAST_START", "SKILL_CAST_START", "COUNTER_WINDOW_OPEN"} or (kind == "STAMINA_SPENT" and p.get("reason") == "dodge_attempt")
            if action and event.tick < deadlines.get(cid, 0):
                self.violations.append({"tick": event.tick, "actor": cid, "action": kind, "deadline": deadlines[cid]})
            if kind == "ATTACK_START":
                deadlines[cid] = p.get("recovery_until_tick", event.tick + p.get("recovery_ticks", 0))


def metrics(data):
    rows = data["decision_trace"]["rows"]
    decisions = [r for r in rows if r.get("reason") == "recovery_response"]
    opportunities = {}
    for row in decisions:
        p = row["raw_payload"]
        if p["punish_window_available"]:
            opportunities[(row["actor"], row["target"], p["target_recovery_until_tick"])] = row
    resolved = [r for r in rows if r.get("reason") == "punish_resolved"]
    attempts = [r for r in decisions if r["raw_payload"]["punish_window_available"] and r["raw_payload"]["chosen_action"] == "punish_attack"]
    by_variant = defaultdict(Counter)
    for row in opportunities.values(): by_variant[row["raw_payload"]["target_attack_variant"]]["opportunities"] += 1
    for row in attempts: by_variant[row["raw_payload"]["target_attack_variant"]]["attempts"] += 1
    for row in resolved:
        p = row["raw_payload"]
        by_variant[p["target_attack_variant"]]["successes"] += int(p["punish_success"])
    for counts in by_variant.values(): counts["rate"] = counts["attempts"] / max(1, counts["opportunities"])
    events = data["events"]
    coverage = {}
    def later_attack(tick): return any(e["event_type"] == "ATTACK" and e["tick"] > tick for e in events)
    def mark(name, tick):
        if later_attack(tick): coverage.setdefault(name, tick)
    for e in events:
        p, tick = e["payload"], e["tick"]
        if e["event_type"] == "ATTACK" and p.get("attack_variant") == "jab" and p.get("outcome") == "miss" and p.get("recovery_ticks") == 2:
            mark("jab_miss_short_recovery", tick)
        if e["event_type"] == "COUNTER_ATTACK" and p.get("counter_trigger_reason") == "perfect_block": mark("perfect_block_existing_counter", tick)
        if e["event_type"] == "GUARD_BREAK":
            attack = next((x for x in events if x["event_type"] == "ATTACK" and x["tick"] == tick and x["actor_combatant_id"] == e["actor_combatant_id"]), None)
            if attack and attack["payload"].get("recovery_until_tick", 0) > tick: mark("guard_break_attacker_recovery", tick)
        if e["event_type"] == "BLOCK" and p.get("attack_variant") == "heavy":
            if any(x["event_type"] == "ATTACK_START" and x["actor_combatant_id"] == p["target_id"] and tick < x["tick"] <= tick + 6 for x in events):
                mark("heavy_block_defender_action", tick)
    for row in attempts:
        p = row["raw_payload"]
        if p["target_attack_variant"] == "hook" and p["target_attack_outcome"] == "dodge": mark("hook_dodge_punish_attempt", row["tick"])
    for row in decisions:
        if row["raw_payload"].get("punish_rejected_reason") == "tactical_preference": mark("deliberately_declined_legal_punish", row["tick"])
    return dict(ticks=data["total_ticks"], end_reason=data["end_reason"], punish_opportunities=len(opportunities),
        punish_attempts=len(attempts), punish_successes=sum(r["raw_payload"]["punish_success"] for r in resolved),
        damage_following_punish_windows=sum(r["raw_payload"]["punish_damage"] for r in resolved),
        by_variant=dict(by_variant), coverage=coverage), decisions, resolved


def main():
    OUT.mkdir(exist_ok=True)
    cases = [(case, fixture(case, "defense-audit-000")) for case in CASES]
    for name in ("ai", "pressure", "posture", "jab"):
        raw = json.loads((OUT.parent / f"combat-v2-defense-{name}-replay.json").read_text())["initial_state"]
        cases.append((f"demo-{name}", InitialBattleState.model_validate(raw)))
    results = []
    for name, state in cases:
        first, second = CheckedKernel(), CheckedKernel()
        a = first.run_battle(state, enable_decision_trace=True)
        b = second.run_battle(state, enable_decision_trace=True)
        assert a.model_dump(mode="json", exclude={"decision_trace"}) == b.model_dump(mode="json", exclude={"decision_trace"})
        assert a.decision_trace.to_dict() == b.decision_trace.to_dict()
        assert first.violations == second.violations == [], first.violations
        data = a.model_dump(mode="json", exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"), decision_trace=a.decision_trace.to_dict())
        (OUT / f"{name}-replay.json").write_text(json.dumps(data, indent=2))
        result, decisions, resolved = metrics(data)
        result.update(case=name, deterministic=True, recovery_violations=0, guard_entry_during_recovery_violations=0)
        results.append(result)
        (OUT / "metrics.json").write_text(json.dumps(results, indent=2))
        for label, sample in [("success", next((r for r in resolved if r["raw_payload"]["punish_success"]), None)),
                              ("declined", next((r for r in decisions if r["raw_payload"]["punish_rejected_reason"] == "tactical_preference"), None))]:
            if sample and not (OUT / f"trace-{label}.json").exists():
                (OUT / f"trace-{label}.json").write_text(json.dumps({"replay": name, **sample}, indent=2))
        print(json.dumps(result), flush=True)


if __name__ == "__main__": main()
