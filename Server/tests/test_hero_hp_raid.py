"""Lost HP in a real raid: joining, the locked roster, the battle and what is left.

Run alone on a disposable PostgreSQL. The raid is made by the ordinary lifecycle
and computed by the ordinary Combat V2 kernel; only its test boss is chosen here.
"""
import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.services.raid_combat_bridge import RaidCombatBridgeService
from tests import test_raid_combat_bridge as raids, test_stage2_consent as consent, test_stage2_profiles as profiles
from tests.test_battle_restart_recovery import clean, raid_hero_is_free
from tests.test_hero_hp_battles import FULL, actors, code, give, left_after, quote, stake, state, switch
from tests.test_navigation_persisted_room_e2e import _player
from tests.test_raid_combat_bridge import cleanup_bridge_rows
from tests.test_stage2_journey import run_job

pytestmark = pytest.mark.asyncio
MAXIMUM = 140


@pytest_asyncio.fixture(autouse=True)
async def persistence(clean, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS", "15")
    switch(monkeypatch, True)


async def admitted(db, client, monkeypatch, *, boss, **hp):
    """A raid frozen in the queue, and its lobby as shown twenty minutes after the lock."""
    lobby = {}
    with pytest.MonkeyPatch.context() as patch:
        healthy, view, snapshot = profiles.healthy, consent.view, raids._snapshot

        async def wounded(session):
            uid, hero, item = await healthy(session)
            await give([hero], **hp)
            session.expire_all()
            return uid, hero, item

        async def late_view(http, url, uid, hero):
            await give([hero], minutes_ago=20)
            response = await http.get(url)
            assert response.status_code == 200, response.text
            lobby.update(response.json())
            return await view(http, url, uid, hero)

        def strong(**values):
            return snapshot(**{**values, **(boss if values.get("name") == "Boss" else {})})
        patch.setattr(profiles, "healthy", wounded)
        patch.setattr(consent, "view", late_view)
        patch.setattr(raids, "_snapshot", strong)
        link, job_id, hero = await raids._admitted_raid(db, client, monkeypatch, "hp-raid")
    [member] = lobby["participants"]
    return link, job_id, hero, member["hero"]


async def finish(db, link, job_id):
    await run_job(job_id, handoff=False)
    result = await RaidCombatBridgeService(db, worker_id="hp-raid").run_once()
    assert result is not None and result.id == link.id
    assert getattr(result.status, "value", result.status) == "COMPLETED", result.last_error_code


@pytest.mark.parametrize("hp", [dict(current_hp=MAXIMUM // 2, battle_hp_ppm=None), dict(battle_hp_ppm=500_000)],
                         ids=["existing hero", "after a battle"])
async def test_raid_starts_with_present_hp_and_keeps_what_is_left(async_session, test_client, monkeypatch, hp):
    link, job_id, hero, shown = await admitted(async_session, test_client, monkeypatch,
                                               boss=dict(attack_power=14, max_hp=60), **hp)
    joined = (await state(hero))[hero]
    assert joined.current_hp == MAXIMUM and 500_000 <= joined.battle_hp_ppm <= 510_000
    start = await actors(job_id)
    raider, boss = start.pop(hero), next(iter(start.values()))
    assert raider["max_hp"] * 0.5 - 1 <= raider["starting_hp"] <= raider["max_hp"] * 0.51
    assert boss["starting_hp"] == boss["max_hp"] == 60
    # Twenty minutes after the lock the lobby still names the HP of the lock.
    assert shown["hp_recovery"] == dict(current_hp=raider["starting_hp"], max_hp=raider["max_hp"], full=False,
        percent=raider["starting_hp"] * 100 // raider["max_hp"], seconds_to_full=None, restore_gold=None)

    fan, _ = await _player(async_session, "fan", 0)
    offers = await quote(test_client, fan, job_id)
    assert (offers["can_bet"], offers["disabled_reason"]) == (False, "HERO_HP_NOT_FULL")
    assert code(await stake(test_client, fan, offers["offers"][0])) == "HERO_HP_NOT_FULL"

    await finish(async_session, link, job_id)
    final = (await left_after(job_id))[raider["combatant_id"]]
    assert final < raider["starting_hp"], "The boss must have hit the raider, or nothing is proved"
    saved = (await state(hero))[hero]
    assert saved.battle_hp_ppm == max(100_000, final * FULL // raider["max_hp"])
    assert (saved.current_hp, saved.is_dead) == (MAXIMUM, False)
    await raid_hero_is_free(hero)
    await RaidCombatBridgeService(async_session).execute(link.id)
    assert (await state(hero))[hero] == saved, "A repeated finish must not touch HP or its clock"


async def test_defeated_raider_keeps_ten_percent(async_session, test_client, monkeypatch):
    link, job_id, hero, shown = await admitted(async_session, test_client, monkeypatch,
                                               boss=dict(attack_power=90, max_hp=5000), battle_hp_ppm=None)
    assert shown["hp_recovery"]["full"] is True
    fan, _ = await _player(async_session, "fan", 0)
    assert (await quote(test_client, fan, job_id))["disabled_reason"] is None
    await finish(async_session, link, job_id)
    raider = (await actors(job_id))[hero]
    assert (await left_after(job_id))[raider["combatant_id"]] == 0
    saved = (await state(hero))[hero]
    assert (saved.battle_hp_ppm, saved.current_hp, saved.is_dead) == (100_000, MAXIMUM, False)


async def test_switched_off_raid_is_as_before(async_session, test_client, monkeypatch):
    switch(monkeypatch, False)
    with pytest.raises(HTTPException) as refused:
        await admitted(async_session, test_client, monkeypatch, boss={}, current_hp=MAXIMUM // 2)
    assert (refused.value.status_code, refused.value.detail) == (400, "Raid hero must be at full canonical health.")
    await async_session.rollback()
    # A share left from the time when the switch was on keeps nobody out of a raid.
    link, job_id, hero, shown = await admitted(async_session, test_client, monkeypatch,
                                               boss=dict(attack_power=14, max_hp=60), battle_hp_ppm=100_000)
    assert "hp_recovery" not in shown and shown["current_hp"] == MAXIMUM
    assert all(p["starting_hp"] == p["max_hp"] for p in (await actors(job_id)).values())
    fan, _ = await _player(async_session, "fan", 0)
    assert (await quote(test_client, fan, job_id))["disabled_reason"] is None
    before = await state(hero)
    await finish(async_session, link, job_id)
    assert await state(hero) == before
