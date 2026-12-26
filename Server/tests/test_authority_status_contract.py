"""Focused control-plane/status contract tests for Combat V2 authority."""

from __future__ import annotations

import asyncio
import pytest

from app.core.config import settings
from app.routers.health import healthz
from app.routers.server import server_status
from app.routers.battle_room import _missing_replay_manifest_detail
from app.routers.battle_room import _authority_result_metadata
from app.schemas.authority_outcome import validate_authority_outcome_metadata
from app.services.combat_v2.authority_mode import (
    AuthorityReasonCode,
    CombatV2AuthorityMode,
    resolve_combat_v2_authority_decision,
)


class _HealthyDb:
    async def execute(self, *_args, **_kwargs):
        return object()


def test_status_schema_contains_canonical_authority_fields():
    payload = asyncio.run(server_status())
    authority = payload.combat_v2

    assert authority.requested_mode
    assert authority.effective_default_mode in {item.value for item in CombatV2AuthorityMode}
    assert authority.configuration_reason
    assert authority.allowlist_entry_count >= 0
    assert not hasattr(authority, "allowlist")


def test_status_resolver_fails_closed_for_invalid_configuration(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "not-a-mode")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "1,wat")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    decision = resolve_combat_v2_authority_decision()
    assert decision.effective_mode is CombatV2AuthorityMode.DISABLED
    assert decision.configuration_valid is False
    assert decision.reason_code is AuthorityReasonCode.AUTHORITY_INVALID_CONFIGURATION


def test_health_reports_degraded_for_invalid_authority_configuration(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "not-a-mode")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")

    payload = asyncio.run(healthz(_HealthyDb()))
    assert payload["status"] == "degraded"
    assert payload["combat_v2"]["configuration_valid"] is False
    assert payload["combat_v2"]["effective_default_mode"] == "disabled"


def test_replay_unavailable_detail_uses_client_safe_codes():
    class _Room:
        id = 11
        status = type("Status", (), {"value": "completed"})()

    full = _missing_replay_manifest_detail(
        _Room(),
        effective_mode=CombatV2AuthorityMode.FULL_AUTHORITY,
        combat_v2_battle=None,
    )
    disabled = _missing_replay_manifest_detail(
        _Room(),
        effective_mode=CombatV2AuthorityMode.DISABLED,
        combat_v2_battle=None,
    )

    assert full["client_code"] == "COMBAT_V2_AUTHORITY_FAILED"
    assert disabled["client_code"] == "REPLAY_NOT_GENERATED"


def test_authority_outcome_json_boundary_requires_operational_identity():
    decision = resolve_combat_v2_authority_decision(
        configured_mode="full_authority",
        require_allowlist_for_authority=False,
        environment="testing",
    )
    metadata = _authority_result_metadata(
        decision,
        actual_engine="combat-v2",
        replay_state="completed",
        battle_uuid="battle-boundary-1",
    )
    assert metadata["requested_mode"] == "full_authority"
    assert metadata["actual_engine"] == "combat-v2"
    assert metadata["compatibility_result_count"] == 1
    with pytest.raises(Exception):
        validate_authority_outcome_metadata({"requested_mode": "full_authority"})
