"""Run the Phase 2G Godot contract gates and retain each native console log."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GODOT = ROOT / ".codex-tools" / "godot-4.5-stable" / "Godot_v4.5-stable_win64_console.exe"
CLIENT = ROOT / "client"
OUTPUT = ROOT / "Server" / "test-results" / "phase2g-raid-production-readiness"

GATES = (
    ("raid_ui_contract", "script", "res://tests/test_raid_client_contract.gd", "[RaidClientContract] PASS"),
    ("raid_ui_projection", "scene", "res://tests/presentation/phase2f_raid_ui_projection_driver.tscn", "[RaidUIProjection] PASS"),
    ("warehouse", "script", "res://tests/test_warehouse_ownership_contract.gd", "[WarehouseOwnershipContract] PASS"),
    ("auth", "script", "res://tests/test_auth_contract.gd", "[AuthContractTest] All canonical Godot auth checks passed."),
    ("auction", "script", "res://tests/test_auction_settlement_contract.gd", "[AuctionSettlementContract] PASS"),
    ("crafting", "script", "res://tests/test_crafting_completion_contract.gd", "[CraftingCompletionContract] PASS"),
    ("replay", "script", "res://tests/combat_replay/test_arena_replay_contract.gd", "[ArenaReplayContract] PASS"),
    ("replay_compatibility", "script", "res://tests/combat_replay/test_replay_compatibility.gd", "[ReplayCompatibility] PASS"),
    ("replay_launch", "script", "res://tests/combat_replay/test_replay_launch_resolver.gd", "[CombatReplayLaunchResolverTest] All tests passed."),
)


def main() -> int:
    if not GODOT.is_file():
        raise SystemExit(f"Godot 4.5 console executable is unavailable: {GODOT}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, mode, target, marker in GATES:
        command = [str(GODOT), "--headless", "--path", str(CLIENT), f"--{mode}", target]
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        log = OUTPUT / f"godot-{name}.txt"
        log.write_text(completed.stdout, encoding="utf-8")
        passed = completed.returncode == 0 and marker in completed.stdout
        rows.append({
            "test": name,
            "command": command,
            "exit_code": completed.returncode,
            "required_marker": marker,
            "marker_present": marker in completed.stdout,
            "status": "PASS" if passed else "FAIL",
            "log": str(log),
            "tail": "\n".join(completed.stdout.splitlines()[-5:]),
        })
    result = {
        "godot": str(GODOT),
        "godot_version": subprocess.run([str(GODOT), "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30).stdout.strip(),
        "gates": rows,
        "passed": sum(row["status"] == "PASS" for row in rows),
        "total": len(rows),
    }
    result["all_passed"] = result["passed"] == result["total"]
    destination = OUTPUT / "godot-final-gates.json"
    destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
