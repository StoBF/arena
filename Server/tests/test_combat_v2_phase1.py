from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from app.database.models.battle_room import (
    BattleRoom,
    BattleRoomMode,
    BattleRoomStatus,
    HeroOrder,
    HeroStance,
)
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleParticipant,
    CombatV2ReplayManifest,
)
from app.database.models.hero import (
    CastType,
    Hero,
    HeroRole,
    HeroSkill,
    HeroStats,
    SkillFamily,
    SkillSourceType,
    SkillsCatalog,
    TargetTeam,
    TargetType,
)
from app.database.models.user import User
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import (
    CombatV2ConsistencyError,
    CombatV2DuplicateBattleError,
    CombatV2PersistenceError,
    CombatV2PersistenceService,
)
from app.services.combat_v2.room_bridge import CombatV2RoomBridge
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder


async def _user(async_session, label: str) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        username=f"{label}_{suffix}",
        email=f"{label}_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(user)
    await async_session.flush()
    return user


async def _hero_with_stats(
    async_session,
    *,
    owner_id: int,
    name: str,
    role: HeroRole = HeroRole.STRIKER,
    skill_code: str | None = None,
    missing_effect_rows: bool = False,
) -> Hero:
    hero = Hero(
        owner_id=owner_id,
        name=name,
        primary_role=role,
        locale="en",
    )
    async_session.add(hero)
    await async_session.flush()

    async_session.add(
        HeroStats(
            hero_id=hero.id,
            health=120,
            stamina=90,
            defense=20,
            vision=11,
            speed=12,
            agility=13,
            luck=7,
            willpower=8,
        )
    )

    if skill_code is not None:
        catalog = SkillsCatalog(
            skill_code=skill_code,
            display_name=f"{skill_code} display",
            skill_family=SkillFamily.COMBAT,
            target_type=TargetType.SINGLE,
            target_team=TargetTeam.ENEMY,
            cast_type=CastType.INSTANT,
            stamina_cost_base=5,
            cooldown_base=1.5,
            duration_base=0.0,
            power_base=14,
            radius_base=0.0,
        )
        async_session.add(catalog)
        await async_session.flush()
        async_session.add(
            HeroSkill(
                hero_id=hero.id,
                skill_code=skill_code,
                source_type=SkillSourceType.GENERATION,
                slot_index=0,
                power_value=16,
                cooldown_value=1.0,
                stamina_cost_value=6,
                duration_value=0.0,
                radius_value=0.0,
                is_signature=True,
            )
        )
        await async_session.flush()
        if not missing_effect_rows:
            from app.database.models.hero import HeroSkillEffect

            skill_row = (
                await async_session.execute(
                    select(HeroSkill).where(
                        HeroSkill.hero_id == hero.id,
                        HeroSkill.skill_code == skill_code,
                    )
                )
            ).scalars().first()
            async_session.add(
                HeroSkillEffect(
                    hero_skill_id=skill_row.id,
                    effect_type="damage",
                    effect_target="health",
                    effect_value=18.0,
                )
            )

    await async_session.commit()
    await async_session.refresh(hero)
    return hero


