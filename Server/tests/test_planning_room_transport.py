"""Phase 2: tactical planning room REST permissions and payload shape."""
import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, update, select

from app.core.config import settings
from app.database.models.battle_room import (
    BattleRoom,
    BattleRoomStatus,
    BattleResult,
    HeroOrder,
    HeroPairTrust,
    TeamPlanningChatMessage,
)
from app.database.models.hero import Hero
from app.database.models.user import User
from app.domain.tactical_planning import TacticalPlanningEvent
from app.utils.jwt import create_access_token
from app.domain.tactical_recap import RECAP_SCHEMA_VERSION
from app.services.combat_v2.dual_run_compare import CombatV2DualRunCompareResult
from app.services.combat_v2.persistence_service import CombatV2PersistenceError


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _hero(async_session, owner_id: int, name: str) -> Hero:
    h = Hero(
        name=name,
        owner_id=owner_id,
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add(h)
    await async_session.commit()
    await async_session.refresh(h)
    return h


def _shadow_tactical_recap(*, battle_log, winner_team: str) -> dict:
    return {
        "schema_version": RECAP_SCHEMA_VERSION,
        "summary": {"winner_team": winner_team},
        "timeline": list(battle_log),
        "phase_recaps": [],
    }


async def _planning_room_with_orders(
    test_client: AsyncClient,
    async_session,
    planning_room_users,
    *,
    label: str,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, f"{label}A")
    hb = await _hero(async_session, ub.id, f"{label}B")

    create_res = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert create_res.status_code == 200
    room_id = create_res.json()["id"]
    join_res = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    assert join_res.status_code == 200
    dir_a = await test_client.post(
        f"/battle/room/{room_id}/directive",
        json={"priority_target": str(hb.id)},
        headers=_auth(ta),
    )
    assert dir_a.status_code == 200
    dir_b = await test_client.post(
        f"/battle/room/{room_id}/directive",
        json={"priority_target": str(ha.id)},
        headers=_auth(tb),
    )
    assert dir_b.status_code == 200
    order_a = await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": ha.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(hb.id),
        },
        headers=_auth(ta),
    )
    assert order_a.status_code == 200
    order_b = await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": hb.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(ha.id),
        },
        headers=_auth(tb),
    )
    assert order_b.status_code == 200

    return {
        "room_id": room_id,
        "team_a_user": ua,
        "team_a_token": ta,
        "team_b_user": ub,
        "team_b_token": tb,
        "team_a_hero": ha,
        "team_b_hero": hb,
    }


@pytest.fixture
async def clean_battle_state(async_session):
    from app.database.models.combat_v2 import (
        CombatV2Battle,
        CombatV2BattleCheckpoint,
        CombatV2BattleEvent,
        CombatV2BattleParticipant,
        CombatV2ReplayManifest,
    )

    await async_session.execute(delete(CombatV2ReplayManifest))
    await async_session.execute(delete(CombatV2BattleCheckpoint))
    await async_session.execute(delete(CombatV2BattleEvent))
    await async_session.execute(delete(CombatV2BattleParticipant))
    await async_session.execute(delete(CombatV2Battle))
    await async_session.execute(delete(HeroOrder))
    await async_session.execute(delete(BattleResult))
    await async_session.execute(delete(TeamPlanningChatMessage))
    await async_session.execute(delete(BattleRoom))
    await async_session.commit()


@pytest.fixture
async def planning_room_users(async_session):
    """Two users with tokens for 1v1 planning room."""
    sfx = uuid4().hex[:8]
    ua = User(
        username=f"plan_a_{sfx}",
        email=f"plan_a_{sfx}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    ub = User(
        username=f"plan_b_{sfx}",
        email=f"plan_b_{sfx}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(ua)
    async_session.add(ub)
    await async_session.commit()
    await async_session.refresh(ua)
    await async_session.refresh(ub)
    ta = create_access_token({"sub": str(ua.id), "role": ua.role})
    tb = create_access_token({"sub": str(ub.id), "role": ub.role})
    return ua, ta, ub, tb


@pytest.fixture
async def outsider_user_token(async_session):
    sfx = uuid4().hex[:8]
    u = User(
        username=f"plan_out_{sfx}",
        email=f"plan_out_{sfx}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(u)
    await async_session.commit()
    await async_session.refresh(u)
    return create_access_token({"sub": str(u.id), "role": u.role})


@pytest.mark.asyncio
async def test_planning_view_redacts_enemy_and_orders(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "AlliedH")
    hb = await _hero(async_session, ub.id, "EnemyH")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert c.status_code == 200
    room_id = c.json()["id"]

    j = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    assert j.status_code == 200

    # Team A perspective
    pr = await test_client.get(f"/battle/room/{room_id}/planning", headers=_auth(ta))
    assert pr.status_code == 200
    body = pr.json()
    assert body["schema_version"] == 2
    assert "governance" in body
    assert "captain_user_id" in body["governance"]
    assert "ally_synergy" in body
    assert isinstance(body["ally_synergy"], list)
    assert "ally_pair_bonds" in body
    assert isinstance(body["ally_pair_bonds"], list)
    assert body["viewer_team"] == "a"
    assert "teams" in body
    assert body["teams"]["team_a_user_ids"]
    assert body["teams"]["team_b_user_ids"]
    assert body["enemy_directive"] is None
    assert len(body["allied_heroes"]) >= 1
    assert len(body["enemy_heroes"]) >= 1
    eh = body["enemy_heroes"][0]
    assert "skill_codes" not in eh
    assert "stats" not in eh
    assert "owner_id" not in eh

    # Opponent order: team B submits, team A sees redacted
    await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": hb.id,
            "stance": "defense",
            "primary_action": "guard",
            "primary_target": str(ha.id),
        },
        headers=_auth(tb),
    )
    pr2 = await test_client.get(f"/battle/room/{room_id}/planning", headers=_auth(ta))
    orders = pr2.json()["orders"]
    redacted = next((o for o in orders if o.get("hero_id") == hb.id), None)
    assert redacted is not None
    assert redacted.get("stance") == "defense"
    assert "primary_target" not in redacted


