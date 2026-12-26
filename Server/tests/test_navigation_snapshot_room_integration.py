"""Exercise real room admission and owner validation before simulation."""
import pytest

from app.core.config import settings
from app.database.models.battle_room import BattleRoom
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, CombatSnapshotBuildError
from tests.test_navigation_persisted_room_e2e import _player


@pytest.mark.asyncio
async def test_five_hero_owner_roster_through_room_snapshot(test_client, async_session, monkeypatch):
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    auth_a, heroes_a = await _player(async_session, "a", 5)
    auth_b, heroes_b = await _player(async_session, "b", 5)
    response = await test_client.post("/battle/room/create", headers=auth_a,
                                      json={"mode": "five_v_five", "hero_ids": heroes_a})
    assert response.status_code == 200, response.text
    room_id = response.json()["id"]
    response = await test_client.post(f"/battle/room/{room_id}/join", headers=auth_b,
                                      json={"hero_ids": heroes_b})
    assert response.status_code == 200, response.text
    async with AsyncSessionLocal() as session:
        initial = await CombatSnapshotBuilder(session).build_room_battle_snapshot(room_id)
        assert initial.arena_id == "relay_station_v1"
        assert len(initial.participants) == 10
    async with AsyncSessionLocal() as session:
        stored = await session.get(BattleRoom, room_id)
        stored.team_a_hero_ids = [*heroes_a[:4], heroes_b[-1]]
        stored.team_b_hero_ids = [*heroes_b[:4], heroes_a[-1]]
        await session.commit()
    async with AsyncSessionLocal() as session:
        with pytest.raises(CombatSnapshotBuildError, match="not a member of team"):
            await CombatSnapshotBuilder(session).build_room_battle_snapshot(room_id)