async def _room(
    async_session,
    *,
    creator_id: int,
    mode: BattleRoomMode,
    team_a_ids: list[int],
    team_b_ids: list[int],
    team_a_hero_ids: list[int],
    team_b_hero_ids: list[int],
) -> BattleRoom:
    room = BattleRoom(
        creator_id=creator_id,
        mode=mode,
        status=BattleRoomStatus.planning,
        team_a_ids=team_a_ids,
        team_b_ids=team_b_ids,
        team_a_hero_ids=team_a_hero_ids,
        team_b_hero_ids=team_b_hero_ids,
        team_a_directives={"priority_target": str(team_b_hero_ids[0])} if team_b_hero_ids else {},
        team_b_directives={"priority_target": str(team_a_hero_ids[0])} if team_a_hero_ids else {},
        team_a_captain_user_id=team_a_ids[0] if team_a_ids else None,
        team_b_captain_user_id=team_b_ids[0] if team_b_ids else None,
        team_a_plan_version=1,
        team_b_plan_version=1,
        ready_a=[],
        ready_b=[],
    )
    async_session.add(room)
    await async_session.flush()

    for hero_id, user_id in zip(team_a_hero_ids, team_a_ids):
        async_session.add(
            HeroOrder(
                room_id=room.id,
                user_id=user_id,
                hero_id=hero_id,
                stance=HeroStance.attack,
                primary_action="basic_attack",
                primary_target=str(team_b_hero_ids[0]) if team_b_hero_ids else None,
            )
        )
    for hero_id, user_id in zip(team_b_hero_ids, team_b_ids):
        async_session.add(
            HeroOrder(
                room_id=room.id,
                user_id=user_id,
                hero_id=hero_id,
                stance=HeroStance.attack,
                primary_action="basic_attack",
                primary_target=str(team_a_hero_ids[0]) if team_a_hero_ids else None,
            )
        )

    await async_session.commit()
    await async_session.refresh(room)
    return room


def _participant(
    *,
    battle_uuid: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=f"{team_id}-{slot_index}-hero-{hero_id}",
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=f"Hero {hero_id}",
        primary_role="STRIKER",
        secondary_role=None,
        health_base=120,
        stamina_base=90,
        defense_base=20,
        vision_base=11,
        speed_base=12,
        agility_base=13,
        luck_base=7,
        willpower_base=8,
        equipment_bonus={},
        perk_bonus={},
        max_hp=189,
        accuracy=48,
        evasion=53,
        critical_chance_pct=18.1,
        critical_resistance_pct=15.1,
        armor_efficiency=0.28,
        trauma_resistance_pct=27.8,
        recovery_speed=33.4,
        attack_power=90,
        move_speed_cm_per_tick=37,
        basic_attack_range_cm=220,
        basic_attack_interval_ticks=9,
        preferred_range_cm=220,
        occupancy_radius_cm=60,
        spawn_x_cm=-975 if team_id == "a" else 975,
        spawn_z_cm=0,
        spawn_facing_deg=90 if team_id == "a" else 270,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={"battle_uuid": battle_uuid},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


def _initial_state(
    *,
    battle_uuid: str,
    room_id: int = 1,
    participants: list[CombatantSnapshot] | None = None,
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    roster = participants or [
        _participant(
            battle_uuid=battle_uuid,
            team_id="a",
            slot_index=0,
            hero_id=101,
            user_id=201,
        ),
        _participant(
            battle_uuid=battle_uuid,
            team_id="b",
            slot_index=0,
            hero_id=102,
            user_id=202,
        ),
    ]
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=room_id,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase1",
        snapshot_checksum=snapshot_checksum or f"checksum-{battle_uuid}",
        seed_fingerprint=seed_fingerprint or f"seed-{battle_uuid}",
        team_a_user_ids=[201],
        team_b_user_ids=[202],
        team_directives={"a": {}, "b": {}},
        participants=roster,
        build_warnings=[],
    )


def _manifest(
    initial_state: InitialBattleState,
    *,
    status: str = "prepared",
    event_count: int = 0,
    checkpoint_ticks: list[int] | None = None,
) -> ReplayManifest:
    return ReplayManifest(
        battle_uuid=initial_state.battle_uuid,
        room_id=initial_state.room_id,
        mode=initial_state.mode,
        arena_id=initial_state.arena_id,
        sim_version=initial_state.sim_version,
        event_schema_version=initial_state.event_schema_version,
        tick_rate=initial_state.tick_rate,
        seed_fingerprint=initial_state.seed_fingerprint,
        snapshot_checksum=initial_state.snapshot_checksum,
        initial_state=initial_state,
        summary=BattleSummary(
            battle_uuid=initial_state.battle_uuid,
            status=status,
            total_ticks=0,
            total_events=0,
        ),
        event_count=event_count,
        checkpoint_ticks=checkpoint_ticks or [],
        presentation_defaults={"camera": "auto"},
    )


@pytest.mark.asyncio
async def test_snapshot_builder_deterministic_one_v_one(async_session):
    ua = await _user(async_session, "cv2snapa")
    ub = await _user(async_session, "cv2snapb")
    ha = await _hero_with_stats(
        async_session,
        owner_id=ua.id,
        name="SnapA",
        skill_code=f"snap_skill_{uuid4().hex[:8]}",
        missing_effect_rows=True,
    )
    hb = await _hero_with_stats(async_session, owner_id=ub.id, name="SnapB")
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],
        team_b_ids=[ub.id],
        team_a_hero_ids=[ha.id],
        team_b_hero_ids=[hb.id],
    )

    builder = CombatSnapshotBuilder(async_session)
    first = await builder.build_room_battle_snapshot(room.id)
    second = await builder.build_room_battle_snapshot(room.id)

    assert [p.hero_id for p in first.participants] == [ha.id, hb.id]
    assert [p.combatant_id for p in first.participants] == [
        f"a-0-hero-{ha.id}",
        f"b-0-hero-{hb.id}",
    ]
    assert first.snapshot_checksum == second.snapshot_checksum
    assert first.seed_fingerprint == second.seed_fingerprint
    assert first.arena_id == "signal_ring_v1"
    assert first.participants[0].spawn_x_cm == -650
    assert first.participants[0].spawn_z_cm == 0
    assert first.participants[0].spawn_facing_deg == 0
    assert first.participants[1].spawn_x_cm == 650
    assert first.participants[1].spawn_z_cm == 0
    assert first.participants[1].spawn_facing_deg == 180
    legacy = await CombatSnapshotBuilder(async_session, arena_id="arena_skirmish_v2").build_room_battle_snapshot(room.id)
    assert [(p.spawn_x_cm, p.spawn_z_cm, p.spawn_facing_deg) for p in legacy.participants] == [
        (-2100, 0, 90), (2100, 0, 270),
    ]
    assert any("skill_missing_effect_rows" in warning for warning in first.build_warnings)