@pytest.mark.asyncio
async def test_planning_view_forbidden_for_outsider(
    test_client: AsyncClient,
    planning_room_users,
    outsider_user_token,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "O1")
    hb = await _hero(async_session, ub.id, "O2")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    r = await test_client.get(
        f"/battle/room/{room_id}/planning",
        headers=_auth(outsider_user_token),
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_team_planning_chat_persisted_and_listed(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "ChatPersistA")
    hb = await _hero(async_session, ub.id, "ChatPersistB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    async_session.add(
        TeamPlanningChatMessage(
            room_id=room_id,
            team="a",
            user_id=ua.id,
            body="persisted tactical line",
        )
    )
    await async_session.commit()

    r = await test_client.get(
        f"/battle/room/{room_id}/planning/chat/history",
        params={"team": "a"},
        headers=_auth(ta),
    )
    assert r.status_code == 200
    payload = r.json()
    assert payload["total"] >= 1
    texts = [str(it.get("text", "")) for it in payload["items"]]
    assert any("persisted tactical" in t for t in texts)


@pytest.mark.asyncio
async def test_team_planning_chat_history_same_team_only(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "C1")
    hb = await _hero(async_session, ub.id, "C2")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    ok = await test_client.get(
        f"/battle/room/{room_id}/planning/chat/history",
        params={"team": "a"},
        headers=_auth(ta),
    )
    assert ok.status_code == 200

    forbidden = await test_client.get(
        f"/battle/room/{room_id}/planning/chat/history",
        params={"team": "a"},
        headers=_auth(tb),
    )
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_order_options_forbidden_for_enemy_hero(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "X1")
    hb = await _hero(async_session, ub.id, "X2")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    r = await test_client.get(
        f"/battle/room/{room_id}/heroes/{hb.id}/order-options",
        headers=_auth(ta),
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_unready_clears_flag(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "R1")
    hb = await _hero(async_session, ub.id, "R2")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    rd = await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(ta))
    assert rd.status_code == 200

    ur = await test_client.post(f"/battle/room/{room_id}/unready", headers=_auth(ta))
    assert ur.status_code == 200
    data = ur.json()
    assert ua.id not in (data.get("ready_a") or [])

    bad = await test_client.post(f"/battle/room/{room_id}/unready", headers=_auth(ta))
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_pending_for_me_404_when_no_room(
    test_client: AsyncClient,
    outsider_user_token,
    clean_battle_state,
):
    r = await test_client.get(
        "/battle/room/pending-for-me",
        headers=_auth(outsider_user_token),
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_waiting_to_planning_transition_and_planning_only_actions(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "StateA")
    hb = await _hero(async_session, ub.id, "StateB")

    created = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert created.status_code == 200
    room_id = int(created.json()["id"])
    assert created.json()["status"] == "waiting"

    # planning-only action must fail while still waiting (before second player joins)
    waiting_edit = await test_client.post(
        f"/battle/room/{room_id}/heroes",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert waiting_edit.status_code == 400
    assert "planning phase" in str(waiting_edit.json().get("detail", "")).lower()

    joined = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    assert joined.status_code == 200
    assert joined.json()["status"] == "planning"
    assert joined.json().get("planning_ends_at") is not None

    # in planning, actions must now be allowed
    edit_ok = await test_client.post(
        f"/battle/room/{room_id}/heroes",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert edit_ok.status_code == 200

    ready_ok = await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(ta))
    assert ready_ok.status_code == 200


@pytest.mark.asyncio
async def test_create_room_persists_naive_utc_timestamps_for_current_schema(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, _ub, _tb = planning_room_users
    ha = await _hero(async_session, ua.id, "NaiveCreated")

    created = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    assert created.status_code == 200
    room_id = int(created.json()["id"])

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.created_at is not None
    assert room.created_at.tzinfo is None
    assert room.started_at is None
    assert room.finished_at is None
    assert room.planning_ends_at is None


@pytest.mark.asyncio
async def test_planning_timer_expiry_cancels_room_and_releases_heroes(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.routers import battle_room as battle_room_router

    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "TimeoutA")
    hb = await _hero(async_session, ub.id, "TimeoutB")
    ha_id = int(ha.id)
    hb_id = int(hb.id)

    created = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = int(created.json()["id"])

    joined = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    assert joined.status_code == 200
    assert joined.json()["status"] == "planning"

    room_before_timeout = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    assert room_before_timeout is not None
    assert room_before_timeout.created_at is not None
    assert room_before_timeout.created_at.tzinfo is None
    assert room_before_timeout.planning_ends_at is not None
    assert room_before_timeout.planning_ends_at.tzinfo is None

    # Force immediate timeout and execute the timer path (no both-ready => cancel + release)
    await async_session.execute(
        update(BattleRoom)
        .where(BattleRoom.id == room_id)
        .values(planning_ends_at=_utcnow() - timedelta(seconds=1))
    )
    await async_session.commit()

    await battle_room_router._planning_deadline_task(room_id)

    async_session.expire_all()
    room_row = (await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))).scalars().first()
    assert room_row is not None
    assert room_row.status.value == "cancelled"
    assert list(room_row.team_a_hero_ids or []) == []
    assert list(room_row.team_b_hero_ids or []) == []

    # Same heroes can be used again in a brand-new room after timeout cleanup
    again = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha_id]},
        headers=_auth(ta),
    )
    assert again.status_code == 200
    room2_id = int(again.json()["id"])
    assert again.json()["status"] == "waiting"

    again_join = await test_client.post(
        f"/battle/room/{room2_id}/join",
        json={"hero_ids": [hb_id]},
        headers=_auth(tb),
    )
    assert again_join.status_code == 200
    assert again_join.json()["status"] == "planning"


@pytest.mark.asyncio
async def test_submit_order_rejects_hero_not_on_roster(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "RosterA")
    hb = await _hero(async_session, ub.id, "RosterB")
    hc = await _hero(async_session, ua.id, "BenchA")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    bad = await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": hc.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(hb.id),
        },
        headers=_auth(ta),
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_submit_order_rejects_opponent_hero_even_if_known(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "OwnA")
    hb = await _hero(async_session, ub.id, "OwnB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    steal = await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": hb.id,
            "stance": "defense",
            "primary_action": "guard",
            "primary_target": str(ha.id),
        },
        headers=_auth(ta),
    )
    assert steal.status_code == 403


@pytest.mark.asyncio
async def test_directive_post_reflected_in_planning_view(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "DirA")
    hb = await _hero(async_session, ub.id, "DirB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    d = await test_client.post(
        f"/battle/room/{room_id}/directive",
        json={"priority_target": str(hb.id), "focus_fire": True},
        headers=_auth(ta),
    )
    assert d.status_code == 200

    pr = await test_client.get(f"/battle/room/{room_id}/planning", headers=_auth(ta))
    ad = pr.json().get("ally_directive") or {}
    bm = ad.get("board_markers") or {}
    assert bm.get("primary_target_hero_id") == hb.id


