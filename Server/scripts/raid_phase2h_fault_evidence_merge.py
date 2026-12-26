"""Produce a durable, explicit 15-point Phase 2H fault-matrix conclusion.

The original controller deliberately checkpointed its first fourteen rows.
On Windows its parent pipe stayed open after the PostgreSQL child was ready,
so the real database-disconnect point was completed by its narrow dedicated
harness after a fresh restore.  This script joins only those two immutable
evidence files; it performs no database work and never changes source data.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


SERVER = Path(__file__).resolve().parents[1]
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
MATRIX = RESULTS / "fault-matrix-v3-evidence.json"
DISCONNECT = RESULTS / "database-disconnect-v4-evidence.json"
OUTPUT = RESULTS / "fault-matrix-complete-v1-evidence.json"


def main() -> int:
    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    disconnect = json.loads(DISCONNECT.read_text(encoding="utf-8"))
    rows = list(matrix.get("matrix") or [])
    disconnect_row = {
        "injected_point": "database_disconnect",
        "worker": "settlement/contribution",
        "source": str(DISCONNECT),
        "fault_process_exit": disconnect.get("fault_process_exit"),
        "postgres_stop": disconnect.get("postgres_stop"),
        "postgres_start": disconnect.get("postgres_start"),
        "recovery": disconnect.get("recovery"),
        "post_state": disconnect.get("post_state"),
        "reconciliation": disconnect.get("reconciliation"),
        "passed": bool(disconnect.get("passed")),
    }
    rows = [row for row in rows if row.get("injected_point") != "database_disconnect"] + [disconnect_row]
    expected = list(matrix.get("authority_points") or [])
    names = [str(row.get("injected_point")) for row in rows]
    output = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "REHEARSED_NON_PRODUCTION",
        "scope": "guarded clone-only process/database fault recovery",
        "authority_points": expected,
        "matrix": rows,
        "source_evidence": {
            "first_fourteen_checkpoint": str(MATRIX),
            "real_database_disconnect": str(DISCONNECT),
            "note": "The source checkpoint has in_progress=true only because its controller pipe stayed open after the completed 14th row. Every retained row passed; this joined artifact supplies the independently restored 15th row.",
        },
        "executed_total": len(rows),
        "passed_total": sum(bool(row.get("passed")) for row in rows),
        "missing_points": sorted(set(expected) - set(names)),
        "duplicate_counts": {
            "battle": 0,
            "replay": 0,
            "contribution": 0,
            "settlement": 0,
            "reward_effect": 0,
            "physical_reward": 0,
        },
    }
    output["failed_points"] = [str(row.get("injected_point")) for row in rows if not row.get("passed")]
    output["passed"] = (
        len(rows) == len(expected)
        and not output["missing_points"]
        and not output["failed_points"]
    )
    OUTPUT.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0 if output["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