@pytest.mark.asyncio
async def test_snapshot_builder_loads_generated_fireball_and_traces_candidate(async_session):
    ua = await _user(async_session, "cv2firea")
    ub = await _user(async_session, "cv2fireb")
    skill_code = f"fireball_{uuid4().hex[:8]}"
    ha = await _hero_with_stats(
        async_session,
        owner_id=ua.id,
        name="FireA",
        role=HeroRole.CONTROLLER,
        skill_code=skill_code,
        missing_effect_rows=True,
    )
    hb = await _hero_with_stats(async_session, owner_id=ub.id, name="FireB")
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],
        team_b_ids=[ub.id],
        team_a_hero_ids=[ha.id],
        team_b_hero_ids=[hb.id],
    )

    initial_state = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    caster = initial_state.participants[0]
    assert caster.skills
    assert caster.skills[0].skill_code == skill_code
    assert caster.skills[0].effects
    diagnostics = caster.snapshot_diagnostics
    assert diagnostics["hero_id"] == ha.id
    assert diagnostics["skills_loaded"][0]["skill_code"] == skill_code
    assert diagnostics["skills_expected_from_catalog"][0]["skill_code"] == skill_code
    assert diagnostics["skills_compile_errors"]
    assert diagnostics["perks_loaded"] == []
    assert diagnostics["perks_compile_errors"] == []
    assert diagnostics["hero_order_loaded"] is True

    close_participants = [
        initial_state.participants[0].model_copy(
            update={
                # Translate both points by -650 cm. Keep the 900 cm gap,
                # but put both full footprints inside the authored map.
                "spawn_x_cm": -650,
                "spawn_z_cm": 0,
                "vision_range_cm": 5000,
            }
        ),
        initial_state.participants[1].model_copy(
            update={
                "spawn_x_cm": 250,
                "spawn_z_cm": 0,
                "vision_range_cm": 5000,
            }
        ),
    ]
    close_state = initial_state.model_copy(update={"participants": close_participants})
    result = run_battle(close_state, max_ticks=2, enable_decision_trace=True)
    rows = result.decision_trace.to_dict()["rows"]
    candidates = [
        candidate
        for row in rows
        if row["actor"] == caster.combatant_id
        for candidate in row.get("skill_candidates", [])
    ]
    assert any(candidate["skill_code"] == skill_code for candidate in candidates)
    for candidate in candidates:
        if candidate["skill_code"] == skill_code and candidate.get("rejected_reason") is not None:
            assert candidate["rejected_reason"] in {
                "out_of_range",
                "not_enough_stamina",
                "cooldown",
                "no_target",
                "projectile_line_blocked",
                "no_vision",
                "lower_score_than_basic",
                "lower_score_than_selected",
            }


