"""Owned UNIT fixtures for reused content, canonical grant and real PvP consumers.

Template creation here is test setup copying existing authored semantics. No
player grant endpoint, new content, forced rolls or combat formula changes.
"""
import asyncio
import json
from uuid import uuid4
import pytest
from sqlalchemy import func, select

from app.core.mvp_equipment import ITEM_CONTRACTS
from app.database.models.models import Item, ItemInstance, ItemOwnership
from app.database.models.battle_room import BattleRoomMode, BattleRoomStatus
from app.database.session import AsyncSessionLocal
from app.services.equipment import EquipmentService
from app.services.hero import HeroService
from app.services.item_ownership import ItemOwnershipService
from app.services.mvp_equipment import EquipmentSetupConflict, provision_development_equipment, verify_existing_templates
from app.services.combat_v2.damage_resolution import resolve_direct_damage
from app.services.combat_v2.hero_combat_input import (
    PVP_LEGACY, PvpProjectionContext, SpawnInput, capture_hero_combat_input, freeze,
)
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.anatomy_policy import ZONES, healthy_state
from app.services.combat_v2.simulation_context import SimulationContext
from tests.test_combat_v2_phase1 import _hero_with_stats, _room, _user
from tests.test_combat_v2_phase3a import _participant


async def _templates(session):
    result = []
    for contract in ITEM_CONTRACTS.values():
        values = {key: value for key, value in contract.items() if key != "name_prefix"}
        row = Item(name=contract["name_prefix"] + "unit_" + uuid4().hex[:8], **values)
        session.add(row)
        await session.flush()
        result.append(row.id)
    await session.commit()
    return result


async def _setup(session):
    armor_id, artifact_id = await _templates(session)
    user = await _user(session, "mvp02_a_unit")
    uid, email = user.id, user.email
    await session.commit()
    return uid, email, armor_id, artifact_id


@pytest.mark.asyncio
async def test_existing_definitions_verify_without_catalogue_writes_and_refuse_conflict(async_session):
    armor_id, artifact_id = await _templates(async_session)
    before = await async_session.scalar(select(func.count()).select_from(Item))
    rows = await verify_existing_templates(async_session, armor_id, artifact_id)
    assert rows["graphite_helmet"].bonus_defense == 3 and rows["graphite_helmet"].slot_type == "helmet"
    assert rows["resonance_token"].bonus_luck == 1 and rows["resonance_token"].slot_type == "artifact"
    assert await async_session.scalar(select(func.count()).select_from(Item)) == before
    rows["graphite_helmet"].bonus_defense = 4
    await async_session.flush()
    with pytest.raises(EquipmentSetupConflict, match="bonus_defense"):
        await verify_existing_templates(async_session, armor_id, artifact_id)
    await async_session.rollback()


@pytest.mark.asyncio
async def test_development_grant_is_canonical_repeat_safe_and_account_scoped(async_session):
    uid, email, armor_id, artifact_id = await _setup(async_session)
    with pytest.raises(EquipmentSetupConflict, match="exact new"):
        await provision_development_equipment(async_session, uid, "wrong@example.com", armor_id, artifact_id)
    await async_session.rollback()
    first = await provision_development_equipment(async_session, uid, email, armor_id, artifact_id)
    await async_session.commit()
    ids = {row["item_instance_id"] for row in first["instances"]}
    assert len(ids) == 2 and all(row["created"] for row in first["instances"])
    second = await provision_development_equipment(async_session, uid, email, armor_id, artifact_id)
    await async_session.commit()
    assert {row["item_instance_id"] for row in second["instances"]} == ids
    assert not any(row["created"] for row in second["instances"])
    ownership = (await async_session.scalars(select(ItemOwnership).where(ItemOwnership.item_instance_id.in_(ids)))).all()
    assert all(row.location_type == "WAREHOUSE" and row.owner_user_id == uid for row in ownership)
    assert all(row.provenance_snapshot["grant_reference"] == first["grant_reference"] for row in ownership)
    assert await async_session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == uid)) == 2


@pytest.mark.asyncio
async def test_concurrent_repeated_development_grant_creates_only_original_pair(async_session):
    uid, email, armor_id, artifact_id = await _setup(async_session)
    async def grant():
        async with AsyncSessionLocal() as session, session.begin():
            return await provision_development_equipment(session, uid, email, armor_id, artifact_id)
    a, b = await asyncio.gather(grant(), grant())
    assert {row["item_instance_id"] for row in a["instances"]} == {row["item_instance_id"] for row in b["instances"]}
    assert sum(row["created"] for result in (a, b) for row in result["instances"]) == 2
    assert await async_session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == uid)) == 2


