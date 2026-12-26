"""A guest leaving a manual room frees only their own seat; PostgreSQL gate."""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.battle_room import BattleRoom, BattleRoomMode, HeroOrder
from app.database.models.combat_execution import CombatExecutionJob
from app.database.session import AsyncSessionLocal
from app.domain.tactical_planning import TacticalPlanningEvent
from app.services import tactical_room_realtime as realtime
from app.services.battle_execution.contract import ExecutionPolicy
from tests.test_combat_v2_hardening import _hero, _user
from tests.test_equipment_physical_integrity import headers
from tests.test_stage2_consent import arena_case, view, vote

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def players(async_session, monkeypatch):
    """Three accounts with two free heroes each; no real simulation is started."""
    import app.routers.battle_room as router

    async def no_simulation(_room_id):
        return None

    monkeypatch.setattr(router, "_simulate_and_persist", no_simulation)
    rows = []
    for _ in range(3):
        user = await _user(async_session, "leave_" + uuid4().hex[:8])
        rows.append((user.id, [(await _hero(async_session, owner_id=user.id, name=uuid4().hex[:8])).id for _ in range(2)]))
    await async_session.commit()
    return rows


async def post(client, uid, path, body=None):
    return await client.post("/battle/room" + path, headers=headers(uid), json=body or {})


async def ok(client, uid, path, body=None):
    response = await post(client, uid, path, body)
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


async def get(client, uid, path):
    response = await client.get("/battle/room" + path, headers=headers(uid))
    assert response.status_code == 200, response.text
    return response.json()


async def listed(client, uid, mode="one_v_one"):
    return {room["id"]: room for room in (await get(client, uid, f"/?mode={mode}&limit=100"))["items"]}


async def claimed(room_id):
    async with AsyncSessionLocal() as db:
        return set(await db.scalars(text(
            "SELECT hero_id FROM hero_activity_claims WHERE kind='room' AND operation_id=:room"), {"room": str(room_id)}))


async def duel(client, host, hero=None):
    return (await ok(client, host, "/create", {"mode": "one_v_one", "hero_ids": [hero] if hero else []}))["id"]


@pytest.mark.parametrize("confirmed", [False, True])
async def test_guest_leaves_and_the_room_stays_open(test_client, players, confirmed):
    (a, ah), (b, bh), (c, ch) = players
    room = await duel(test_client, a, None if confirmed else ah[0])
    await ok(test_client, b, f"/{room}/join")
    if confirmed:
        await ok(test_client, b, f"/{room}/heroes", {"hero_ids": [bh[0]]})
        assert await claimed(room) == {bh[0]}
    kept = [] if confirmed else [ah[0]]
    left = await ok(test_client, b, f"/{room}/leave")
    assert left["room_status"] == "waiting"
    state = await get(test_client, a, f"/{room}")
    assert (state["id"], state["status"]) == (room, "waiting")
    assert state["team_a_ids"] == [a] and state["team_a_hero_ids"] == kept
    assert state["team_b_ids"] == state["team_b_hero_ids"] == state["ready_a"] == state["ready_b"] == []
    assert await claimed(room) == set(kept)
    assert (await listed(test_client, c))[room]["team_b_ids"] == []
    assert (await get(test_client, b, "/participations"))["items"] == []
    # The freed hero can fight elsewhere, the old guest or a new one can enter.
    await ok(test_client, b, f"/{await duel(test_client, b, bh[0])}/leave")
    await ok(test_client, b, f"/{room}/join")
    await ok(test_client, b, f"/{room}/leave")
    await ok(test_client, c, f"/{room}/join")
    if confirmed:
        await ok(test_client, a, f"/{room}/heroes", {"hero_ids": [ah[0]]})
    final = await ok(test_client, c, f"/{room}/heroes", {"hero_ids": [ch[0]]})
    assert final["commitment_state"] == "queued"
    assert (final["team_a_hero_ids"], final["team_b_hero_ids"]) == ([ah[0]], [ch[0]])


async def test_late_leave_removes_neither_the_new_nor_the_returned_guest(test_client, players):
    (a, ah), (b, bh), (c, _) = players
    room = await duel(test_client, a, ah[0])
    first = {"seat_version": (await ok(test_client, b, f"/{room}/join"))["seat_version"]}
    await ok(test_client, b, f"/{room}/leave", first)
    await ok(test_client, c, f"/{room}/join")
    for body in (first, {}):
        assert (await post(test_client, b, f"/{room}/leave", body)).status_code == 403
    assert (await get(test_client, a, f"/{room}"))["team_b_ids"] == [c]
    await ok(test_client, c, f"/{room}/leave")
    again = await ok(test_client, b, f"/{room}/join")
    late = await post(test_client, b, f"/{room}/leave", first)
    assert late.status_code == 409 and late.json()["detail"]["code"] == "ROOM_LEAVE_STALE"
    assert (await get(test_client, a, f"/{room}"))["team_b_ids"] == [b]
    await ok(test_client, b, f"/{room}/leave", {"seat_version": again["seat_version"]})