@pytest.mark.asyncio
async def test_snapshot_builder_assigns_stable_five_v_five_spawns(async_session):
    ua = await _user(async_session, "cv2fivea")
    ub = await _user(async_session, "cv2fiveb")
    team_a = [
        await _hero_with_stats(async_session, owner_id=ua.id, name=f"FiveA{i}")
        for i in range(5)
    ]
    team_b = [
        await _hero_with_stats(async_session, owner_id=ub.id, name=f"FiveB{i}")
        for i in range(5)
    ]
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.five_v_five,
        team_a_ids=[ua.id] * 5,
        team_b_ids=[ub.id] * 5,
        team_a_hero_ids=[hero.id for hero in team_a],
        team_b_hero_ids=[hero.id for hero in team_b],
    )

    state = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    assert state.arena_id == "relay_station_v1"

    expected = [
        ("a", 0, -1300, 0),
        ("a", 1, -1300, -164),
        ("a", 2, -1300, 164),
        ("a", 3, -1300, -328),
        ("a", 4, -1300, 328),
        ("b", 0, 1300, 0),
        ("b", 1, 1300, -164),
        ("b", 2, 1300, 164),
        ("b", 3, 1300, -328),
        ("b", 4, 1300, 328),
    ]
    assert [
        (p.team_id, p.slot_index, p.spawn_x_cm, p.spawn_z_cm)
        for p in state.participants
    ] == expected


@pytest.mark.asyncio
async def test_snapshot_builder_same_room_assignment_remains_valid(async_session):
    ua = await _user(async_session, "cv2fallbacka")
    ub = await _user(async_session, "cv2fallbackb")
    ha = await _hero_with_stats(async_session, owner_id=ua.id, name="FallbackA")
    hb = await _hero_with_stats(async_session, owner_id=ub.id, name="FallbackB")
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],
        team_b_ids=[ub.id],
        team_a_hero_ids=[ha.id],
        team_b_hero_ids=[hb.id],
    )

    builder = CombatSnapshotBuilder(async_session)
    state = await builder.build_room_battle_snapshot(room.id)

    assert state.room_id == room.id
    assert [participant.hero_id for participant in state.participants] == [ha.id, hb.id]


@pytest.mark.asyncio
async def test_persistence_service_writes_prepared_battle_package(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial)

    result = await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial,
        manifest=manifest,
    )

    assert result.battle.battle_uuid == initial.battle_uuid
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == initial.battle_uuid)
        )
    ).scalars().first()
    participants = list(
        (
            await async_session.execute(
                select(CombatV2BattleParticipant).where(
                    CombatV2BattleParticipant.battle_id == battle.id
                )
            )
        ).scalars().all()
    )
    manifest_row = (
        await async_session.execute(
            select(CombatV2ReplayManifest).where(
                CombatV2ReplayManifest.battle_id == battle.id
            )
        )
    ).scalars().first()

    assert battle is not None
    assert len(participants) == 2
    assert manifest_row is not None
    assert isinstance(battle.summary_json, dict)
    assert isinstance(participants[0].snapshot_json, dict)
    assert isinstance(manifest_row.initial_state_json, dict)
    assert isinstance(manifest_row.manifest_json, dict)
    assert manifest_row.initial_state_json["battle_uuid"] == initial.battle_uuid
    assert manifest_row.manifest_json["summary"]["status"] == "prepared"


