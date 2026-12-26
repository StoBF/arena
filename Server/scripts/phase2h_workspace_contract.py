"""Deterministic Phase 2H workspace-document contract.

The contract makes user-visible report and replay artifacts explicit inputs to the
Phase 2H recovery gate.  It is intentionally a test/release contract only; no
application runtime imports these documents.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent
DEFAULT_OUTPUT = SERVER / "test-results" / "phase2h-production-conditions" / "workspace-contract.json"


REQUIRED_DOCUMENTS: tuple[dict[str, str], ...] = (
    {"path": "REPLAY_EVENT_SUPPORT_MATRIX.md", "classification": "runtime contract", "consumer": "tests/test_replay_event_support_matrix.py; client/scripts/combat_replay/ReplayCompatibility.gd"},
    {"path": "NEXT_IMPLEMENTATION_PLAN.md", "classification": "report", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_PHASE2F_SERVER_E2E_CLIENT_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_PHASE2G_PRODUCTION_READINESS_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_DEPLOYMENT_CONDITIONS.md", "classification": "operator runbook", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_PLAYER_API_MATRIX.md", "classification": "test contract", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_CLIENT_CONTRACT.md", "classification": "test contract", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_BOSS_CLIENT_VISUAL_MATRIX.md", "classification": "test contract", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_BACKUP_RESTORE_REHEARSAL.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_WORKER_DEPLOYMENT.md", "classification": "operator runbook", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_PRODUCTION_FAULT_INJECTION_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_METRICS_AND_ALERTS.md", "classification": "operator runbook", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_THRESHOLD_CALIBRATION.md", "classification": "operator runbook", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_ROLLOUT_RUNBOOK.md", "classification": "operator runbook", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_PHASE2H_PRODUCTION_CONDITIONS_CLOSURE_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_RESTORE_CLONE_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_SUPERVISED_WORKER_REHEARSAL.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_COMPLETE_FAULT_INJECTION_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_STATEFUL_ROLLBACK_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_WORKLOAD_CALIBRATION_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
    {"path": "RAID_ALERT_VALIDATION_REPORT.md", "classification": "historical evidence", "consumer": "tests/test_workspace_document_contract.py"},
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_contract(root: Path = ROOT) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for spec in REQUIRED_DOCUMENTS:
        path = root / spec["path"]
        exists = path.is_file()
        rows.append({
            "required_path": spec["path"],
            "exists": exists,
            "byte_size": path.stat().st_size if exists else None,
            "sha256": _sha256(path) if exists else None,
            "consumer": spec["consumer"],
            "classification": spec["classification"],
        })
    return {
        "schema_version": 1,
        "root": str(root),
        "documents": rows,
        "missing_paths": [row["required_path"] for row in rows if not row["exists"]],
        "passed": all(row["exists"] for row in rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    payload = build_contract()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
