"""Focused contract tests for the explicit replay version model."""

from __future__ import annotations

import json
from pathlib import Path

from app.services.combat_v2.replay_versioning import (
    CURRENT_ARENA_SCHEMA_VERSION,
    CURRENT_CHECKPOINT_SCHEMA_VERSION,
    CURRENT_EVENT_SCHEMA_VERSION,
    CURRENT_REPLAY_SCHEMA_VERSION,
    ReplayCompatibilityCode,
    evaluate_manifest_compatibility,
    validate_event_payload,
)


FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "test-results" / "phase3-replay-versioning"


def _manifest(**updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "replay_schema_version": CURRENT_REPLAY_SCHEMA_VERSION,
        "event_schema_version": CURRENT_EVENT_SCHEMA_VERSION,
        "checkpoint_schema_version": CURRENT_CHECKPOINT_SCHEMA_VERSION,
        "engine_version": "combat-v2",
        "arena_schema_version": CURRENT_ARENA_SCHEMA_VERSION,
    }
    value.update(updates)
    return value


def test_current_manifest_is_accepted() -> None:
    assert evaluate_manifest_compatibility(_manifest()).ok


def test_future_replay_schema_is_rejected() -> None:
    result = evaluate_manifest_compatibility(_manifest(replay_schema_version=99))
    assert result.code is ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED


def test_future_event_schema_is_rejected() -> None:
    result = evaluate_manifest_compatibility(_manifest(event_schema_version=99))
    assert result.code is ReplayCompatibilityCode.EVENT_SCHEMA_UNSUPPORTED


def test_legacy_zero_is_not_treated_as_current() -> None:
    result = evaluate_manifest_compatibility(_manifest(replay_schema_version=0), allow_legacy=True)
    assert result.code is ReplayCompatibilityCode.LEGACY_REPLAY_UNSUPPORTED


def test_missing_version_is_explicitly_reported() -> None:
    payload = _manifest()
    del payload["checkpoint_schema_version"]
    result = evaluate_manifest_compatibility(payload)
    assert result.code is ReplayCompatibilityCode.VERSION_MISSING


def test_engine_difference_is_diagnostic_only() -> None:
    result = evaluate_manifest_compatibility(_manifest(engine_version="combat-v2-build-old"))
    assert result.ok and result.diagnostic_warning


def test_critical_payload_minimum_is_enforced() -> None:
    result = validate_event_payload("DAMAGE", {"target_id": "b0"})
    assert result.code is ReplayCompatibilityCode.MALFORMED_EVENT_PAYLOAD
    assert validate_event_payload("DAMAGE", {"target_id": "b0", "remaining_hp": 4}).ok


def test_non_critical_payload_is_safe_noop() -> None:
    assert validate_event_payload("EFFECTIVE_COMBAT_STATS", {}).ok


def test_fixture_matrix_contains_fourteen_sanitized_cases() -> None:
    fixtures = [
        path for path in FIXTURE_ROOT.glob("*.json")
        if path.name != "fixture-index.json"
    ]
    assert len(fixtures) == 14
    assert all("password" not in path.read_text(encoding="utf-8").lower() for path in fixtures)
    assert all(json.loads(path.read_text(encoding="utf-8")) for path in fixtures)

