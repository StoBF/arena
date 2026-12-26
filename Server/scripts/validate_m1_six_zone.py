"""M1 reproducible natural cohort, v1 frozen tapes, v2 goldens and real Godot runs."""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/m1-six-zone-foundation"

def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def write(name, data):
    (OUT / name).write_text(json.dumps(data, indent=2), encoding="utf-8")

def generate():
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.anatomy_policy import healthy_state, ZONES
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.routers.combat_replays import _serialize_event
    kernel = CombatV2SimulationKernel(max_ticks=1800)
    service = CombatV2SimulationPersistenceService(None)
    tapes = OUT / "replays"; tapes.mkdir(exist_ok=True)
    legacy = []
    for path in sorted((ROOT / "artifacts/replay-compatibility-fix/replays").glob("*.json")):
        old = json.loads(path.read_text())
        state = InitialBattleState.model_validate(old["initial_state"])
        fresh = kernel.run_battle(state, enable_decision_trace=False).model_dump(mode="json", exclude={"decision_trace"})
        fresh["initial_state"] = old["initial_state"]
        assert digest(fresh) == digest(old), path.name
        legacy.append(dict(name=path.name, sha256=digest(old), events=len(old["events"])))
        print("v1 identical", path.name, flush=True)
    write("v1-reruns.json", legacy)
    prior = ROOT / "artifacts/trauma-distribution-audit"
    # Every tenth frozen case: all archetype/profile/armor cells, first seed of each.
    cohort = [c for c in json.loads((prior / "plan.json").read_text()) if c["index"] % 10 == 0]
    cohort += json.loads((prior / "critical-admission-plan.json").read_text())
    natural_count = len(cohort)
    for case in deepcopy(cohort[:2]):
        case["name"] += "-bilateral-severe"
        case["bilateral"] = True
        cohort.append(case)
    write("cohort-plan.json", [dict(name=c["name"], index=c["index"], bilateral=c.get("bilateral", False)) for c in cohort])
    rows = []
    for case in cohort:
        raw = deepcopy(case["initial_state"])
        for key in ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version"):
            raw[key] = 2
        raw["zone_order"] = list(ZONES)
        for participant in raw["participants"]:
            participant.update(healthy_state())
            if case.get("bilateral"):
                participant["injuries"] = {z: "SEVERE" for z in ZONES if "LEG" in z}
                participant["zone_trauma"].update({z: 85 for z in participant["injuries"]})
        # New anatomy is a new immutable snapshot identity; never rewrite the old checksum.
        raw["snapshot_checksum"] = "sha256:" + digest(raw["participants"])
        state = InitialBattleState.model_validate(raw)
        result = kernel.run_battle(state, enable_decision_trace=False)
        data = result.model_dump(mode="json", exclude={"decision_trace"})
        assert result.end_reason == "elimination", (case["name"], result.end_reason)
        repeated = case["index"] % 100 == 0 or "-critical-" in case["name"] or case.get("bilateral")
        if repeated:
            repeat = kernel.run_battle(state, enable_decision_trace=False).model_dump(mode="json", exclude={"decision_trace"})
            assert repeat == data, case["name"]
        # Exercise the API's real event serialization, not just Pydantic JSON.
        for event in data["events"]:
            row = SimpleNamespace(**event, event_schema_version=event["schema_version"], payload_json=event["payload"],
                target_ids_json=event["target_ids"], presentation_hints_json=event["presentation_hints"], cinematic_tags_json=event["cinematic_tags"])
            assert _serialize_event(state.battle_uuid, row) == event
        checkpoints = service._build_checkpoints(initial_state=state, simulation_result=result)
        manifest = service._build_completed_manifest(prepared_manifest=CombatV2RoomBridge(None)._build_prepared_manifest(state), simulation_result=result, checkpoints=checkpoints)
        data.update(initial_state=state.model_dump(mode="json"), manifest=manifest.model_dump(mode="json"), checkpoints=[c.model_dump(mode="json") for c in checkpoints])
        counts = Counter(e["event_type"] for e in data["events"])
        trauma = Counter(e["payload"]["hit_zone"] for e in data["events"] if e["event_type"] == "TRAUMA_CHANGED")
        injuries = Counter(e["payload"]["hit_zone"]+":"+e["payload"]["new_severity"] for e in data["events"] if e["event_type"] in ("INJURY_APPLIED", "INJURY_WORSENED"))
        critical = sum(bool(e["payload"].get("critical")) for e in data["events"] if e["event_type"] == "TRAUMA_CHANGED")
        row = dict(name=case["name"], sha256=digest(data), ticks=result.total_ticks, end_reason=result.end_reason,
                   repeated=bool(repeated), bilateral=case.get("bilateral", False), event_counts=counts, trauma_zones=trauma,
                   injury_transitions=injuries, critical_trauma=critical)
        rows.append(row)
        # Persist all explicit v2 goldens for later replay and hash comparison.
        (tapes / (case["name"] + ".json")).write_text(json.dumps(data), encoding="utf-8")
        write("natural.json", dict(natural_cases=natural_count, cases=rows))
        print("v2", case["name"], result.total_ticks, "critical", critical, flush=True)


