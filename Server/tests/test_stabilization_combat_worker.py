"""Run the existing fenced-worker scenarios on this task's separate PG target.

This is an authenticated ASGI + real subprocess integration fixture, not a
claim that a human completed a Godot player journey.
"""
import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

import demo_owned
from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.services.battle_execution.database import DatabaseTarget
from app.utils.jwt import create_access_token
from tests import test_closed_upgrade_journey as pvp
from tests import test_closed_upgrade_raid_journey as raid

# Reuse the existing isolated admission/budget fixture and real worker body.
setup = pvp.setup
TARGET = make_url(os.environ["ARENA_TEST_DATABASE_URL"]).database
assert TARGET in {"arena_combat_stabilization_test", "arena_combat_raid_stabilization_test", "arena_raid_invariants_stabilization_test", "arena_raid_race_stabilization_test"}
OUT = Path(__file__).resolve().parents[2] / "artifacts/stabilization-20261125/combat"


async def _player(session, side, count):
    # Valid synthetic account from the start; no repair to existing accounts.
    name = f"stabilize_{side}_{uuid4().hex[:10]}"
    user = User(username=name, email=f"{name}@example.com", nickname=name,
                role="user", balance=1000, reserved=0)
    session.add(user)
    await session.flush()
    ids = []
    for index in range(count):
        hero = Hero(name=f"Synthetic {side.upper()} {index + 1}", owner_id=user.id,
                    primary_role="STRIKER", locale="en")
        session.add(hero)
        await session.flush()
        session.add(HeroStats(hero_id=hero.id, health=120, stamina=90, defense=12,
                              vision=12, speed=12, agility=12, luck=5, willpower=8))
        ids.append(int(hero.id))
    token = create_access_token({"sub": str(user.id), "role": user.role},
                                expires_delta=timedelta(hours=2))
    await session.commit()
    return {"Authorization": f"Bearer {token}"}, ids


def _route_to_owned_test(monkeypatch, module):
    url = os.environ["ARENA_TEST_DATABASE_URL"]
    assert TARGET in url and TARGET.endswith("_test")

    def target_url(requested):
        assert requested == "arena_gate2ec_unit_test"
        return url

    def target(host, port, database, username):
        assert (host, port, database, username) == (
            demo_owned.HOST, demo_owned.PORT, "arena_gate2ec_unit_test", demo_owned.USER)
        return DatabaseTarget(host, port, TARGET, username)

    monkeypatch.setattr(demo_owned, "url_for", target_url)
    monkeypatch.setattr(module, "DatabaseTarget", target)
    monkeypatch.setattr(module, "OUT", OUT)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,count", [("one_v_one", 1), ("five_v_five", 5)])
async def test_isolated_pvp_worker(async_session, test_client, monkeypatch, mode, count):
    _route_to_owned_test(monkeypatch, pvp)
    monkeypatch.setattr(pvp, "_player", _player)
    await pvp.test_normal_room_bet_worker_replay(async_session, test_client, monkeypatch, mode, count)


@pytest.mark.asyncio
async def test_isolated_raid_worker(async_session, test_client, monkeypatch):
    _route_to_owned_test(monkeypatch, raid)
    # This test-only allowlist extension keeps all of require_owned's actual
    # database, directory, revision, role, profile, and activation checks.
    from app.core import mvp_raid_profile
    monkeypatch.setattr(mvp_raid_profile, "DATABASES", mvp_raid_profile.DATABASES | {TARGET})
    await raid.test_normal_raid_shared_queue_bet_replay_reward(async_session, test_client, monkeypatch)


@pytest.mark.asyncio
async def test_isolated_raid_capacity(async_session, test_client, monkeypatch):
    from app.core import mvp_raid_profile
    from tests import test_mvp07_raid_execution
    monkeypatch.setattr(mvp_raid_profile, "DATABASES", mvp_raid_profile.DATABASES | {TARGET})
    await test_mvp07_raid_execution.test_membership_intent_foreign_hero_and_five_total_capacity(
        async_session, test_client, monkeypatch)


@pytest.mark.asyncio
async def test_isolated_raid_ready_start_race(async_session, test_client, monkeypatch):
    from app.core import mvp_raid_profile
    from tests import test_mvp07_raid_execution
    monkeypatch.setattr(mvp_raid_profile, "DATABASES", mvp_raid_profile.DATABASES | {TARGET})
    await test_mvp07_raid_execution.test_concurrent_ready_start_has_one_committed_encounter(
        async_session, test_client, monkeypatch)