@pytest.mark.asyncio
async def test_existing_grant_retry_does_not_wait_for_item_mutation_lock(async_session):
    uid, email, armor_id, artifact_id = await _setup(async_session)
    first = await provision_development_equipment(async_session, uid, email, armor_id, artifact_id)
    await async_session.commit()
    ids = {row["item_instance_id"] for row in first["instances"]}
    async def retry():
        async with AsyncSessionLocal() as session, session.begin():
            return await provision_development_equipment(session, uid, email, armor_id, artifact_id)
    async with AsyncSessionLocal() as holder, holder.begin():
        await holder.scalars(select(ItemOwnership).where(ItemOwnership.item_instance_id.in_(ids)).with_for_update())
        # A deterministic held row lock must not block read-only reconciliation.
        repeated = await asyncio.wait_for(retry(), timeout=3)
    assert {row["item_instance_id"] for row in repeated["instances"]} == ids
    assert not any(row["created"] for row in repeated["instances"])
    assert await async_session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == uid)) == 2


async def _projection(session, hero_id):
    session.expunge_all()
    hero = (await CombatSnapshotBuilder(session)._load_roster_heroes([hero_id]))[hero_id]
    ctx = PvpProjectionContext(10, "a0", "a", 0, SpawnInput(0, 0, 0), None, freeze({}), freeze({}))
    return resolve_hero_combat(capture_hero_combat_input(hero, profile=PVP_LEGACY), ctx).to_snapshot()


def _resolution(source, target, tick):
    participants = [actor.model_copy(update=healthy_state()) if actor.anatomy_version != 2 else actor
                    for actor in (source, target)]
    initial = InitialBattleState(schema_version=2, replay_schema_version=2, event_schema_version=2,
        checkpoint_schema_version=2, anatomy_version=2, zone_order=list(ZONES),
        battle_uuid="mvp02-matched-resolution", room_id=1, mode="one_v_one", arena_id="arena_skirmish_v2",
        tick_rate=10, sim_version="mvp02-matched-existing-consumers", snapshot_checksum="mvp02-unit",
        seed_fingerprint="mvp02-matched-seed", participants=participants,
        team_a_user_ids=[actor.user_id for actor in participants if actor.team_id == "a"],
        team_b_user_ids=[actor.user_id for actor in participants if actor.team_id == "b"],
        team_directives={"a": {}, "b": {}}, build_warnings=[])
    context = SimulationContext.from_initial_state(initial)
    context.perception_runtime.update_all(context)
    context.events.clear()
    context.current_tick = tick
    return resolve_direct_damage(context=context, source=context.combatants_by_id[source.combatant_id],
        target=context.combatants_by_id[target.combatant_id], raw_power=80, attack_type="skill", skill_id=900)


