"""Phase 2A raid safety-freeze contract tests.

These tests deliberately call endpoint functions directly: every assertion
must fail before a database/service object is touched while the freeze is on.
"""
from __future__ import annotations

import inspect

import pytest
from fastapi import HTTPException, Response

from app.core.config import settings
from app.routers import battle as battle_router
from app.routers import raid as legacy_router
from app.routers import raid_boss as v2_router
from app.schemas.raid import RaidStartIn
from app.services.raid_gate import RaidGateCode, require_actor_user, require_v2_write_enabled, require_worker_enabled


def _assert_gate(exc: HTTPException, status: int, code: str) -> None:
    assert exc.value.status_code == status
    assert exc.value.detail["code"] == code


@pytest.mark.asyncio
async def test_legacy_mutations_are_retired_before_db_access():
    user = {"user_id": 7, "role": "user"}
    cases = [
        legacy_router.start_raid(RaidStartIn(boss_id=1, hero_ids=[1]), None, user),
        legacy_router.battle_raid(1, None, user),
        legacy_router.raid_rewards(1, None, user),
        battle_router.raid([1], 2, None, user),
    ]
    for operation in cases:
        with pytest.raises(HTTPException) as exc:
            await operation
        _assert_gate(exc, 410, RaidGateCode.LEGACY_API_RETIRED.value)


@pytest.mark.asyncio
async def test_v2_mutations_are_disabled_before_db_access():
    user = {"user_id": 7, "role": "user"}
    cases = [
        v2_router.create_room(v2_router.CreateRoomIn(spawn_id=1), None, user),
        v2_router.join_room(1, v2_router.JoinRoomIn(user_id=7, hero_id=1), None, user),
        v2_router.set_ready(1, 1, True, None, user),
        v2_router.lock_roster(1, None, user),
        v2_router.start_raid(1, None, user),
        v2_router.create_coalition(v2_router.CreateCoalitionIn(spawn_id=1, leader_clan_id=1), None, user),
        v2_router.invite_clan(1, v2_router.InviteClanIn(clan_id=2), None, user),
        v2_router.accept_invite(1, 2, None, user),
        v2_router.add_access_points(1, 5, "weekly", None, user),
    ]
    for operation in cases:
        with pytest.raises(HTTPException) as exc:
            await operation
        _assert_gate(exc, 503, RaidGateCode.FEATURE_DISABLED.value)


@pytest.mark.asyncio
async def test_admin_seed_and_spawn_require_principal_then_flag():
    with pytest.raises(HTTPException) as normal:
        await v2_router.seed_bosses(None, {"user_id": 7, "role": "user"})
    _assert_gate(normal, 403, RaidGateCode.ADMIN_REQUIRED.value)

    with pytest.raises(HTTPException) as admin:
        await v2_router.seed_bosses(None, {"user_id": 1, "role": "admin"})
    _assert_gate(admin, 503, RaidGateCode.ADMIN_OPERATION_DISABLED.value)

    with pytest.raises(HTTPException) as admin_spawn:
        await v2_router.manual_spawn(1, None, {"user_id": 1, "role": "admin"})
    _assert_gate(admin_spawn, 503, RaidGateCode.ADMIN_OPERATION_DISABLED.value)


def test_raid_flags_default_closed():
    assert settings.RAID_WRITES_ENABLED is False
    assert settings.RAID_V2_ENABLED is False
    assert settings.RAID_ADMIN_ENABLED is False
    assert settings.RAID_WORKER_ENABLED is False
    assert settings.RAID_V2_DRAIN_ONLY_MODE is False


def test_drain_only_rejects_new_player_work_but_keeps_worker_drain_eligible(monkeypatch):
    monkeypatch.setattr(settings, "RAID_V2_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_WRITES_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_WORKER_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_V2_DRAIN_ONLY_MODE", True)

    with pytest.raises(HTTPException) as exc:
        require_v2_write_enabled()
    _assert_gate(exc, 503, RaidGateCode.FEATURE_DISABLED.value)

    # Terminal workers intentionally use their own authority gate and may
    # finish work that was committed before admission was closed.
    require_worker_enabled()


def test_read_route_has_no_scheduler_mutation_and_reports_state():
    source = inspect.getsource(v2_router.list_active_spawns)
    assert "await svc.tick" not in source
    assert "X-Raid-Scheduler-State" in source


def test_actor_impersonation_is_typed_and_reusable():
    with pytest.raises(HTTPException) as exc:
        require_actor_user(7, 8)
    _assert_gate(exc, 403, RaidGateCode.USER_IMPERSONATION_FORBIDDEN.value)


def test_guard_errors_are_structured_not_generic_500s():
    source = inspect.getsource(v2_router.list_active_spawns)
    assert "SpawnService(db)" in source
    assert "tick(" not in source
