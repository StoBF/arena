from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.database.models.battle_room import (
    BattleRoom,
    BattleRoomMode,
    BattleRoomStatus,
    HeroOrder,
    HeroStance,
)
from app.database.models.hero import Hero, HeroRole, HeroStats
from app.database.models.perk import HeroPerk, Perk
from app.database.models.user import User
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.perk_modifiers import (
    apply_modifier_totals,
    build_perk_modifier_totals,
)
from app.services.combat_v2.roster_validation import validate_combat_v2_roster
from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.skill_compiler import compile_hero_skill
from app.services.combat_v2.skill_metadata_schema import (
    SkillMetadataValidationError,
    normalize_effect_scaling_metadata,
    normalize_skill_metadata,
)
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


async def _hero(
    async_session,
    *,
    owner_id: int,
    name: str,
    role: HeroRole = HeroRole.STRIKER,
    is_deleted: bool = False,
    health: int = 120,
    stamina: int = 90,
    defense: int = 20,
    vision: int = 11,
    speed: int = 12,
    agility: int = 13,
    luck: int = 7,
    willpower: int = 8,
) -> Hero:
    hero = Hero(
        owner_id=owner_id,
        name=name,
        primary_role=role,
        locale="en",
        is_deleted=is_deleted,
    )
    async_session.add(hero)
    await async_session.flush()
    async_session.add(
        HeroStats(
            hero_id=hero.id,
            health=health,
            stamina=stamina,
            defense=defense,
            vision=vision,
            speed=speed,
            agility=agility,
            luck=luck,
            willpower=willpower,
        )
    )
    await async_session.flush()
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
    status: BattleRoomStatus = BattleRoomStatus.planning,
    create_orders: bool = True,
) -> BattleRoom:
    room = BattleRoom(
        creator_id=creator_id,
        mode=mode,
        status=status,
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

    if create_orders:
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
        await async_session.flush()

    await async_session.commit()
    await async_session.refresh(room)
    return room


async def _rejected_room(session, expected_code, **roster):
    """Keep the original validator assertions on an uncommitted candidate.

    Stage 1 prevents persisting a conflicting room solely to exercise the
    validator. Verify the DB guard too; never disable it for these fixtures.
    """
    room = BattleRoom(**roster, status=BattleRoomStatus.planning)
    if session.get_bind().dialect.name == "postgresql":
        with pytest.raises(IntegrityError, match=expected_code):
            async with session.begin_nested():
                session.add(room)
                await session.flush()
    room.id = -1  # Validator input only. Never committed or reused as an actual room ID.
    return room


async def _attach_perk(
    async_session,
    *,
    hero_id: int,
    name: str,
    modifiers: dict[str, object],
    level: int = 1,
    payload_json: str | None = None,
) -> None:
    perk = Perk(
        name=f"{name}_{uuid4().hex[:8]}",
        description="test perk",
        modifiers=modifiers,
        affected=sorted(modifiers.keys()),
    )
    async_session.add(perk)
    await async_session.flush()
    async_session.add(
        HeroPerk(
            hero_id=hero_id,
            perk_id=perk.id,
            level=level,
            is_active=True,
            payload_json=payload_json,
        )
    )
    await async_session.commit()


def _snapshot(*, starting_hp: int | None = None, starting_stamina: int | None = None) -> CombatantSnapshot:
    data = {
        "combatant_id": "a-0-hero-1",
        "hero_id": 1,
        "user_id": 10,
        "team_id": "a",
        "slot_index": 0,
        "display_name": "Alpha",
        "primary_role": "STRIKER",
        "secondary_role": None,
        "health_base": 120,
        "stamina_base": 90,
        "defense_base": 20,
        "vision_base": 11,
        "speed_base": 12,
        "agility_base": 13,
        "luck_base": 7,
        "willpower_base": 8,
        "equipment_bonus": {},
        "perk_bonus": {},
        "max_hp": 189,
        "accuracy": 48,
        "evasion": 53,
        "critical_chance_pct": 18.1,
        "critical_resistance_pct": 15.1,
        "armor_efficiency": 0.28,
        "trauma_resistance_pct": 27.8,
        "recovery_speed": 33.4,
        "attack_power": 90,
        "move_speed_cm_per_tick": 37,
        "basic_attack_range_cm": 220,
        "basic_attack_interval_ticks": 9,
        "preferred_range_cm": 220,
        "occupancy_radius_cm": 60,
        "spawn_x_cm": 0,
        "spawn_z_cm": -1800,
        "spawn_facing_deg": 0,
        "order_stance": "attack",
        "order_primary_action": "basic_attack",
        "order_primary_target": None,
        "order_fallback_rule": None,
        "order_reactive_trigger": None,
        "team_directive": {},
        "trust_by_ally_combatant_id": {},
        "tag_codes": [],
        "passive_modifiers": {},
        "skills": [],
    }
    if starting_hp is not None:
        data["starting_hp"] = starting_hp
    if starting_stamina is not None:
        data["starting_stamina"] = starting_stamina
    return CombatantSnapshot(**data)


def _initial_state(participant: CombatantSnapshot) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=str(uuid4()),
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_hardening",
        snapshot_checksum=f"checksum-{uuid4().hex}",
        seed_fingerprint=f"seed-{uuid4().hex}",
        team_a_user_ids=[participant.user_id],
        team_b_user_ids=[],
        team_directives={"a": {}, "b": {}},
        participants=[participant],
        build_warnings=[],
    )