@pytest.mark.asyncio
async def test_planning_deadline_locks_order_and_directive(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "LockA")
    hb = await _hero(async_session, ub.id, "LockB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    await async_session.execute(
        update(BattleRoom)
        .where(BattleRoom.id == room_id)
        .values(planning_ends_at=_utcnow() - timedelta(seconds=5))
    )
    await async_session.commit()

    o = await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": ha.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(hb.id),
        },
        headers=_auth(ta),
    )
    assert o.status_code == 400
    assert "deadline" in (o.json().get("detail") or "").lower()

    di = await test_client.post(
        f"/battle/room/{room_id}/directive",
        json={"priority_target": str(hb.id)},
        headers=_auth(ta),
    )
    assert di.status_code == 400


@pytest.mark.asyncio
async def test_ready_still_works_after_deadline_before_sim(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    """Readiness is not blocked by ``planning_ends_at`` so both-ready can still start sim."""
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "RdA")
    hb = await _hero(async_session, ub.id, "RdB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    await async_session.execute(
        update(BattleRoom)
        .where(BattleRoom.id == room_id)
        .values(planning_ends_at=_utcnow() - timedelta(seconds=1))
    )
    await async_session.commit()

    assert (await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(ta))).status_code == 200
    assert (await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(tb))).status_code == 200


@pytest.mark.asyncio
async def test_simulate_and_persist_uses_orders_and_directives(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.routers import battle_room as battle_room_router

    # This legacy projection test uses minimal heroes without Combat V2 stats.
    # Dedicated authority-mode tests below cover the Combat V2 paths.
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "disabled")

    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "SimA")
    hb = await _hero(async_session, ub.id, "SimB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )

    await test_client.post(
        f"/battle/room/{room_id}/directive",
        json={"priority_target": str(hb.id)},
        headers=_auth(ta),
    )
    await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": ha.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(hb.id),
        },
        headers=_auth(ta),
    )
    await test_client.post(
        f"/battle/room/{room_id}/order",
        json={
            "hero_id": hb.id,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": str(ha.id),
        },
        headers=_auth(tb),
    )

    await battle_room_router._simulate_and_persist(room_id)

    res = await test_client.get(f"/battle/room/{room_id}/result", headers=_auth(ta))
    assert res.status_code == 200
    body = res.json()
    assert body.get("winner_team") in ("a", "b")
    assert body.get("battle_log")
    assert body.get("viewer_team") == "a"
    tr = body.get("tactical_recap")
    assert tr is not None
    assert tr.get("schema_version") == RECAP_SCHEMA_VERSION
    assert "summary" in tr and "timeline" in tr and "phase_recaps" in tr