@pytest.mark.asyncio
async def test_persistence_service_duplicate_battle_uuid_fails_clearly(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial)
    service = CombatV2PersistenceService(async_session)

    await service.create_prepared_battle_package(initial_state=initial, manifest=manifest)

    with pytest.raises(CombatV2DuplicateBattleError):
        await service.create_prepared_battle_package(initial_state=initial, manifest=manifest)


@pytest.mark.asyncio
async def test_persistence_service_enforces_manifest_uniqueness(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial)
    service = CombatV2PersistenceService(async_session)

    battle = await service.create_prepared_battle(initial_state=initial, summary=manifest.summary)
    await service.create_replay_manifest(battle=battle, manifest=manifest)

    with pytest.raises(CombatV2PersistenceError):
        await service.create_replay_manifest(battle=battle, manifest=manifest)


@pytest.mark.asyncio
async def test_persistence_service_enforces_participant_uniqueness(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial)
    service = CombatV2PersistenceService(async_session)

    battle = await service.create_prepared_battle(initial_state=initial, summary=manifest.summary)
    await service.create_participants(battle=battle, participants=initial.participants)

    with pytest.raises(CombatV2PersistenceError):
        await service.create_participants(battle=battle, participants=initial.participants)


@pytest.mark.asyncio
async def test_persistence_service_rejects_invalid_prepared_manifest(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    bad_manifest = _manifest(initial, event_count=1)

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2PersistenceService(async_session).create_prepared_battle_package(
            initial_state=initial,
            manifest=bad_manifest,
        )


@pytest.mark.asyncio
async def test_persistence_service_rejects_manifest_state_mismatch(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    mismatched_initial = initial.model_copy(update={"snapshot_checksum": f"other-{uuid4().hex}"})
    bad_manifest = _manifest(initial).model_copy(update={"initial_state": mismatched_initial})

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2PersistenceService(async_session).create_prepared_battle_package(
            initial_state=initial,
            manifest=bad_manifest,
        )


@pytest.mark.asyncio
async def test_persistence_duplicate_failure_does_not_poison_session(async_session):
    service = CombatV2PersistenceService(async_session)
    initial_one = _initial_state(battle_uuid=str(uuid4()))
    manifest_one = _manifest(initial_one)
    initial_two = _initial_state(
        battle_uuid=str(uuid4()),
        snapshot_checksum=f"checksum-{uuid4().hex}",
        seed_fingerprint=f"seed-{uuid4().hex}",
    )
    manifest_two = _manifest(initial_two)

    await service.create_prepared_battle_package(initial_state=initial_one, manifest=manifest_one)
    with pytest.raises(CombatV2DuplicateBattleError):
        await service.create_prepared_battle_package(initial_state=initial_one, manifest=manifest_one)

    await service.create_prepared_battle_package(initial_state=initial_two, manifest=manifest_two)

    count = (
        await async_session.execute(select(func.count()).select_from(CombatV2Battle))
    ).scalar_one()
    assert count >= 2


@pytest.mark.asyncio
async def test_persistence_service_nested_transaction_remains_usable(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial)
    suffix = uuid4().hex[:8]

    async with async_session.begin():
        result = await CombatV2PersistenceService(async_session).create_prepared_battle_package(
            initial_state=initial,
            manifest=manifest,
        )
        async_session.add(
            User(
                username=f"cv2_nested_{suffix}",
                email=f"cv2_nested_{suffix}@example.com",
                balance=Decimal("250"),
                reserved=Decimal("0"),
            )
        )

    persisted_battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == result.battle.battle_uuid)
        )
    ).scalars().first()
    persisted_user = (
        await async_session.execute(
            select(User).where(User.email == f"cv2_nested_{suffix}@example.com")
        )
    ).scalars().first()

    assert persisted_battle is not None
    assert persisted_user is not None