def measure():
    from app.services.combat_v2.anatomy_policy import ZONES, SEVERITIES
    data = json.loads((OUT / "natural.json").read_text())
    assert len(data["cases"]) == 106, "Cohort generation is not complete"
    ordinary = [c for c in data["cases"] if not c["bilateral"] and "-critical-" not in c["name"]]
    groups = {"v1": dict(zones={}, participants=0), "v2": dict(zones={}, participants=0)}
    for group, zones in (("v1", ["HEAD", "TORSO", "ARMS", "LEGS"]), ("v2", ZONES)):
        groups[group]["zones"] = {z: dict(contacts=0, final_trauma=0.0, injured=0, MINOR=0, MODERATE=0, SEVERE=0) for z in zones}
    max_gap = 0; chain_violations = []; counter_count = 0
    for row in ordinary:
        old = json.loads((ROOT / "artifacts/trauma-distribution-audit/cases" / (row["name"]+".json")).read_text())
        new = json.loads((OUT / "replays" / (row["name"]+".json")).read_text())
        for states in old["zones"].values():
            groups["v1"]["participants"] += 1
            for zone, state in states.items():
                metric = groups["v1"]["zones"][zone]
                metric["contacts"] += state["positive_contacts"]
                metric["final_trauma"] += state["final_trauma"]
                if state["final_injury"]:
                    metric["injured"] += 1; metric[state["final_injury"]] += 1
        for actor in new["final_combatant_states"]:
            groups["v2"]["participants"] += 1
            for zone in ZONES:
                metric = groups["v2"]["zones"][zone]
                metric["final_trauma"] += actor["zone_trauma"][zone]
                severity = actor["injuries"].get(zone)
                if severity:
                    metric["injured"] += 1; metric[severity] += 1
        damage_ticks = [0]
        for event in new["events"]:
            payload = event["payload"]
            if event["event_type"] == "TRAUMA_CHANGED":
                groups["v2"]["zones"][payload["hit_zone"]]["contacts"] += 1
            if event["event_type"] == "DAMAGE" and payload.get("damage", payload.get("final_damage", 0)) > 0:
                damage_ticks.append(event["tick"])
            if event["event_type"] == "COUNTER_ATTACK_START": counter_count += 1
            if event["event_type"] == "ATTACK_START" and payload.get("chain_depth", 1) > 2:
                chain_violations.append((row["name"],event["seq"]))
        damage_ticks.append(new["total_ticks"])
        max_gap = max(max_gap, max(b-a for a,b in zip(damage_ticks,damage_ticks[1:])))
    for group in groups.values():
        for metric in group["zones"].values():
            metric["final_trauma"] = round(metric["final_trauma"], 6)
            metric["injured_percent"] = round(100*metric["injured"]/group["participants"], 2)
    assert not chain_violations
    result = dict(matched_ordinary_fights=len(ordinary), groups=groups,
        critical_cases=4, critical_trauma=sum(c["critical_trauma"] for c in data["cases"]),
        bilateral_cases=2, deterministic_repeats=sum(c["repeated"] for c in data["cases"]),
        terminal_reasons=dict(Counter(c["end_reason"] for c in data["cases"])),
        min_ticks=min(c["ticks"] for c in data["cases"]), max_ticks=max(c["ticks"] for c in data["cases"]),
        max_global_damage_gap_ticks=max_gap, ordinary_counter_starts=counter_count, chain_depth_violations=chain_violations,
        interpretation="Matched initial fixtures, not matched end-to-end trajectories; family aggregation and independent injuries can change later decisions. Descriptive cohort, no tuning.")
    write("distribution.json",result)
    print(json.dumps(result,indent=2))


def godot(group="all"):
    executable = ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
    cases = json.loads((ROOT / "artifacts/m0-health-foundation/godot.json").read_text())
    natural = json.loads((OUT / "natural.json").read_text()) if (OUT / "natural.json").exists() else {"cases": []}
    modern = [dict(script="test_m1_six_zone_replay.gd", replay="m1-six-zone-foundation/replays/"+c["name"]+".json") for c in natural["cases"] if c["repeated"]]
    modern.append(dict(script="test_m1_anatomy_admission.gd", replay=None))
    if group == "raid":
        cases = [modern[-1]] + [dict(c, raid_columns=True) for c in modern if c["replay"] and ("critical-10" in c["replay"] or "s00-bilateral" in c["replay"])]
    else:
        cases = cases if group == "legacy" else modern if group == "modern" else cases + modern
    rows = []
    for i, case in enumerate(cases):
        env = dict(os.environ)
        env["M1_RAID_COLUMNS"] = "1" if case.get("raid_columns") else "0"
        if case["replay"]:
            env["ARENA_REPLAY_JSON"] = str(ROOT / "artifacts" / case["replay"])
        else:
            env.pop("ARENA_REPLAY_JSON", None)
        log = OUT / f"godot-{group}-{i:03}.log"
        with log.open("w", encoding="utf-8") as output:
            try:
                result = subprocess.run([str(executable), "--headless", "--path", str(ROOT / "client"), "--script", "res://tests/combat_replay/"+case["script"]],
                    env=env, stdout=output, stderr=subprocess.STDOUT, timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
                code = result.returncode
            except subprocess.TimeoutExpired:
                code = -1
        text = log.read_text(encoding="utf-8")
        passed = code == 0 and "SCRIPT ERROR" not in text and "] PASS" in text
        rows.append(dict(script=case["script"], replay=case["replay"], raid_columns=case.get("raid_columns", False), passed=passed, exit_code=code,
                         result=next((line for line in text.splitlines() if "] PASS" in line), "FAIL")))
        write(f"godot-{group}.json", rows)
        print(i, passed, case["script"], flush=True)
    assert all(r["passed"] for r in rows)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("mode", choices=["generate", "godot", "measure"])
    parser.add_argument("--group", choices=["legacy", "modern", "all", "raid"], default="all")
    args = parser.parse_args()
    godot(args.group) if args.mode == "godot" else measure() if args.mode == "measure" else generate()