@pytest.mark.asyncio
async def test_simulate_and_persist_disabled_mode_skips_shadow_prepare_and_keeps_legacy_flow(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="ShadowDisabled",
    )
    room_id = setup["room_id"]
    call_order: list[tuple[str, object]] = []
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "disabled")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _BridgeShouldNotRun:
        def __init__(self, _session):
            raise AssertionError("CombatV2RoomBridge should not be used in disabled mode.")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.team_a = list(team_a)
            self.team_b = list(team_b)
            self.room_id = room_id

        def run(self):
            call_order.append(("run", self.room_id))
            return {
                "winner_team": "a",
                "rounds": 4,
                "log": [{"round": 1, "event": "legacy_only"}],
                "tactical_markers": [],
            }

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 7},
                int(team_b_ids[0]): {"coins": 2},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _BridgeShouldNotRun)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("INFO", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == [("run", room_id)]
    assert f"combat_v2.mode room_id={room_id} mode=disabled" in caplog.text
    trust_mock.assert_awaited_once()
    assert broadcast_mock.await_count == 2
    start_broadcast = broadcast_mock.await_args_list[0].args
    final_broadcast = broadcast_mock.await_args_list[1].args
    assert start_broadcast == (
        room_id,
        {
            "event": TacticalPlanningEvent.SIMULATION_STARTED,
            "room_id": room_id,
            "status": BattleRoomStatus.simulating.value,
        },
    )
    assert final_broadcast == (
        room_id,
        {
            "event": TacticalPlanningEvent.BATTLE_COMPLETE,
            "winner_team": "a",
            "room_status": BattleRoomStatus.completed.value,
            "rewards": {
                str(setup["team_a_user"].id): {"coins": 7},
                str(setup["team_b_user"].id): {"coins": 2},
            },
        },
    )

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    assert room is not None
    assert room.status == BattleRoomStatus.completed
    assert room.created_at is not None
    assert room.created_at.tzinfo is None
    assert room.started_at is not None
    assert room.started_at.tzinfo is None
    assert room.finished_at is not None
    assert room.finished_at.tzinfo is None
    assert room.finished_at >= room.started_at
    assert room.planning_ends_at is None
    assert room.team_a_hero_ids == []
    assert room.team_b_hero_ids == []
    assert orders == []

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "a"
    assert result.battle_log == [{"round": 1, "event": "legacy_only"}]
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 7},
        str(setup["team_b_user"].id): {"coins": 2},
    }

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "a"
    assert body["battle_log"] == [{"round": 1, "event": "legacy_only"}]
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 7},
        str(setup["team_b_user"].id): {"coins": 2},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_prepare_only_mode_prepares_shadow_state_before_legacy_engine(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="ShadowOrder",
    )
    room_id = setup["room_id"]
    call_order: list[tuple[str, object]] = []
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "prepare_only")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(("prepare", room.status.value if room else None))
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.team_a = list(team_a)
            self.team_b = list(team_b)
            self.room_id = room_id

        def run(self):
            call_order.append(("run", self.room_id))
            return {
                "winner_team": "a",
                "rounds": 3,
                "log": [{"round": 1, "event": "basic_attack"}],
                "tactical_markers": [],
            }

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 10},
                int(team_b_ids[0]): {"coins": 3},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == [("prepare", "simulating"), ("run", room_id)]
    trust_mock.assert_awaited_once()

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    assert room is not None
    assert room.status == BattleRoomStatus.completed
    assert room.team_a_hero_ids == []
    assert room.team_b_hero_ids == []
    assert orders == []

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "a"
    assert result.battle_log == [{"round": 1, "event": "basic_attack"}]
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 10},
        str(setup["team_b_user"].id): {"coins": 3},
    }

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "a"
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 10},
        str(setup["team_b_user"].id): {"coins": 3},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_dual_run_compare_runs_shadow_compare_after_legacy_commit(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="DualRunOrder",
    )
    room_id = setup["room_id"]
    call_order: list[tuple[str, object, object, object, object]] = []
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "dual_run_compare")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", False)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(("prepare", room.status.value if room else None, None, None, None))
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            call_order.append(("run", self.room_id, None, None, None))
            return {
                "winner_team": "a",
                "rounds": 3,
                "log": [{"round": 1, "event": "basic_attack"}],
                "tactical_markers": [],
            }

    class _RecordingDualRunCompareService:
        def __init__(self, session):
            self.session = session

        async def run_for_room(self, *, room_id: int, legacy_winner_team, legacy_battle_log_length: int):
            room = await self.session.get(BattleRoom, room_id)
            result = (
                await self.session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
            ).scalars().first()
            call_order.append(
                (
                    "compare",
                    room.status.value if room else None,
                    result.winner_team if result else None,
                    legacy_winner_team,
                    legacy_battle_log_length,
                )
            )
            return CombatV2DualRunCompareResult(
                room_id=room_id,
                battle_uuid=f"shadow-{room_id}",
                attempted=True,
                persisted_completed=False,
                compare_match=True,
                mismatch_fields=[],
                legacy_winner_team=str(legacy_winner_team),
                combat_v2_winner_team="a",
                combat_v2_total_ticks=6,
                combat_v2_total_events=12,
                legacy_battle_log_length=legacy_battle_log_length,
                error=None,
            )

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 10},
                int(team_b_ids[0]): {"coins": 3},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(battle_room_router, "CombatV2DualRunCompareService", _RecordingDualRunCompareService)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("INFO", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == [
        ("prepare", "simulating", None, None, None),
        ("run", room_id, None, None, None),
        ("compare", "completed", "a", "a", 1),
    ]
    assert f"combat_v2.mode room_id={room_id} mode=dual_run_compare" in caplog.text
    assert (
        f"combat_v2.dual_run_compare room_id={room_id} battle_uuid=shadow-{room_id} compare_match=True"
        in caplog.text
    )
    trust_mock.assert_awaited_once()

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "a"
    assert result.battle_log == [{"round": 1, "event": "basic_attack"}]
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "a"
    assert body["battle_log"] == [{"round": 1, "event": "basic_attack"}]
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 10},
        str(setup["team_b_user"].id): {"coins": 3},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_dual_run_compare_logs_mismatch_without_breaking_room(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="DualRunMismatch",
    )
    room_id = setup["room_id"]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "dual_run_compare")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", False)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            return {
                "winner_team": "a",
                "rounds": 2,
                "log": [{"round": 1, "event": "legacy_hit"}],
                "tactical_markers": [],
            }

    class _MismatchDualRunCompareService:
        def __init__(self, session):
            self.session = session

        async def run_for_room(self, *, room_id: int, legacy_winner_team, legacy_battle_log_length: int):
            return CombatV2DualRunCompareResult(
                room_id=room_id,
                battle_uuid=f"shadow-{room_id}",
                attempted=True,
                persisted_completed=False,
                compare_match=False,
                mismatch_fields=["winner_team"],
                legacy_winner_team=str(legacy_winner_team),
                combat_v2_winner_team="b",
                combat_v2_total_ticks=5,
                combat_v2_total_events=9,
                legacy_battle_log_length=legacy_battle_log_length,
                error=None,
            )

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 8},
                int(team_b_ids[0]): {"coins": 2},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(battle_room_router, "CombatV2DualRunCompareService", _MismatchDualRunCompareService)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("WARNING", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert (
        f"combat_v2.dual_run_compare room_id={room_id} battle_uuid=shadow-{room_id} compare_match=False "
        in caplog.text
    )
    assert "mismatch_fields=winner_team" in caplog.text
    trust_mock.assert_awaited_once()

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "a"
    assert result.battle_log == [{"round": 1, "event": "legacy_hit"}]
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 8},
        str(setup["team_b_user"].id): {"coins": 2},
    }

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "a"
    assert body["battle_log"] == [{"round": 1, "event": "legacy_hit"}]
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 8},
        str(setup["team_b_user"].id): {"coins": 2},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_dual_run_compare_failure_after_commit_does_not_break_result_flow(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="DualRunFail",
    )
    room_id = setup["room_id"]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "dual_run_compare")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", False)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            return {
                "winner_team": "b",
                "rounds": 2,
                "log": [{"round": 1, "event": "legacy_counter"}],
                "tactical_markers": [],
            }

    class _FailingDualRunCompareService:
        def __init__(self, session):
            self.session = session

        async def run_for_room(self, *, room_id: int, legacy_winner_team, legacy_battle_log_length: int):
            raise RuntimeError("shadow compare boom")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "b"
            return {
                int(team_a_ids[0]): {"coins": 1},
                int(team_b_ids[0]): {"coins": 9},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(battle_room_router, "CombatV2DualRunCompareService", _FailingDualRunCompareService)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert f"combat_v2.dual_run_compare_unhandled room_id={room_id}" in caplog.text
    trust_mock.assert_awaited_once()

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "b"
    assert result.battle_log == [{"round": 1, "event": "legacy_counter"}]
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 1},
        str(setup["team_b_user"].id): {"coins": 9},
    }

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "b"
    assert body["battle_log"] == [{"round": 1, "event": "legacy_counter"}]
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 1},
        str(setup["team_b_user"].id): {"coins": 9},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_authority_with_legacy_fallback_projects_combat_v2_result(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="AuthoritySuccess",
    )
    room_id = setup["room_id"]
    call_order: list[str] = []
    recap_calls: list[dict[str, object]] = []
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(name="completed")
    projected_battle_log = [
        {
            "seq": 1,
            "tick": 0,
            "event": "skill_cast_commit",
            "actor": setup["team_a_hero"].name,
            "target": setup["team_b_hero"].name,
            "amount": 23,
            "note": "Projected event.",
        }
    ]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "authority_with_legacy_fallback")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(f"prepare:{room.status.value if room else 'missing'}")
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _RecordingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            room = await self.session.get(BattleRoom, room_id)
            result = (
                await self.session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
            ).scalars().first()
            call_order.append(f"authority_run:{room.status.value if room else 'missing'}")
            assert state is initial_state
            assert result is None
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine should not run on authority success")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "b"
            return {
                int(team_a_ids[0]): {"coins": 2},
                int(team_b_ids[0]): {"coins": 11},
            }

    def _project_completed_battle_result(**kwargs):
        call_order.append("project")
        assert kwargs["initial_state"] is initial_state
        assert kwargs["completed_result"] is completed_result
        return SimpleNamespace(
            battle_uuid=f"shadow-{room_id}",
            winner_team="b",
            battle_log=list(projected_battle_log),
            rounds_done=7,
            tactical_markers=[],
            hero_names={
                setup["team_a_hero"].id: setup["team_a_hero"].name,
                setup["team_b_hero"].id: setup["team_b_hero"].name,
            },
            hero_team={
                setup["team_a_hero"].id: "a",
                setup["team_b_hero"].id: "b",
            },
            team_directive_a={"priority_target": str(setup["team_b_hero"].id)},
            team_directive_b={"priority_target": str(setup["team_a_hero"].id)},
            planning_governance={
                "team_a_captain_user_id": setup["team_a_user"].id,
                "team_b_captain_user_id": setup["team_b_user"].id,
                "team_a_plan_version": 1,
                "team_b_plan_version": 1,
            },
        )

    def _record_recap(**kwargs):
        recap_calls.append(kwargs)
        return _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        )

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(battle_room_router, "project_completed_battle_result", _project_completed_battle_result)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(battle_room_router, "build_tactical_recap", _record_recap)
    caplog.set_level("INFO", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == ["prepare:simulating", "authority_run:simulating", "project"]
    assert f"combat_v2.mode room_id={room_id} mode=authority_with_legacy_fallback" in caplog.text
    assert (
        f"combat_v2.authority_applied room_id={room_id} battle_uuid=shadow-{room_id} winner_team=b"
        in caplog.text
    )
    assert len(recap_calls) == 1
    assert recap_calls[0]["winner_team"] == "b"
    assert recap_calls[0]["battle_log"] == projected_battle_log
    assert recap_calls[0]["rounds_played"] == 7
    trust_mock.assert_awaited_once()
    assert trust_mock.await_args.args[2] == 7

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.completed
    assert orders == []
    assert result is not None
    assert result.winner_team == "b"
    assert result.battle_log == projected_battle_log
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 2},
        str(setup["team_b_user"].id): {"coins": 11},
    }

    assert broadcast_mock.await_count == 2
    assert broadcast_mock.await_args_list[1].args[1]["event"] == TacticalPlanningEvent.BATTLE_COMPLETE
    assert broadcast_mock.await_args_list[1].args[1]["winner_team"] == "b"


