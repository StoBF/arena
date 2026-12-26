"""Owner profile contract against actual PostgreSQL; no clock changes or game data."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.database.models.hero import Hero, HeroStats
from app.database.models.models import Item, ItemOwnership
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.hero_profile import preview_snapshot, offline_candidate, primary_stats
from app.services.combat_v2.hero_combat_input import PVP_LEGACY, RAID_LEGACY
from app.services.combat_v2.profile_binding import interval, verify_pin
from app.services.combat_v2.profile_catalog import publish, labels, digest
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.equipment import EquipmentService
from app.services.item_ownership import ItemOwnershipError
from tests.test_equipment_physical_integrity import setup, headers
from tests.test_mvp07_raid_integrity import isolated_raid_target


async def healthy(db):
    uid, hid, template_id, iid = await setup(db, complete_grid=False)
    hero = await db.get(Hero,hid)
    hero.current_hp = 140
    db.add(HeroStats(hero_id=hid, health=100, stamina=100, agility=10, defense=10,
                     vision=10, speed=10, luck=5, willpower=5))
    item = await db.get(Item,template_id)
    item.bonus_strength, item.bonus_endurance, item.bonus_defense = 5, 3, 0
    await db.commit()
    await db.refresh(item)
    await EquipmentService(db).equip_item_instance(hid, uid, iid, "helmet", 1,
                                                   expected_template_revision=item.property_revision)
    await db.commit()
    return uid,hid,iid


@pytest.mark.asyncio
async def test_mode_cards_authorized_current_vs_candidate(async_session, test_client, monkeypatch):
    from app.core.config import settings
    from tests.test_mvp07_raid_integrity import local_settings
    uid,hid,iid = await healthy(async_session)
    other, *_ = await setup(async_session,complete_grid=False)
    path = f"/heroes/{hid}/combat-profile"
    assert (await test_client.get(path+"?mode=one_v_one")).status_code == 401
    assert (await test_client.get(path+"?mode=one_v_one",headers=headers(other))).status_code == 404
    assert (await test_client.get(path+"?mode=candidate",headers=headers(uid))).status_code == 422
    assert (await test_client.get(path+"?battle_uuid="+str(uuid4()),headers=headers(uid))).status_code == 404
    async def card(mode):
        response = await test_client.get(path+"?mode="+mode,headers=headers(uid))
        assert response.status_code == 200,response.text[:250]
        data = response.json()
        assert "no-store" in response.headers["cache-control"]
        assert data["advisory"] and data["sources"][0]["item_instance_id"]==iid
        assert data["fingerprint"] == digest({k:v for k,v in data.items() if k!="fingerprint"})
        assert len(data["stats"]) == 8
        return data
    hero = (await CombatSnapshotBuilder(async_session)._load_roster_heroes([hid]))[hid]
    current = preview_snapshot(hero,PVP_LEGACY)
    expected = offline_candidate(current)
    assert (current.starting_stamina,current.stamina_base,current.attack_power)==(100,100,11)
    assert (expected.starting_stamina,expected.stamina_base,expected.attack_power)==(108,108,11)
    assert primary_stats(expected)["stamina"]["effective"] == 108
    for mode in ("one_v_one","five_v_five"):
        data = await card(mode)
        assert data == await card(mode)
        assert data["stats"]["stamina"] == dict(base=100,equipment=8,perks=0,effective=108)
        assert data["resources"]["stamina"] == dict(starting=100,maximum=100,current=None)
        assert data["derived"]["attack_power"]==11 and data["stats"]["willpower"]["effective"]==5
        assert {a["key"]:a["cost"] for a in data["actions"]}["active_dodge"]==6
        dodge = next(a for a in data["actions"] if a["key"]=="active_dodge")
        assert dodge["status"]=="executable" and dodge["trigger"]=="observed_threat"
        assert dodge["minimum_stamina"]==10 and dodge["assessable"]
    restricted = await card("raid")
    assert restricted["ruleset"]==RAID_LEGACY and restricted["derived"]["attack_power"]==10
    assert restricted["stats"]["stamina"]["effective"]==100
    assert restricted["resources"]["hp"]==dict(current=140,maximum=100,starting=100)
    with pytest.raises(ValueError):
        offline_candidate(preview_snapshot(hero,RAID_LEGACY))
    local_settings(monkeypatch,1)
    full = await card("raid")
    assert full["ruleset"]=="raid_full_hero_v2"
    assert full["resources"]["stamina"] == dict(starting=108,maximum=108,current=None)
    assert full["derived"]["attack_power"]==11
    monkeypatch.setattr(settings, "MVP_RAID_ACTIVATION_ID", "invalid")
    assert (await test_client.get(path+"?mode=raid",headers=headers(uid))).status_code == 503


def test_catalog_graph_immutable_revision_and_capability_major():
    dodge = dict(kind="action",code="active_dodge",major=1,executor="active_dodge",target="SELF",
        labels=labels("active_dodge"),modes=["one_v_one"],assessable=True,
        parameters={"cost":{"unit":"sta","value":6}})
    def entry(kind, code, refs):
        return dict(kind=kind,code=code,major=1,labels=labels(code,code),modes=["one_v_one"],refs=refs)
    records = [dodge, dict(entry("grant","dodge",["action:active_dodge@1"]),predicate="equipped"),
        entry("item","gear",["grant:dodge@1"]),entry("set","pair",["item:gear@1"]),
        entry("recipe","book",["item:gear@1"]),entry("drop","find",["recipe:book@1"]),
        entry("boss","existing",["drop:find@1","action:active_dodge@1"])]
    old = publish(records)
    assert old == publish(reversed(records))
    copy = old.records()
    copy.clear()
    changed = deepcopy(records)
    changed[0]["labels"]["uk"]="Other"
    newer = publish(changed,previous=old)
    assert old.revision!=newer.revision
    assert old.records()["action:active_dodge@1"]["semantics"]==newer.records()["action:active_dodge@1"]["semantics"]
    changed[0]["executor"]="active_guard"
    with pytest.raises(ValueError,match="NEW_MAJOR"):
        publish(changed, previous=old)
    with pytest.raises(ValueError,match="MISSING"):
        publish(records[1:])
    with pytest.raises(ValueError,match="DUPLICATE"):
        publish(records+[dodge])
    with pytest.raises(ValueError,match="CYCLE"):
        publish([dict(entry("grant","loop",["grant:loop@1"]),predicate="active")])
    for key,value in (("executor","unknown"),("target","AOE"),("labels",{"en":"x"}),("modes",["training"])):
        with pytest.raises(ValueError):
            publish([dict(dodge, **{key:value})])
    for number in (-1, 2**53, float("inf"), float("nan"), True, None, ""):
        with pytest.raises(ValueError):
            publish([dict(dodge,parameters={"cost":{"unit":"sta","value":number}})])
    with pytest.raises(ValueError):
        publish([dict(dodge,parameters={"cost":{"unit":"dollars","value":1}})])


def test_interval_is_absolute_and_half_open():
    now=datetime.now(timezone.utc)
    window={"source_window_v1":{"valid_from":now.isoformat(),"valid_until":(now+timedelta(seconds=1)).isoformat()}}
    assert interval(window, now)==interval(window, now+timedelta(microseconds=1))
    with pytest.raises(ItemOwnershipError):
        interval(window,now+timedelta(seconds=1))


@pytest.mark.parametrize("interval", [2,3])
def test_periodic_effect_interval_not_shorter_than_duration_never_ticks(interval):
    from tests.test_combat_v2_phase3d import (_effect, _skill, _participant, _context, _start_and_commit,
        expire_due_effects, resolve_due_periodic_ticks)
    dot = _effect(effect_row_id=1,effect_type="damage",magnitude=5,duration_ticks=2,tick_interval_ticks=interval)
    skill = _skill(skill_instance_id=4,skill_code="ember",effects=[dot],cooldown_ticks=99)
    attacker = _participant(combatant_id="a0",team_id="a",slot_index=0,hero_id=7,user_id=107,
                            skills=[skill],spawn_z_cm=0)
    target = _participant(combatant_id="b0",team_id="b",slot_index=0,hero_id=8,user_id=108,
                          skills=[],spawn_z_cm=200,max_hp=30)
    ctx = _context([attacker, target])
    _start_and_commit(context=ctx,caster_id="a0",current_enemy_target_id="b0")
    for tick in range(1,interval+2):
        ctx.current_tick=tick
        expired=expire_due_effects(ctx)
        if tick==2:
            assert len(expired)==1
        assert not resolve_due_periodic_ticks(ctx)
    assert ctx.combatants_by_id["b0"].hp==30


def test_primary_projection_zero_percent_and_legacy_willpower():
    from types import SimpleNamespace
    from app.core.item_stat_map import equipment_stat_totals
    from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
    from app.services.combat_v2.stamina_runtime import spend_stamina
    from app.services.combat_v2.simulation_context import SimulationContext
    initial = build_phase8d_realistic_1v1_initial_state(battle_uuid="profile", seed_fingerprint="profile")
    item=SimpleNamespace(bonus_strength=5,bonus_endurance=3,bonus_intelligence=2)
    bonuses = equipment_stat_totals([SimpleNamespace(item=item)])
    assert bonuses=={"stamina":8,"willpower":2}
    snap=initial.participants[0].model_copy(update={"stamina_base":100,"starting_stamina":100,"attack_power":11,
        "equipment_bonus":bonuses,"perk_bonus":{"stamina":2,"stamina_pct":0.25},"agility_base":0})
    assert primary_stats(snap)["stamina"]["effective"]==138
    assert primary_stats(snap)["agility"]["effective"]==0
    candidate=offline_candidate(snap.model_copy(update={"perk_bonus":{}}))
    assert candidate.starting_stamina == 108
    ctx=SimulationContext.from_initial_state(initial.model_copy(update={"participants":[candidate,initial.participants[1]]}))
    actor=ctx.combatants_by_id[candidate.combatant_id]
    spend_stamina(context=ctx,combatant=actor,amount=6,reason="dodge_attempt")
    assert actor.stamina==102 and actor.snapshot.attack_power==11


@pytest.mark.parametrize("field,value", [
    (field, invalid)
    for field in ("replay_schema_version","event_schema_version","checkpoint_schema_version","arena_schema_version")
    for invalid in (None, 0, 99)
] + [("engine_version","pre-stage-two"), ("unmodified",None)])
def test_pre_edit_replay_reader_matrix(field, value):
    """Fourteen reproducible read cases; no dependence on workstation test-results."""
    import json
    from pathlib import Path
    from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
    from app.schemas.combat_v2_replay import ReplayManifest
    fixture = Path(__file__).resolve().parents[2]/"artifacts/stage2-20261218/old-kernel.json"
    archived = json.loads(fixture.read_text(encoding="utf-8"))
    manifest = archived["manifest"]
    assert ReplayManifest.model_validate(manifest).battle_uuid == manifest["battle_uuid"]
    assert len(archived["events"]) == manifest["event_count"]
    if field != "unmodified":
        if value is None:
            del manifest[field]
        else:
            manifest[field]=value
    decision = evaluate_manifest_compatibility(manifest,allow_legacy=True)
    assert decision.ok == (field in {"unmodified","engine_version"})
    if field=="engine_version":
        assert decision.diagnostic_warning


@pytest.mark.asyncio
async def test_item_window_rechecked_against_physical_proof_not_template(async_session,test_client):
    from app.services.combat_v2.profile_binding import check_start, pin
    from app.services.physical_loadout import capture_sources
    from app.services.item_ownership import ItemOwnershipService
    uid,hid,template,_=await setup(async_session,complete_grid=False)
    async_session.add(HeroStats(hero_id=hid))
    now=await async_session.scalar(text("select clock_timestamp()"))
    window=dict(valid_from=(now-timedelta(hours=1)).isoformat(),valid_until=(now+timedelta(hours=1)).isoformat())
    copy=await ItemOwnershipService(async_session).create_reward_item(uid, template,
        provenance={"source_window_v1":window})
    await async_session.commit()
    await EquipmentService(async_session).equip_item_instance(hid,uid,copy.item_instance_id,"helmet",copy.version)
    await async_session.commit()
    sources=await capture_sources(async_session,[hid])
    heroes=await CombatSnapshotBuilder(async_session)._load_roster_heroes([hid])
    snap=preview_snapshot(heroes[hid],PVP_LEGACY)
    await pin(async_session,sources,heroes,[snap],"one_v_one",PVP_LEGACY,binding=str(uuid4()))
    frozen=deepcopy(sources)
    assert frozen[0]["profile_pin"]["profile"]["sources"][0]["valid_until"]==window["valid_until"]
    await check_start(async_session,sources,instant=now)
    await check_start(async_session,sources,instant=now+timedelta(minutes=30))
    with pytest.raises(ItemOwnershipError) as expired:
        await check_start(async_session,sources,instant=now+timedelta(hours=1))
    assert expired.value.code=="ITEM_SOURCE_EXPIRED" and sources==frozen
    await async_session.rollback()