async def test_two_copies_of_one_leave_free_the_seat_once(test_client, players):
    (a, ah), (b, _), _ = players
    room = await duel(test_client, a, ah[0])
    seat = (await ok(test_client, b, f"/{room}/join"))["seat_version"]
    copies = await asyncio.gather(*(post(test_client, b, f"/{room}/leave", {"seat_version": seat}) for _ in range(2)))
    assert sorted(reply.status_code for reply in copies) == [200, 403]
    assert (await get(test_client, a, f"/{room}"))["status"] == "waiting"


async def test_five_v_five_guest_leave_resets_consent_and_old_targets(async_session, test_client):
    url, a, b, heroes = await arena_case(async_session)
    room = int(url.rsplit("/", 1)[1])
    order = await test_client.post(url + "/order", headers=headers(a), json={
        "hero_id": heroes[0][1], "stance": "defense", "primary_action": "guard", "primary_target": str(heroes[1][2])})
    assert order.status_code == 200, order.text
    old, _ = await view(test_client, url, a)
    assert (await vote(test_client, url, a, True, old)).status_code == 200
    chat = AsyncSessionLocal()
    async with chat as db:
        from app.database.models.battle_room import TeamPlanningChatMessage
        db.add(TeamPlanningChatMessage(room_id=room, team="b", user_id=b, body="private plan"))
        await db.commit()

    await ok(test_client, b, f"/{room}/leave")
    state = await get(test_client, a, f"/{room}")
    assert state["status"] == "waiting" and state["planning_ends_at"] is None
    assert state["team_a_hero_ids"] == heroes[0] and state["team_b_hero_ids"] == []
    assert state["ready_a"] == state["ready_b"] == []
    assert room in await listed(test_client, a, "five_v_five")
    assert await claimed(room) == set(heroes[0])
    async with AsyncSessionLocal() as db:
        saved = await db.get(BattleRoom, room)
        # The enemy of the old plan is gone; the host's own order otherwise stays.
        assert "priority_target" not in saved.team_a_directives and saved.team_b_directives == {}
        assert saved.team_b_captain_user_id is None
        orders = {o.hero_id: o for o in await db.scalars(select(HeroOrder).where(HeroOrder.room_id == room))}
        assert set(orders) <= set(heroes[0])
        kept = orders[heroes[0][1]]
        assert (kept.stance.value, kept.primary_action, kept.primary_target) == ("defense", "guard", None)
    assert (await vote(test_client, url, a, True, old)).status_code == 409

    user = await _user(async_session, "leave_" + uuid4().hex[:8])
    team = [(await _hero(async_session, owner_id=user.id, name=uuid4().hex[:8])).id for _ in range(5)]
    await async_session.commit()
    joined = await ok(test_client, user.id, f"/{room}/join", {"hero_ids": team})
    assert joined["status"] == "planning" and joined["planning_ends_at"] and joined["ready_a"] == []
    history = await get(test_client, user.id, f"/{room}/planning/chat/history?team=b")
    assert history["items"] == [] and history["total"] == 0
    assert (await vote(test_client, url, a, True, old)).status_code == 409
    fresh, ready = await view(test_client, url, a)
    assert fresh != old and not ready


async def test_host_leave_keeps_the_cancel_rule(test_client, players, monkeypatch):
    import app.routers.battle_room as router
    events = []

    async def record(room_id, event):
        events.append((room_id, event["event"]))

    monkeypatch.setattr(router, "broadcast_room", record)
    (a, ah), (b, _), (c, _) = players
    room = await duel(test_client, a, ah[0])
    await ok(test_client, b, f"/{room}/join")
    await ok(test_client, b, f"/{room}/leave")
    assert events[-1] == (room, TacticalPlanningEvent.PLAYER_LEFT)
    await ok(test_client, c, f"/{room}/join")
    assert (await ok(test_client, a, f"/{room}/leave"))["room_status"] == "cancelled"
    assert events[-1] == (room, TacticalPlanningEvent.ROOM_CANCELLED)
    state = await get(test_client, c, f"/{room}")
    # Enough for the guest's game to say that the host, not a timer, closed it.
    assert state["status"] == "cancelled" and state["team_a_ids"] == [] and state["team_b_ids"] == [c]
    assert await claimed(room) == set()


async def test_matchmaking_room_keeps_its_rule(test_client, async_session, players):
    (a, ah), (b, bh), _ = players
    # Shape written by battle_queue_matchmaking: no captains, both heroes at once.
    room = BattleRoom(creator_id=a, mode=BattleRoomMode.one_v_one, status="planning", team_a_ids=[a], team_b_ids=[b],
                      team_a_hero_ids=[ah[0]], team_b_hero_ids=[bh[0]], ready_a=[], ready_b=[])
    async_session.add(room)
    await async_session.commit()
    assert (await ok(test_client, b, f"/{room.id}/leave"))["room_status"] == "cancelled"
    assert await claimed(room.id) == set()