@pytest.mark.asyncio
async def test_simulate_and_persist_authority_with_legacy_fallback_runs_legacy_on_combat_v2_failure(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="AuthorityRunFail",
    )
    room_id = setup["room_id"]
    call_order: list[str] = []
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "authority_with_legacy_fallback")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(f"prepare:{room.status.value if room else 'missing'}")
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _FailingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            call_order.append("authority_run")
            assert state is initial_state
            raise RuntimeError("authority boom")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            call_order.append("legacy_run")
            return {
                "winner_team": "a",
                "rounds": 4,
                "log": [{"round": 1, "event": "legacy_hit"}],
                "tactical_markers": [],
            }

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 9},
                int(team_b_ids[0]): {"coins": 1},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _FailingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("projection should not run")),
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("WARNING", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == ["prepare:simulating", "authority_run", "legacy_run"]
    assert f"combat_v2.authority_failed room_id={room_id} reason=combat_v2_run_failed" in caplog.text
    assert f"combat_v2.authority_fallback room_id={room_id} reason=combat_v2_run_failed" in caplog.text
    trust_mock.assert_awaited_once()

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "a"
    assert result.battle_log == [{"round": 1, "event": "legacy_hit"}]
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 9},
        str(setup["team_b_user"].id): {"coins": 1},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_authority_with_legacy_fallback_runs_legacy_on_projection_failure(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="AuthorityProjectionFail",
    )
    room_id = setup["room_id"]
    call_order: list[str] = []
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(name="completed")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "authority_with_legacy_fallback")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(f"prepare:{room.status.value if room else 'missing'}")
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _RecordingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            call_order.append("authority_run")
            assert state is initial_state
            return completed_result

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            call_order.append("legacy_run")
            return {
                "winner_team": "b",
                "rounds": 2,
                "log": [{"round": 1, "event": "legacy_counter"}],
                "tactical_markers": [],
            }

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "b"
            return {
                int(team_a_ids[0]): {"coins": 2},
                int(team_b_ids[0]): {"coins": 7},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(ValueError("projection boom")),
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("WARNING", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == ["prepare:simulating", "authority_run", "legacy_run"]
    assert f"combat_v2.authority_failed room_id={room_id} reason=projection_failed" in caplog.text
    assert f"combat_v2.authority_fallback room_id={room_id} reason=projection_failed" in caplog.text
    trust_mock.assert_awaited_once()

    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert result is not None
    assert result.winner_team == "b"
    assert result.battle_log == [{"round": 1, "event": "legacy_counter"}]
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 2},
        str(setup["team_b_user"].id): {"coins": 7},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_authority_with_legacy_fallback_disabled_propagates_failure(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="AuthorityHardFail",
    )
    room_id = setup["room_id"]
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "authority_with_legacy_fallback")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY", False)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _FailingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            assert state is initial_state
            raise RuntimeError("authority boom")

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy fallback must stay disabled")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _FailingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("projection should not run")),
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(
        battle_room_router,
        "RewardDistributor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rewards should not run")),
    )
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("recap should not run")),
    )

    with pytest.raises(
        RuntimeError,
        match="Combat V2 authority failed before room completion: combat_v2_run_failed",
    ):
        await battle_room_router._simulate_and_persist(room_id)

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert list(room.team_a_hero_ids or []) == [setup["team_a_hero"].id]
    assert list(room.team_b_hero_ids or []) == [setup["team_b_hero"].id]
    assert len(orders) == 2
    assert result is None
    assert broadcast_mock.await_count == 1
    assert broadcast_mock.await_args_list[0].args[1]["event"] == TacticalPlanningEvent.SIMULATION_STARTED


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_writes_projected_result_and_keeps_result_contract(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthoritySuccess",
    )
    room_id = setup["room_id"]
    call_order: list[str] = []
    recap_calls: list[dict[str, object]] = []
    betting_actions: list[tuple[str, object]] = []
    reward_commit_flags: list[bool] = []
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(
        simulation_result=SimpleNamespace(total_ticks=11, total_events=19),
    )
    projected_battle_log = [
        {
            "seq": 1,
            "tick": 0,
            "event": "skill_cast_commit",
            "actor": setup["team_a_hero"].name,
            "target": setup["team_b_hero"].name,
            "amount": 31,
            "note": "Projected event.",
        }
    ]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(f"prepare:{room.status.value if room else 'missing'}")
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _RecordingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(f"authority_run:{room.status.value if room else 'missing'}")
            assert state is initial_state
            await self.session.commit()
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _RecordingBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return SimpleNamespace(id=77, status=SimpleNamespace(value="open"))

        async def lock_market(self, market_id: int):
            betting_actions.append(("lock", market_id))

        async def settle_market(self, market_id: int, winner_side: str):
            betting_actions.append(("settle", market_id, winner_side))

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids, commit: bool = True):
            assert winner_team == "b"
            reward_commit_flags.append(bool(commit))
            if commit:
                await self.session.commit()
            return {
                int(team_a_ids[0]): {"coins": 4},
                int(team_b_ids[0]): {"coins": 12},
            }

    def _project_completed_battle_result(**kwargs):
        call_order.append("project")
        assert kwargs["initial_state"] is initial_state
        assert kwargs["completed_result"] is completed_result
        return SimpleNamespace(
            battle_uuid=f"shadow-{room_id}",
            winner_team="b",
            battle_log=list(projected_battle_log),
            rounds_done=9,
            tactical_markers=[],
            hero_names={
                setup["team_a_hero"].id: setup["team_a_hero"].name,
                setup["team_b_hero"].id: setup["team_b_hero"].name,
            },
            hero_team={
                setup["team_a_hero"].id: "a",
                setup["team_b_hero"].id: "b",
            },
            team_directive_a={"priority_target": str(setup["team_b_hero"].id)},
            team_directive_b={"priority_target": str(setup["team_a_hero"].id)},
            planning_governance={
                "team_a_captain_user_id": setup["team_a_user"].id,
                "team_b_captain_user_id": setup["team_b_user"].id,
                "team_a_plan_version": 1,
                "team_b_plan_version": 1,
            },
        )

    def _record_recap(**kwargs):
        recap_calls.append(kwargs)
        return _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        )

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(battle_room_router, "project_completed_battle_result", _project_completed_battle_result)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _RecordingBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(battle_room_router, "build_tactical_recap", _record_recap)
    caplog.set_level("INFO", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == ["prepare:simulating", "authority_run:simulating", "project"]
    assert reward_commit_flags == [False]
    assert betting_actions == [("lock", 77), ("settle", 77, "B")]
    assert len(recap_calls) == 1
    assert recap_calls[0]["battle_log"] == projected_battle_log
    assert recap_calls[0]["winner_team"] == "b"
    assert recap_calls[0]["rounds_played"] == 9
    assert f"combat_v2.mode room_id={room_id} mode=full_authority" in caplog.text
    assert (
        f"combat_v2.full_authority_success room_id={room_id} battle_uuid=shadow-{room_id} "
        in caplog.text
    )
    trust_mock.assert_awaited_once()
    assert trust_mock.await_args.args[2] == 9
    assert broadcast_mock.await_count == 2
    assert broadcast_mock.await_args_list[0].args[1]["event"] == TacticalPlanningEvent.SIMULATION_STARTED
    assert broadcast_mock.await_args_list[1].args[1]["event"] == TacticalPlanningEvent.BATTLE_COMPLETE
    assert broadcast_mock.await_args_list[1].args[1]["winner_team"] == "b"

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.completed
    assert orders == []
    assert result is not None
    assert result.winner_team == "b"
    assert result.battle_log == projected_battle_log
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION
    assert result.rewards == {
        str(setup["team_a_user"].id): {"coins": 4},
        str(setup["team_b_user"].id): {"coins": 12},
    }

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "b"
    assert body["battle_log"] == projected_battle_log
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 4},
        str(setup["team_b_user"].id): {"coins": 12},
    }


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_writes_real_replay_rows(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.database.models.combat_v2 import (
        CombatV2Battle,
        CombatV2BattleCheckpoint,
        CombatV2BattleEvent,
        CombatV2ReplayManifest,
    )
    from app.database.models.hero import HeroStats
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityReplayRows",
    )
    room_id = setup["room_id"]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    async_session.add_all(
        [
            HeroStats(
                hero_id=setup["team_a_hero"].id,
                health=120,
                stamina=90,
                defense=20,
                vision=11,
                speed=12,
                agility=13,
                luck=7,
                willpower=8,
            ),
            HeroStats(
                hero_id=setup["team_b_hero"].id,
                health=110,
                stamina=85,
                defense=18,
                vision=11,
                speed=11,
                agility=12,
                luck=6,
                willpower=8,
            ),
        ]
    )
    await async_session.commit()

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            return {
                int(team_a_ids[0]): {"coins": 5},
                int(team_b_ids[0]): {"coins": 5},
            }

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "broadcast_room", AsyncMock())
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", AsyncMock())
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )

    await battle_room_router._simulate_and_persist(room_id)

    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.room_id == room_id)
        )
    ).scalars().first()
    assert battle is not None
    assert battle.status == "completed"
    assert battle.total_events > 0

    manifest = (
        await async_session.execute(
            select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)
        )
    ).scalars().first()
    events = list(
        (
            await async_session.execute(
                select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id)
            )
        ).scalars().all()
    )
    checkpoints = list(
        (
            await async_session.execute(
                select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id)
            )
        ).scalars().all()
    )
    assert manifest is not None
    assert manifest.battle_uuid == battle.battle_uuid
    assert events
    assert checkpoints

    manifest_res = await test_client.get(
        f"/battle/room/{room_id}/replay-manifest",
        headers=_auth(setup["team_a_token"]),
    )
    assert manifest_res.status_code == 200
    battle_uuid = manifest_res.json()["battle_uuid"]
    events_res = await test_client.get(
        f"/combat-replays/{battle_uuid}/events",
        headers=_auth(setup["team_a_token"]),
    )
    checkpoints_res = await test_client.get(
        f"/combat-replays/{battle_uuid}/checkpoints",
        headers=_auth(setup["team_a_token"]),
    )
    assert events_res.status_code == 200
    assert events_res.json()["event_count"] == len(events)
    assert checkpoints_res.status_code == 200
    assert checkpoints_res.json()["checkpoint_count"] == len(checkpoints)


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_second_call_skips_after_completion(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityIdempotent",
    )
    room_id = setup["room_id"]
    prepare_calls = 0
    run_calls = 0
    project_calls = 0
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(
        simulation_result=SimpleNamespace(total_ticks=6, total_events=8),
    )
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            nonlocal prepare_calls
            prepare_calls += 1
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _RecordingCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            nonlocal run_calls
            run_calls += 1
            assert state is initial_state
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 6},
                int(team_b_ids[0]): {"coins": 2},
            }

    def _project_completed_battle_result(**kwargs):
        nonlocal project_calls
        project_calls += 1
        assert kwargs["completed_result"] is completed_result
        return SimpleNamespace(
            battle_uuid=f"shadow-{room_id}",
            winner_team="a",
            battle_log=[{"round": 1, "event": "projected_hit"}],
            rounds_done=5,
            tactical_markers=[],
            hero_names={
                setup["team_a_hero"].id: setup["team_a_hero"].name,
                setup["team_b_hero"].id: setup["team_b_hero"].name,
            },
            hero_team={
                setup["team_a_hero"].id: "a",
                setup["team_b_hero"].id: "b",
            },
            team_directive_a={},
            team_directive_b={},
            planning_governance={},
        )

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(battle_room_router, "project_completed_battle_result", _project_completed_battle_result)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("INFO", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)
    await battle_room_router._simulate_and_persist(room_id)

    assert prepare_calls == 1
    assert run_calls == 1
    assert project_calls == 1
    assert f"combat_v2.full_authority_skip_already_completed room_id={room_id}" in caplog.text
    results = list(
        (
            await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
        ).scalars().all()
    )
    assert len(results) == 1

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    assert res.json()["winner_team"] == "a"


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_concurrent_double_invocation_writes_one_result(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityConcurrent",
    )
    room_id = setup["room_id"]
    prepare_calls = 0
    run_calls = 0
    project_calls = 0
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(
        simulation_result=SimpleNamespace(total_ticks=4, total_events=7),
    )
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            nonlocal prepare_calls
            prepare_calls += 1
            return SimpleNamespace(
                battle_uuid=f"shadow-{room_id}",
                initial_state=initial_state,
            )

    class _SlowCombatV2SimulationPersistenceService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            nonlocal run_calls
            run_calls += 1
            assert state is initial_state
            await asyncio.sleep(0.05)
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 3},
                int(team_b_ids[0]): {"coins": 1},
            }

    def _project_completed_battle_result(**kwargs):
        nonlocal project_calls
        project_calls += 1
        assert kwargs["completed_result"] is completed_result
        return SimpleNamespace(
            battle_uuid=f"shadow-{room_id}",
            winner_team="a",
            battle_log=[{"round": 1, "event": "projected"}],
            rounds_done=4,
            tactical_markers=[],
            hero_names={
                setup["team_a_hero"].id: setup["team_a_hero"].name,
                setup["team_b_hero"].id: setup["team_b_hero"].name,
            },
            hero_team={
                setup["team_a_hero"].id: "a",
                setup["team_b_hero"].id: "b",
            },
            team_directive_a={},
            team_directive_b={},
            planning_governance={},
        )

    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _SlowCombatV2SimulationPersistenceService,
    )
    monkeypatch.setattr(battle_room_router, "project_completed_battle_result", _project_completed_battle_result)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", AsyncMock())
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", AsyncMock())
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )

    await asyncio.gather(
        battle_room_router._simulate_and_persist(room_id),
        battle_room_router._simulate_and_persist(room_id),
    )

    assert prepare_calls == 1
    assert run_calls == 1
    assert project_calls == 1
    results = list(
        (
            await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
        ).scalars().all()
    )
    assert len(results) == 1
    assert results[0].winner_team == "a"


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_prepare_failure_does_not_complete_room(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityPrepareFail",
    )
    room_id = setup["room_id"]
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _InvalidBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}", initial_state=None)

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _InvalidBridge)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("run should not start")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("projection should not run")),
    )
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(
        battle_room_router,
        "RewardDistributor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rewards should not run")),
    )
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("recap should not run")),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    with pytest.raises(RuntimeError, match="missing initial_state"):
        await battle_room_router._simulate_and_persist(room_id)

    assert (
        f"combat_v2.full_authority_failure room_id={room_id} stage=prepare error_type=RuntimeError "
        in caplog.text
    )
    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert list(room.team_a_hero_ids or []) == [setup["team_a_hero"].id]
    assert list(room.team_b_hero_ids or []) == [setup["team_b_hero"].id]
    assert len(orders) == 2
    assert result is None
    assert broadcast_mock.await_count == 0


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_run_failure_does_not_complete_room(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityRunFail",
    )
    room_id = setup["room_id"]
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}", initial_state=initial_state)

    class _FailingRunService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            assert state is initial_state
            raise RuntimeError("run boom")

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _FailingRunService,
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("projection should not run")),
    )
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(
        battle_room_router,
        "RewardDistributor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rewards should not run")),
    )
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("recap should not run")),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    with pytest.raises(RuntimeError, match="run boom"):
        await battle_room_router._simulate_and_persist(room_id)

    assert f"combat_v2.full_authority_failure room_id={room_id} stage=run error_type=RuntimeError" in caplog.text
    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert result is None
    assert broadcast_mock.await_count == 1
    assert broadcast_mock.await_args_list[0].args[1]["event"] == TacticalPlanningEvent.SIMULATION_STARTED


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_persistence_failure_does_not_complete_room(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityPersistFail",
    )
    room_id = setup["room_id"]
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}", initial_state=initial_state)

    class _FailingPersistService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            assert state is initial_state
            raise CombatV2PersistenceError("persist boom")

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _FailingPersistService,
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("projection should not run")),
    )
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(
        battle_room_router,
        "RewardDistributor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rewards should not run")),
    )
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("recap should not run")),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    with pytest.raises(CombatV2PersistenceError, match="persist boom"):
        await battle_room_router._simulate_and_persist(room_id)

    assert (
        f"combat_v2.full_authority_failure room_id={room_id} stage=persist "
        f"error_type=CombatV2PersistenceError"
        in caplog.text
    )
    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert result is None
    assert broadcast_mock.await_count == 1


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_projection_failure_does_not_complete_room(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityProjectionFail",
    )
    room_id = setup["room_id"]
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(
        simulation_result=SimpleNamespace(total_ticks=8, total_events=12),
    )
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}", initial_state=initial_state)

    class _RecordingRunService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            assert state is initial_state
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingRunService,
    )
    monkeypatch.setattr(
        battle_room_router,
        "project_completed_battle_result",
        lambda **_kwargs: (_ for _ in ()).throw(ValueError("projection boom")),
    )
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(
        battle_room_router,
        "RewardDistributor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rewards should not run")),
    )
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("recap should not run")),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    with pytest.raises(ValueError, match="projection boom"):
        await battle_room_router._simulate_and_persist(room_id)

    assert f"combat_v2.full_authority_failure room_id={room_id} stage=projection error_type=ValueError" in caplog.text
    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert result is None
    assert broadcast_mock.await_count == 1