def _hero_skill_stub(
    *,
    skill_metadata: dict[str, object] | None = None,
    effect_scaling: dict[str, object] | None = None,
):
    effect_row = SimpleNamespace(
        id=301,
        effect_type="damage",
        effect_target="health",
        effect_value=18.0,
        effect_scaling_json=json.dumps(effect_scaling or {}),
    )
    catalog = SimpleNamespace(
        id=201,
        skill_code="hardening_strike",
        display_name="Hardening Strike",
        skill_family="COMBAT",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="CAST",
        stamina_cost_base=5,
        cooldown_base=1.5,
        duration_base=0.0,
        power_base=14,
        radius_base=0.0,
        requires_vision=True,
        is_interruptible=True,
        is_redirectable=False,
        control_tier=None,
        has_kill_trigger=False,
        metadata_json=json.dumps(skill_metadata or {}),
    )
    return SimpleNamespace(
        id=101,
        skill_code="hardening_strike",
        catalog_entry=catalog,
        source_type="GENERATION",
        slot_index=0,
        power_value=16,
        cooldown_value=1.0,
        stamina_cost_value=6,
        duration_value=0.0,
        radius_value=0.0,
        generation_level=1,
        cost_generation_level=1,
        upgrade_count=0,
        is_signature=False,
        payload_json=None,
        effects=[effect_row],
    )