@pytest.mark.parametrize("guest_ready", [False, True])
async def test_only_the_host_cancels_a_manual_room(test_client, async_session, players, guest_ready):
    (a, ah), (b, bh), (c, _) = players
    # With a guest hero the host has not chosen yet, so no battle starts.
    room = await duel(test_client, a, None if guest_ready else ah[0])
    await ok(test_client, b, f"/{room}/join")
    if guest_ready:
        await ok(test_client, b, f"/{room}/heroes", {"hero_ids": [bh[0]]})
    before, heroes = await get(test_client, a, f"/{room}"), await claimed(room)
    refused = await post(test_client, b, f"/{room}/cancel")
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "ROOM_HOST_ONLY", refused.text
    assert (await post(test_client, c, f"/{room}/cancel")).status_code == 403
    after = await get(test_client, a, f"/{room}")
    for key in ("status", "team_a_ids", "team_b_ids", "team_a_hero_ids", "team_b_hero_ids", "seat_version"):
        assert after[key] == before[key], key
    assert await claimed(room) == heroes == {bh[0] if guest_ready else ah[0]}
    await ok(test_client, a, f"/{room}/cancel")
    assert (await get(test_client, a, f"/{room}"))["status"] == "cancelled" and await claimed(room) == set()


async def test_five_v_five_guest_cannot_cancel(test_client, async_session):
    url, a, b, heroes = await arena_case(async_session)
    room = int(url.rsplit("/", 1)[1])
    refused = await post(test_client, b, f"/{room}/cancel")
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "ROOM_HOST_ONLY", refused.text
    assert (await get(test_client, a, f"/{room}"))["status"] == "planning"
    assert await claimed(room) == {*heroes[0], *heroes[1]}
    await ok(test_client, a, f"/{room}/cancel")
    assert await claimed(room) == set()


async def test_matchmaking_room_cancel_is_unchanged(test_client, async_session, players):
    (a, ah), (b, bh), _ = players
    room = BattleRoom(creator_id=a, mode=BattleRoomMode.one_v_one, status="planning", team_a_ids=[a], team_b_ids=[b],
                      team_a_hero_ids=[ah[0]], team_b_hero_ids=[bh[0]], ready_a=[], ready_b=[])
    async_session.add(room)
    await async_session.commit()
    await ok(test_client, b, f"/{room.id}/cancel")
    assert (await get(test_client, a, f"/{room.id}"))["status"] == "cancelled" and await claimed(room.id) == set()


async def test_started_battle_cannot_be_left(test_client, async_session, players):
    (a, ah), (b, bh), _ = players
    room = await duel(test_client, a, ah[0])
    await ok(test_client, b, f"/{room}/join")
    saved = await async_session.get(BattleRoom, room, populate_existing=True)
    saved.team_b_hero_ids, saved.status = [bh[0]], "simulating"
    await async_session.commit()
    assert (await post(test_client, b, f"/{room}/leave")).status_code == 400
    assert (await get(test_client, a, f"/{room}"))["team_b_ids"] == [b]


async def test_leave_racing_the_confirmation_has_one_outcome(test_client, players, monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(app.state, "battle_execution_policy", ExecutionPolicy(enabled=True), raising=False)
    (a, ah), (b, bh), _ = players
    outcomes = set()
    for number in range(12):
        room = await duel(test_client, a, ah[0])
        await ok(test_client, b, f"/{room}/join")
        calls = [post(test_client, b, f"/{room}/leave"), post(test_client, b, f"/{room}/heroes", {"hero_ids": [bh[0]]})]
        replies = await asyncio.gather(*(calls if number % 2 else reversed(calls)))
        async with AsyncSessionLocal() as db:
            saved = await db.get(BattleRoom, room)
            jobs = len((await db.scalars(select(CombatExecutionJob).where(CombatExecutionJob.room_id == room))).all())
        codes = sorted(reply.status_code for reply in replies)
        if jobs:
            assert jobs == 1 and codes == [200, 409], [reply.text for reply in replies]
            assert saved.team_b_ids == [b] and await claimed(room) == {ah[0], bh[0]}
            cancelled = await post(test_client, a, f"/{room}/cancel-execution")
            assert cancelled.status_code == 200, cancelled.text
        else:
            assert codes == [200, 403], [reply.text for reply in replies]
            assert saved.status.value == "waiting" and saved.team_b_ids == [] and await claimed(room) == {ah[0]}
            await ok(test_client, a, f"/{room}/leave")
        outcomes.add(bool(jobs))
    print("race outcomes", outcomes)


async def test_departed_guest_socket_is_closed_and_forgotten():
    class Socket:
        closed = 0

        async def close(self, code=1000, reason=None):
            self.closed += 1

    host, guest = Socket(), Socket()
    realtime.register_ws_client(987654322, host, 11, "a")
    realtime.register_ws_client(987654322, guest, 12, "b")
    await realtime.drop_ws_user(987654322, 12)
    assert (host.closed, guest.closed) == (0, 1)
    assert realtime.room_ws_registry_summary(987654322)["user_ids"] == [11]
    realtime.unregister_ws_client(987654322, guest)  # The socket's own handler finishes later.
    realtime.unregister_ws_client(987654322, host)