@pytest.mark.asyncio
async def test_simulate_and_persist_full_authority_write_failure_rolls_back_room_result(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="FullAuthorityWriteFail",
    )
    room_id = setup["room_id"]
    initial_state = SimpleNamespace(battle_uuid=f"shadow-{room_id}", room_id=room_id)
    completed_result = SimpleNamespace(
        simulation_result=SimpleNamespace(total_ticks=10, total_events=15),
    )
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _RecordingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            return SimpleNamespace(battle_uuid=f"shadow-{room_id}", initial_state=initial_state)

    class _RecordingRunService:
        def __init__(self, session):
            self.session = session

        async def run_and_persist(self, state):
            assert state is initial_state
            return completed_result

    class _LegacyEngineMustNotRun:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("legacy engine must not run in full_authority")

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "a"
            return {
                int(team_a_ids[0]): {"coins": 5},
                int(team_b_ids[0]): {"coins": 2},
            }

    projected = SimpleNamespace(
        battle_uuid=f"shadow-{room_id}",
        winner_team="a",
        battle_log=[{"round": 1, "event": "projected"}],
        rounds_done=6,
        tactical_markers=[],
        hero_names={
            setup["team_a_hero"].id: setup["team_a_hero"].name,
            setup["team_b_hero"].id: setup["team_b_hero"].name,
        },
        hero_team={
            setup["team_a_hero"].id: "a",
            setup["team_b_hero"].id: "b",
        },
        team_directive_a={},
        team_directive_b={},
        planning_governance={},
    )

    broadcast_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _RecordingBridge)
    monkeypatch.setattr(
        battle_room_router,
        "CombatV2SimulationPersistenceService",
        _RecordingRunService,
    )
    monkeypatch.setattr(battle_room_router, "project_completed_battle_result", lambda **_kwargs: projected)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _LegacyEngineMustNotRun)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(
        battle_room_router,
        "apply_trust_after_pvp_battle",
        AsyncMock(side_effect=AssertionError("trust should not run")),
    )
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("recap boom")),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    with pytest.raises(RuntimeError, match="recap boom"):
        await battle_room_router._simulate_and_persist(room_id)

    assert f"combat_v2.full_authority_failure room_id={room_id} stage=write error_type=RuntimeError" in caplog.text
    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.simulating
    assert list(room.team_a_hero_ids or []) == [setup["team_a_hero"].id]
    assert list(room.team_b_hero_ids or []) == [setup["team_b_hero"].id]
    assert len(orders) == 2
    assert result is None
    assert broadcast_mock.await_count == 1
    assert broadcast_mock.await_args_list[0].args[1]["event"] == TacticalPlanningEvent.SIMULATION_STARTED