@pytest.mark.asyncio
async def test_truthful_profile_same_hero_a_b_c_d_e_and_real_runtime_consumers(async_session):
    uid, email, armor_id, artifact_id = await _setup(async_session)
    hero = await _hero_with_stats(async_session, owner_id=uid, name="MVP02 same hero")
    hid = hero.id
    hero.current_hp = 189  # Explicit full-health fixture for existing canonical stats.
    grant = await provision_development_equipment(async_session, uid, email, armor_id, artifact_id)
    await async_session.commit()
    armor, artifact = grant["instances"]
    states, snapshots = {}, {}

    async def capture(label):
        async_session.expunge_all()
        profile = await HeroService(async_session).get_hero_full(hid)
        value = profile.model_dump(mode="json")
        assert value.get("equipment_stats") is not None, "Profile lacks authoritative equipped/base/effective projection"
        states[label] = value["equipment_stats"]
        assert value["stats"] == states[label]["base"]
        assert value["current_hp"] == value["derived_stats"]["max_hp"] == 189
        snapshots[label] = await _projection(async_session, hid)
        await async_session.commit()

    async def equip(item, slot):
        row = await ItemOwnershipService(async_session).get(item["item_instance_id"])
        await EquipmentService(async_session).equip_item_instance(hid, uid, item["item_instance_id"], slot, expected_version=row.version)
        await async_session.commit()

    async def unequip(item):
        row = await ItemOwnershipService(async_session).get(item["item_instance_id"])
        await ItemOwnershipService(async_session).unequip_item(uid, item["item_instance_id"], expected_version=row.version)
        await async_session.commit()

    await capture("A")
    await equip(armor, "helmet")
    await capture("B")
    await unequip(armor)
    await equip(artifact, "artifact")
    await capture("C")
    await equip(armor, "helmet")
    await capture("D")
    repeated = await provision_development_equipment(async_session, uid, email, armor_id, artifact_id)
    assert {row["item_instance_id"] for row in repeated["instances"]} == {armor["item_instance_id"], artifact["item_instance_id"]}
    assert all(row["location_type"] == "EQUIPPED" and not row["created"] for row in repeated["instances"])
    await async_session.commit()

    other = await _user(async_session, "mvp02_b_unit")
    other_id = other.id
    defender = await _hero_with_stats(async_session, owner_id=other_id, name="MVP02 opponent")
    defender_id = defender.id
    defender.current_hp = 189
    await async_session.commit()
    room = await _room(async_session, creator_id=uid, mode=BattleRoomMode.one_v_one,
        team_a_ids=[uid], team_b_ids=[other_id], team_a_hero_ids=[hid], team_b_hero_ids=[defender_id])
    frozen = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    frozen_dict = frozen.model_dump(mode="json")
    assert frozen.participants[0].equipment_bonus == {"defense": 3, "luck": 1}
    room.status = BattleRoomStatus.completed  # End this controlled room fixture before legal unequip.
    await async_session.commit()
    await unequip(armor)
    await unequip(artifact)
    await capture("E")
    next_room = await _room(async_session, creator_id=uid, mode=BattleRoomMode.one_v_one,
        team_a_ids=[uid], team_b_ids=[other_id], team_a_hero_ids=[hid], team_b_hero_ids=[defender_id])
    future = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(next_room.id)
    assert future.participants[0].equipment_bonus == {}
    assert frozen.model_dump(mode="json") == frozen_dict
    assert states["A"] == states["E"]
    expected = {"A": {}, "B": {"defense": 3}, "C": {"luck": 1}, "D": {"defense": 3, "luck": 1}, "E": {}}
    for label, gear in expected.items():
        assert states[label]["equipment"] == snapshots[label].equipment_bonus == gear
        assert states[label]["base"] == states["A"]["base"]
        assert states[label]["effective"] == {key: value + gear.get(key, 0) for key, value in states["A"]["base"].items()}
        assert snapshots[label].defense_base == 20  # Existing PvP keeps innate primary fields.
    assert snapshots["B"].armor_efficiency > snapshots["A"].armor_efficiency
    assert snapshots["C"].critical_chance_pct == snapshots["A"].critical_chance_pct + 1.5
    assert snapshots["C"].critical_resistance_pct == snapshots["A"].critical_resistance_pct + .3

    # Same legal inputs, battle identity, seed and tick; no forced hit/critical.
    attacker = _participant(combatant_id="b0", team_id="b", slot_index=0,
        hero_id=999001, user_id=999001, spawn_z_cm=50)
    armor_hits = []
    for tick in range(8):
        plain = _resolution(attacker, snapshots["A"], tick)
        armored = _resolution(attacker, snapshots["B"], tick)
        assert plain.hit_roll == armored.hit_roll and plain.crit_roll == armored.crit_roll
        if plain.hit and armored.hit:
            assert armored.final_damage < plain.final_damage
            armor_hits.append((plain.final_damage, armored.final_damage))
            break
    assert armor_hits, "Bounded matched fixture must demonstrate a real successful hit"
    target = attacker.model_copy(update={"critical_resistance_pct": 0.0})
    plain = _resolution(snapshots["A"], target, 0)
    with_artifact = _resolution(snapshots["C"], target, 0)
    assert with_artifact.crit_chance == pytest.approx(plain.crit_chance + .015)
    assert plain.hit_roll == with_artifact.hit_roll and plain.crit_roll == with_artifact.crit_roll
    print("MVP02_STAT_PROOF=" + json.dumps(dict(states=states, matched_armor_damage=armor_hits,
        artifact_runtime_crit_chance=[plain.crit_chance, with_artifact.crit_chance]), sort_keys=True))
