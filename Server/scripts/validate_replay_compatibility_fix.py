"""Regenerate frozen natural cases and exercise the real Godot contract/player."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from scripts.audit_trauma_distribution import ROOT, REPEATS, digest, source_hashes

OUT = ROOT / "artifacts/replay-compatibility-fix"
PRIOR = ROOT / "artifacts/trauma-distribution-audit"


def generate():
    directory = OUT / "replays"
    directory.mkdir(exist_ok=True)
    plan = [case for case in json.loads((PRIOR / "plan.json").read_text()) if case["index"] in REPEATS]
    plan += json.loads((PRIOR / "critical-admission-plan.json").read_text())
    rows, events, zones, severities, contacts = [], Counter(), Counter(), Counter(), Counter()
    for case in plan:
        state = InitialBattleState.model_validate(case["initial_state"])
        result = CombatV2SimulationKernel(max_ticks=1800).run_battle(state, enable_decision_trace=False)
        data = result.model_dump(mode="json", exclude={"decision_trace"})
        data["initial_state"] = case["initial_state"]
        critical = "-critical-" in case["name"]
        old = json.loads((PRIOR / ("critical-admission" if critical else "replays") / (case["name"] + ".json")).read_text())
        before, after = digest(old), digest(data)
        assert before == after, case["name"]
        (directory / (case["name"] + ".json")).write_text(json.dumps(data))
        for index, event in enumerate(data["events"]):
            kind, payload = event["event_type"], event["payload"]
            events[kind] += 1
            if kind == "TRAUMA_CHANGED":
                zones[payload["hit_zone"]] += 1
                contacts["critical_trauma"] += bool(payload.get("critical"))
            if kind in {"INJURY_APPLIED", "INJURY_WORSENED"}:
                severities[payload["severity"]] += 1
            if kind == "DAMAGE":
                contacts["normal_hit"] += payload.get("outcome") == "hit" and not payload.get("is_critical", False)
                contacts["continuation"] += payload.get("chain_depth", 0) > 1
                contacts["counter"] += payload.get("attack_type") == "counter"
                contacts["lethal"] += payload.get("remaining_hp", 1) <= 0
                if payload.get("remaining_hp", 1) <= 0:
                    for following in data["events"][index + 1:]:
                        if following["tick"] != event["tick"] or following["event_type"] in {"DAMAGE", "ATTACK", "ATTACK_START"}:
                            break
                        if following["event_type"] == "TRAUMA_CHANGED" and following["target_ids"] == event["target_ids"]:
                            contacts["lethal_with_trauma"] += 1
        row = dict(name=case["name"], critical=critical, before_sha256=before, after_sha256=after,
                   events=len(data["events"]), end_reason=data["end_reason"])
        rows.append(row)
        print("generated", case["name"], "identical", flush=True)
    summary = dict(cases=rows, event_counts=events, trauma_zones=zones, injury_severities=severities, contacts=contacts)
    (OUT / "natural.json").write_text(json.dumps(summary, indent=2))


def godot(*, resume=False):
    art = ROOT / "artifacts"
    prior = json.loads((PRIOR / "godot.json").read_text())
    cases = [(row["script"], art / row["replay"]) for row in prior]
    cases.append(("test_replay_compatibility.gd", None))
    for path in sorted((OUT / "replays").glob("*.json")):
        cases.append(("test_replay_contract_natural.gd", path))
        if "-critical-" in path.name:
            cases.append(("test_trauma_replay_console.gd", path))
            # This existing UI scenario specifically tests a severity upgrade.
            # Natural tapes without an upgrade use the general contract/UI test above.
            if any(event["event_type"] == "INJURY_WORSENED" for event in json.loads(path.read_text())["events"]):
                cases.append(("test_trauma_player_ui.gd", path))
    executable = ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
    rows = json.loads((OUT / "godot.json").read_text()) if resume else []
    for index, (script, replay) in enumerate(cases):
        if index < len(rows):
            assert rows[index]["script"] == script
            assert rows[index]["replay"] == (str(replay.relative_to(art)) if replay else None)
            continue
        log = OUT / f"godot-{index:02}.log"
        env = dict(os.environ)
        if replay: env["ARENA_REPLAY_JSON"] = str(replay)
        with log.open("w", encoding="utf-8") as output:
            process = subprocess.run([str(executable), "--headless", "--path", str(ROOT / "client"),
                                      "--script", "res://tests/combat_replay/" + script], env=env,
                                     stdout=output, stderr=subprocess.STDOUT, timeout=180,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        text = log.read_text(encoding="utf-8")
        assert process.returncode == 0 and "SCRIPT ERROR" not in text and "] PASS" in text, str(log)
        row = dict(script=script, replay=str(replay.relative_to(art)) if replay else None,
                   result=next(line for line in text.splitlines() if "] PASS" in line))
        rows.append(row)
        (OUT / "godot.json").write_text(json.dumps(rows, indent=2))
        print(index, row["result"], flush=True)


def serialize_natural():
    from app.routers.combat_replays import _serialize_event

    rows = []
    for path in sorted((OUT / "replays").glob("*.json")):
        data = json.loads(path.read_text())
        exported = []
        for event in data["events"]:
            row = SimpleNamespace(**event, event_schema_version=event["schema_version"],
                                  payload_json=event["payload"], target_ids_json=event["target_ids"],
                                  presentation_hints_json=event["presentation_hints"],
                                  cinematic_tags_json=event["cinematic_tags"])
            exported.append(_serialize_event(data["battle_uuid"], row))
        assert exported == data["events"], path.name
        rows.append(dict(replay=path.name, events=len(exported), sha256=digest(exported)))
    (OUT / "api-roundtrip.json").write_text(json.dumps(rows, indent=2))


def verify_sources():
    before = json.loads((OUT / "production-before.json").read_text())
    after = source_hashes()
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    assert {name.replace("\\", "/") for name in changed} == {
        "client/scripts/combat_replay/ReplayCompatibility.gd", "Server/app/routers/combat_replays.py"}
    (OUT / "production-after.json").write_text(json.dumps(after, indent=2))
    (OUT / "production-changes.json").write_text(json.dumps(changed, indent=2))


def main():
    OUT.mkdir(exist_ok=True)
    generate()
    serialize_natural()
    godot()
    verify_sources()


if __name__ == "__main__":
    main()