@pytest.mark.asyncio
async def test_validate_combat_v2_roster_valid(async_session):
    user_a = await _user(async_session, "RosterValidA")
    user_b = await _user(async_session, "RosterValidB")
    hero_a = await _hero(async_session, owner_id=user_a.id, name="Roster Alpha")
    hero_b = await _hero(async_session, owner_id=user_b.id, name="Roster Beta")
    room = await _room(
        async_session,
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    result = await validate_combat_v2_roster(
        async_session,
        room=room,
        heroes_by_id={hero_a.id: hero_a, hero_b.id: hero_b},
        team_a_user_ids=[user_a.id],
        team_b_user_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    assert result.valid is True
    assert result.issues == ()


@pytest.mark.asyncio
async def test_validate_combat_v2_roster_rejects_invalid_ownership(async_session):
    user_a = await _user(async_session, "RosterOwnerA")
    user_b = await _user(async_session, "RosterOwnerB")
    user_c = await _user(async_session, "RosterOwnerC")
    hero_a = await _hero(async_session, owner_id=user_b.id, name="Wrong Owner")
    hero_b = await _hero(async_session, owner_id=user_c.id, name="Right Owner")
    room = await _rejected_room(
        async_session, "HERO_ACTIVITY_OWNER_CONFLICT",
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user_a.id],
        team_b_ids=[user_c.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    result = await validate_combat_v2_roster(
        async_session,
        room=room,
        heroes_by_id={hero_a.id: hero_a, hero_b.id: hero_b},
        team_a_user_ids=[user_a.id],
        team_b_user_ids=[user_c.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["hero_ownership_mismatch"]
    assert result.issues[0].hero_id == hero_a.id


@pytest.mark.asyncio
async def test_validate_combat_v2_roster_rejects_duplicate_hero(async_session):
    user = await _user(async_session, "RosterDup")
    hero = await _hero(async_session, owner_id=user.id, name="Duplicate Hero")
    room = await _rejected_room(
        async_session, "HERO_ACTIVITY_CONFLICT",
        creator_id=user.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user.id],
        team_b_ids=[user.id],
        team_a_hero_ids=[hero.id],
        team_b_hero_ids=[hero.id],
    )

    result = await validate_combat_v2_roster(
        async_session,
        room=room,
        heroes_by_id={hero.id: hero},
        team_a_user_ids=[user.id],
        team_b_user_ids=[user.id],
        team_a_hero_ids=[hero.id],
        team_b_hero_ids=[hero.id],
    )

    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["duplicate_hero_in_room"]


@pytest.mark.asyncio
async def test_validate_combat_v2_roster_rejects_hero_in_other_room(async_session):
    user_a = await _user(async_session, "RosterActiveA")
    user_b = await _user(async_session, "RosterActiveB")
    user_c = await _user(async_session, "RosterActiveC")
    hero_a = await _hero(async_session, owner_id=user_a.id, name="Shared Hero")
    hero_b = await _hero(async_session, owner_id=user_b.id, name="Target Hero")
    hero_c = await _hero(async_session, owner_id=user_c.id, name="Other Hero")
    other_room = await _room(
        async_session,
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user_a.id],
        team_b_ids=[user_c.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_c.id],
    )
    room = await _rejected_room(
        async_session, "HERO_ACTIVITY_CONFLICT", creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one, team_a_ids=[user_a.id], team_b_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id], team_b_hero_ids=[hero_b.id])

    result = await validate_combat_v2_roster(
        async_session,
        room=room,
        heroes_by_id={hero_a.id: hero_a, hero_b.id: hero_b},
        team_a_user_ids=[user_a.id],
        team_b_user_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["hero_assigned_to_other_active_room"]
    assert str(other_room.id) in result.issues[0].message


def test_combatant_snapshot_defaults_starting_resources():
    snapshot = _snapshot()

    assert snapshot.starting_hp == snapshot.max_hp
    assert snapshot.starting_stamina == snapshot.stamina_base


def test_runtime_factory_uses_explicit_starting_resources():
    snapshot = _snapshot(starting_hp=42, starting_stamina=17)
    state = _initial_state(snapshot)

    combatants_by_id, ordered_ids = CombatRuntimeFactory.create_runtime_roster(state)
    runtime = combatants_by_id[ordered_ids[0]]

    assert runtime.hp == 42
    assert runtime.stamina == 17


@pytest.mark.asyncio
async def test_snapshot_builder_populates_starting_resources_from_max_and_base(async_session):
    user_a = await _user(async_session, "SnapshotStartA")
    user_b = await _user(async_session, "SnapshotStartB")
    hero_a = await _hero(async_session, owner_id=user_a.id, name="Start Alpha")
    hero_b = await _hero(async_session, owner_id=user_b.id, name="Start Beta")
    room = await _room(
        async_session,
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    initial_state = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    participant_a = next(item for item in initial_state.participants if item.hero_id == hero_a.id)

    assert participant_a.starting_hp == participant_a.max_hp
    assert participant_a.starting_stamina == participant_a.stamina_base


def test_skill_metadata_schema_valid_metadata_passes():
    skill_metadata, skill_issues = normalize_skill_metadata(
        {
            "range_cm": "350",
            "cast_time_ticks": "3",
            "self_only": "true",
        }
    )
    effect_metadata, effect_issues = normalize_effect_scaling_metadata(
        {
            "duration_ticks": "5",
            "tick_interval_ticks": "2",
            "stack_policy": "Refresh",
            "control_type": "STUN",
        }
    )

    assert skill_metadata == {
        "cast_time_ticks": 3,
        "range_cm": 350,
        "self_only": True,
    }
    assert skill_issues == ()
    assert effect_metadata == {
        "control_type": "stun",
        "duration_ticks": 5,
        "stack_policy": "refresh",
        "tick_interval_ticks": 2,
    }
    assert effect_issues == ()


def test_skill_metadata_schema_unknown_key_warns_or_raises(caplog):
    caplog.set_level("WARNING", logger="app.services.combat_v2.skill_metadata_schema")

    metadata, issues = normalize_skill_metadata({"mystery_key": 1}, strict=False)

    assert metadata == {}
    assert [issue.code for issue in issues] == ["unknown_skill_metadata_key"]
    assert "combat_v2.skill_metadata_warning code=unknown_skill_metadata_key key=mystery_key" in caplog.text

    with pytest.raises(SkillMetadataValidationError, match="mystery_key"):
        normalize_skill_metadata({"mystery_key": 1}, strict=True)


def test_compile_hero_skill_missing_metadata_values_do_not_create_fake_behavior():
    hero_skill = _hero_skill_stub(
        skill_metadata={
            "range_cm": "",
            "cast_time_ticks": None,
        },
        effect_scaling={
            "duration_ticks": "",
            "tick_interval_ticks": "",
        },
    )

    compiled, warnings = compile_hero_skill(
        hero_skill=hero_skill,
        tick_rate=10,
        hero_id=77,
        strict_metadata=False,
    )

    assert warnings == []
    assert compiled.range_cm == 0
    assert compiled.cast_time_ticks == 0
    assert compiled.effects[0].duration_ticks == 0
    assert compiled.effects[0].tick_interval_ticks is None
    assert "range_cm" not in compiled.metadata
    assert "cast_time_ticks" not in compiled.metadata


def test_build_perk_modifier_totals_applies_allowed_modifiers_and_ignores_unknown():
    perk_rows = [
        SimpleNamespace(
            id=101,
            perk_id=201,
            level=1,
            is_active=True,
            payload_json=None,
            perk=SimpleNamespace(
                id=201,
                modifiers={
                    "health": 10,
                    "health_pct": 0.10,
                    "unknown_power": 999,
                },
            ),
        )
    ]

    totals = build_perk_modifier_totals(perk_rows, hero_id=1)
    adjusted = apply_modifier_totals(
        120.0,
        totals=totals,
        flat_keys=("health",),
        percent_keys=("health_pct",),
    )

    assert totals.flat_totals == {"health": 10.0}
    assert totals.percent_multipliers == {"health_pct": 1.1}
    assert [warning.code for warning in totals.warnings] == ["unknown_perk_modifier"]
    assert adjusted == pytest.approx(143.0)


def test_perk_modifier_stacking_is_deterministic():
    perk_rows = [
        SimpleNamespace(
            id=101,
            perk_id=201,
            level=1,
            is_active=True,
            payload_json=None,
            perk=SimpleNamespace(id=201, modifiers={"attack": 5, "attack_pct": 0.10}),
        ),
        SimpleNamespace(
            id=102,
            perk_id=202,
            level=1,
            is_active=True,
            payload_json=None,
            perk=SimpleNamespace(id=202, modifiers={"attack_pct": 0.20}),
        ),
    ]

    totals = build_perk_modifier_totals(perk_rows, hero_id=1)

    assert totals.flat_totals == {"attack": 5.0}
    assert totals.percent_multipliers == {"attack_pct": 1.32}
    assert apply_modifier_totals(
        100.0,
        totals=totals,
        flat_keys=("attack",),
        percent_keys=("attack_pct",),
    ) == pytest.approx(138.6)


@pytest.mark.asyncio
async def test_snapshot_builder_applies_perk_modifier_spec(async_session):
    user_a = await _user(async_session, "PerkBuildA")
    user_b = await _user(async_session, "PerkBuildB")
    hero_a = await _hero(async_session, owner_id=user_a.id, name="Perk Alpha")
    hero_b = await _hero(async_session, owner_id=user_b.id, name="Perk Beta")
    await _attach_perk(
        async_session,
        hero_id=hero_a.id,
        name="PerkAlpha",
        modifiers={
            "health": 10,
            "health_pct": 0.10,
            "attack": 5,
            "attack_pct": 0.10,
            "unknown_power": 9,
        },
    )
    room = await _room(
        async_session,
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id],
        team_b_hero_ids=[hero_b.id],
    )

    initial_state = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    participant_a = next(item for item in initial_state.participants if item.hero_id == hero_a.id)

    assert participant_a.perk_bonus == {
        "attack": 5.0,
        "attack_pct": pytest.approx(0.10),
        "health": 10.0,
        "health_pct": pytest.approx(0.10),
    }
    assert participant_a.max_hp == 212
    assert participant_a.attack_power == 15
    assert any("unknown_perk_modifier" in warning for warning in initial_state.build_warnings)
