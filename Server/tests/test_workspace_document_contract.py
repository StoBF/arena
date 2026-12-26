"""Fail fast when a Phase 2H workspace contract artifact is absent."""
from __future__ import annotations

from scripts.phase2h_workspace_contract import build_contract


def test_required_workspace_documents_exist_before_expensive_regression() -> None:
    contract = build_contract()
    assert contract["passed"], (
        "Required workspace contract artifacts are missing; restore them before "
        f"the complete PostgreSQL suite: {contract['missing_paths']}"
    )
    for row in contract["documents"]:
        assert row["byte_size"] and row["sha256"], row
