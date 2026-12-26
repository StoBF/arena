"""Room accounts are team members; each team may field five owned heroes."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.database.models.battle_room import BattleRoomMode, BattleRoomStatus
from app.services.combat_v2 import roster_validation
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, CombatSnapshotBuildError


def room(**overrides):
    fields = dict(id=1, mode=BattleRoomMode.five_v_five, status=BattleRoomStatus.planning,
                  team_a_ids=[11], team_b_ids=[22],
                  team_a_hero_ids=[101, 102, 103, 104, 105],
                  team_b_hero_ids=[201, 202, 203, 204, 205])
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_room_accepts_single_account_with_five_heroes_per_team():
    builder = CombatSnapshotBuilder.__new__(CombatSnapshotBuilder)
    assert builder._validate_room(room()) == ([11], [22], [101, 102, 103, 104, 105], [201, 202, 203, 204, 205])
    assert builder._validate_room(room(team_a_ids=[11] * 5, team_b_ids=[22] * 5))[0] == [11] * 5


@pytest.mark.parametrize("overrides", [
    {"team_a_ids": []}, {"team_a_ids": [11, 11]},
    {"team_a_ids": [11, 12, 13, 14, 15, 16]},
    {"team_a_ids": [11, 22]}, {"team_a_hero_ids": [101]},
])
def test_room_rejects_invalid_membership_and_roster(overrides):
    with pytest.raises(CombatSnapshotBuildError):
        CombatSnapshotBuilder.__new__(CombatSnapshotBuilder)._validate_room(room(**overrides))


@pytest.mark.asyncio
async def test_every_hero_must_be_owned_by_member_of_its_team(monkeypatch):
    monkeypatch.setattr(roster_validation, "fetch_hero_operational_snapshot", AsyncMock(
        return_value=SimpleNamespace(active_room_id=None)))
    heroes = {i: SimpleNamespace(owner_id=11 if i < 200 else 22, is_deleted=False)
              for i in [101, 102, 103, 104, 105, 201, 202, 203, 204, 205]}
    args = dict(room=room(), heroes_by_id=heroes, team_a_user_ids=[11], team_b_user_ids=[22],
                team_a_hero_ids=[101, 102, 103, 104, 105], team_b_hero_ids=[201, 202, 203, 204, 205])
    assert (await roster_validation.validate_combat_v2_roster(None, **args)).valid
    heroes[105].owner_id = 22
    result = await roster_validation.validate_combat_v2_roster(None, **args)
    assert [(x.code, x.hero_id) for x in result.issues] == [("hero_ownership_mismatch", 105)]
    heroes[105].owner_id = 11
    args["team_a_user_ids"] = [11, 11, 11, 11, 12]
    result = await roster_validation.validate_combat_v2_roster(None, **args)
    assert [(x.code, x.hero_id) for x in result.issues] == [("hero_ownership_mismatch", 105)]
    args["team_a_user_ids"] = [11] * 5
    assert (await roster_validation.validate_combat_v2_roster(None, **args)).valid
    args["team_a_user_ids"] = [11]
    heroes[104].is_deleted = True
    result = await roster_validation.validate_combat_v2_roster(None, **args)
    assert [(x.code, x.hero_id) for x in result.issues] == [("hero_deleted", 104)]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,bound,should_cancel", [
    (BattleRoomStatus.simulating, False, True),
    (BattleRoomStatus.completed, False, False),
    (BattleRoomStatus.simulating, True, False),
])
async def test_failed_simulation_cancels_only_its_unbound_simulating_room(monkeypatch, status, bound, should_cancel):
    import app.routers.battle_room as router
    current = SimpleNamespace(status=status)
    session = SimpleNamespace(commit=AsyncMock())
    class SessionContext:
        async def __aenter__(self): return session
        async def __aexit__(self, *args): return False
    monkeypatch.setattr(router, "AsyncSessionLocal", lambda: SessionContext())
    monkeypatch.setattr(router, "_simulate_and_persist_inner", AsyncMock(side_effect=RuntimeError("snapshot failure")))
    monkeypatch.setattr(router.execution_planning, "lock_room", AsyncMock(return_value=current))
    monkeypatch.setattr(router.execution_planning, "binding_for_room", AsyncMock(return_value=object() if bound else None))
    cleanup = AsyncMock()
    broadcast = AsyncMock()
    monkeypatch.setattr(router, "cleanup_room_terminal_state", cleanup)
    monkeypatch.setattr(router, "broadcast_room", broadcast)
    with pytest.raises(RuntimeError, match="snapshot failure"):
        await router._simulate_and_persist(1)
    assert cleanup.await_count == session.commit.await_count == broadcast.await_count == int(should_cancel)
    if should_cancel:
        assert cleanup.await_args.kwargs == {"final_status": BattleRoomStatus.cancelled, "reason": "simulation_error"}