@pytest.mark.asyncio
async def test_simulate_and_persist_shadow_prepare_failure_does_not_block_result_flow(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
    monkeypatch,
    caplog,
):
    from app.routers import battle_room as battle_room_router

    setup = await _planning_room_with_orders(
        test_client,
        async_session,
        planning_room_users,
        label="ShadowFail",
    )
    room_id = setup["room_id"]
    call_order: list[tuple[str, object]] = []
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "prepare_only")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", str(room_id))
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)

    class _FailingBridge:
        def __init__(self, session):
            self.session = session

        async def prepare_room_battle(self, room_id: int, **_: object):
            room = await self.session.get(BattleRoom, room_id)
            call_order.append(("prepare", room.status.value if room else None))
            raise RuntimeError("shadow prepare boom")

    class _RecordingEngine:
        def __init__(self, team_a, team_b, *, room_id: int):
            self.room_id = room_id

        def run(self):
            call_order.append(("run", self.room_id))
            return {
                "winner_team": "b",
                "rounds": 2,
                "log": [{"round": 1, "event": "counter"}],
                "tactical_markers": [],
            }

    class _NoopBettingService:
        def __init__(self, _session):
            self.session = _session

        async def get_market_by_match(self, *_args, **_kwargs):
            return None

    class _FakeRewardDistributor:
        def __init__(self, _session):
            self.session = _session

        async def distribute_pvp(self, *, winner_team, team_a_ids, team_b_ids):
            assert winner_team == "b"
            return {
                int(team_a_ids[0]): {"coins": 1},
                int(team_b_ids[0]): {"coins": 9},
            }

    broadcast_mock = AsyncMock()
    trust_mock = AsyncMock()
    monkeypatch.setattr(battle_room_router, "CombatV2RoomBridge", _FailingBridge)
    monkeypatch.setattr(battle_room_router, "TacticalBattleSimulationEngine", _RecordingEngine)
    monkeypatch.setattr(battle_room_router, "BettingService", _NoopBettingService)
    monkeypatch.setattr(battle_room_router, "RewardDistributor", _FakeRewardDistributor)
    monkeypatch.setattr(battle_room_router, "broadcast_room", broadcast_mock)
    monkeypatch.setattr(battle_room_router, "apply_trust_after_pvp_battle", trust_mock)
    monkeypatch.setattr(
        battle_room_router,
        "build_tactical_recap",
        lambda **kwargs: _shadow_tactical_recap(
            battle_log=kwargs["battle_log"],
            winner_team=kwargs["winner_team"],
        ),
    )
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    await battle_room_router._simulate_and_persist(room_id)

    assert call_order == [("prepare", "simulating"), ("run", room_id)]
    assert f"combat_v2.prepare_failed room_id={room_id}" in caplog.text
    trust_mock.assert_awaited_once()

    room = (
        await async_session.execute(select(BattleRoom).where(BattleRoom.id == room_id))
    ).scalars().first()
    result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    assert room is not None
    assert room.status == BattleRoomStatus.completed
    assert result is not None
    assert result.winner_team == "b"
    assert result.tactical_recap["schema_version"] == RECAP_SCHEMA_VERSION

    res = await test_client.get(
        f"/battle/room/{room_id}/result",
        headers=_auth(setup["team_a_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["winner_team"] == "b"
    assert body["battle_log"] == [{"round": 1, "event": "counter"}]
    assert body["tactical_recap"]["schema_version"] == RECAP_SCHEMA_VERSION
    assert body["rewards"] == {
        str(setup["team_a_user"].id): {"coins": 1},
        str(setup["team_b_user"].id): {"coins": 9},
    }