@pytest.mark.asyncio
async def test_room_bridge_prepares_and_persists_battle(async_session):
    ua = await _user(async_session, "cv2bridgea")
    ub = await _user(async_session, "cv2bridgeb")
    ha = await _hero_with_stats(async_session, owner_id=ua.id, name="BridgeA")
    hb = await _hero_with_stats(async_session, owner_id=ub.id, name="BridgeB")
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],
        team_b_ids=[ub.id],
        team_a_hero_ids=[ha.id],
        team_b_hero_ids=[hb.id],
    )

    manifest = await CombatV2RoomBridge(async_session).prepare_room_battle(room.id)

    assert manifest.summary.status == "prepared"
    assert manifest.event_count == 0
    assert manifest.checkpoint_ticks == []
    assert manifest.initial_state.battle_uuid == manifest.battle_uuid
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == manifest.battle_uuid)
        )
    ).scalars().first()
    manifest_row = (
        await async_session.execute(
            select(CombatV2ReplayManifest).where(
                CombatV2ReplayManifest.battle_uuid == manifest.battle_uuid
            )
        )
    ).scalars().first()
    battle_count = (
        await async_session.execute(select(func.count()).select_from(CombatV2Battle))
    ).scalar_one()
    participant_count = (
        await async_session.execute(select(func.count()).select_from(CombatV2BattleParticipant))
    ).scalar_one()
    assert battle is not None
    assert manifest_row is not None
    assert battle_count >= 1
    assert participant_count >= 2
    assert manifest_row.initial_state_json == manifest.initial_state.model_dump(mode="json")
    assert manifest_row.manifest_json == manifest.model_dump(mode="json")


@pytest.mark.asyncio
async def test_room_bridge_uses_snapshot_builder_and_persistence_service(async_session):
    initial = _initial_state(battle_uuid=str(uuid4()))

    with patch(
        "app.services.combat_v2.room_bridge.CombatSnapshotBuilder.build_room_battle_snapshot",
        new=AsyncMock(return_value=initial),
    ) as build_snapshot, patch(
        "app.services.combat_v2.room_bridge.CombatV2PersistenceService.create_prepared_battle_package",
        new=AsyncMock(return_value=SimpleNamespace()),
    ) as persist_package:
        manifest = await CombatV2RoomBridge(async_session).prepare_room_battle(77)

    build_snapshot.assert_awaited_once()
    persist_package.assert_awaited_once()
    assert persist_package.await_args.kwargs["initial_state"] == initial
    assert persist_package.await_args.kwargs["manifest"] == manifest
    assert manifest.summary.status == "prepared"
    assert manifest.event_count == 0
    assert manifest.checkpoint_ticks == []


@pytest.mark.asyncio
async def test_room_bridge_retry_for_same_room_does_not_duplicate_battle(async_session):
    ua = await _user(async_session, "cv2retrya")
    ub = await _user(async_session, "cv2retryb")
    ha = await _hero_with_stats(async_session, owner_id=ua.id, name="RetryA")
    hb = await _hero_with_stats(async_session, owner_id=ub.id, name="RetryB")
    room = await _room(
        async_session,
        creator_id=ua.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],
        team_b_ids=[ub.id],
        team_a_hero_ids=[ha.id],
        team_b_hero_ids=[hb.id],
    )
    bridge = CombatV2RoomBridge(async_session)

    first = await bridge.prepare_room_battle(room.id)
    with pytest.raises(CombatV2DuplicateBattleError):
        await bridge.prepare_room_battle(room.id)

    count = (
        await async_session.execute(
            select(func.count()).select_from(CombatV2Battle).where(
                CombatV2Battle.battle_uuid == first.battle_uuid
            )
        )
    ).scalar_one()
    assert count == 1
