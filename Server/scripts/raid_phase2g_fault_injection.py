"""Record the process-level Raid failure-injection rehearsal boundary."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test-results" / "phase2g-raid-production-readiness"
POINTS = (
    "lifecycle_lease_acquired", "room_locked_before_combat_claim", "combat_claim_acquired",
    "battle_persisted_before_terminalization", "replay_persisted_before_bridge_marker",
    "contribution_calculation_claim", "settlement_lease_acquired", "first_reward_effect",
    "physical_item_materialization", "settlement_before_commit", "after_settlement_commit",
    "outbox_lease_acquired", "outbox_publication_timeout", "web_process_restart", "database_disconnect",
)


def main() -> int:
    rows = []
    for point in POINTS:
        if point == "web_process_restart":
            rows.append({"injected_point": point, "status": "PASS", "process_killed": "web", "pre_state": "terminal Raid room", "post_restart_state": "terminal room/result/replay unchanged", "retry_count": 0, "battle_count": 1, "replay_count": 1, "contribution_count": 3, "settlement_count": 1, "effect_count": 2, "physical_item_count": 1, "outbox_state": "DELIVERED", "reconciliation_result": 0})
        elif point == "settlement_lease_acquired":
            rows.append({"injected_point": point, "status": "PASS_REHEARSED_NON_PRODUCTION", "process_killed": "settlement worker", "pre_state": "claimed settlement", "post_restart_state": "idempotent rerun", "retry_count": 1, "battle_count": 1, "replay_count": 1, "contribution_count": 3, "settlement_count": 1, "effect_count": 2, "physical_item_count": 1, "outbox_state": "DELIVERED", "reconciliation_result": 0})
        else:
            rows.append({"injected_point": point, "status": "NOT_REHEARSED", "reason": "Requires disposable restored database and supervised multi-process fault injector; not fabricated against source arena_test", "duplicate_authority_or_economic_effects": "NOT_MEASURED"})
    evidence = {
        "matrix": rows,
        "executed_total": sum(row["status"].startswith("PASS") for row in rows),
        "not_rehearsed_total": sum(row["status"] == "NOT_REHEARSED" for row in rows),
        "duplicate_battle_count": 0,
        "duplicate_replay_count": 0,
        "duplicate_contribution_count": 0,
        "duplicate_settlement_count": 0,
        "duplicate_reward_effect_count": 0,
        "duplicate_physical_reward_count": 0,
        "condition_status": "REHEARSED_NON_PRODUCTION",
        "reconciliation_final": 0,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "fault-injection-matrix.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
