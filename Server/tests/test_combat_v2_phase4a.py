"""Combat V2 Phase 4A persistence and replay regression tests."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2BattleParticipant,
    CombatV2ReplayManifest,
)
from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import (
    CombatV2ConsistencyError,
    CombatV2PersistenceService,
)
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService,
)


def _effect(
    *,
    effect_row_id: int,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 0.0,
    duration_ticks: int = 0,
    tick_interval_ticks: int | None = None,
    stack_policy: str = "refresh",
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        tick_interval_ticks=tick_interval_ticks,
        stack_policy=stack_policy,
        payload=payload or {},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    target_team: str = "ENEMY",
    target_type: str = "SINGLE",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 0,
    stamina_cost: int = 0,
    range_cm: int = 500,
    base_power: int = 0,
    slot_index: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code,
        family="combat",
        slot_index=slot_index,
        source_type="hero_skill",
        target_type=target_type,
        target_team=target_team,
        cast_type="CAST" if cast_time_ticks > 0 else "INSTANT",
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=cooldown_ticks,
        stamina_cost=stamina_cost,
        range_cm=range_cm,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=list(effects),
        metadata={},
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    skills: list[CompiledSkill],
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    attack_power: int = 5,
    move_speed_cm_per_tick: int = 100,
    basic_attack_range_cm: int = 100,
    max_hp: int = 60,
    stamina_base: int = 50,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=stamina_base,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        accuracy=0,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=1,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=list(skills),
    )


def _rich_initial_state(
    *,
    battle_uuid: str,
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    battle_cry = _skill(
        skill_instance_id=1,
        skill_code="battle_cry",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=5,
                duration_ticks=4,
            )
        ],
        target_team="ALLY",
        target_type="SELF",
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=0,
        slot_index=0,
    )
    arc_bolt = _skill(
        skill_instance_id=2,
        skill_code="arc_bolt",
        effects=[_effect(effect_row_id=2, effect_type="damage", magnitude=4)],
        cooldown_ticks=99,
        range_cm=500,
        base_power=4,
        slot_index=1,
    )
    renew = _skill(
        skill_instance_id=3,
        skill_code="renew",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="heal",
                magnitude=3,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        target_team="ALLY",
        target_type="SELF",
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=0,
        slot_index=0,
    )
    stun_blast = _skill(
        skill_instance_id=4,
        skill_code="stun_blast",
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=4)],
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=300,
        slot_index=0,
    )
    charged_bolt = _skill(
        skill_instance_id=5,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=1, effect_type="damage", magnitude=7)],
        cast_time_ticks=1,
        cooldown_ticks=99,
        stamina_cost=7,
        range_cm=300,
        base_power=7,
        slot_index=0,
    )
    poison = _skill(
        skill_instance_id=6,
        skill_code="poison",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=2,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=500,
        slot_index=0,
    )

    participants = [
        _participant(
            combatant_id="a0",
            team_id="a",
            slot_index=0,
            hero_id=101,
            user_id=201,
            skills=[battle_cry, arc_bolt],
            spawn_x_cm=0,
            spawn_z_cm=0,
            attack_power=6,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=40,
            stamina_base=6,
        ).model_copy(update={"accuracy": 1000}),
        _participant(
            combatant_id="a1",
            team_id="a",
            slot_index=1,
            hero_id=102,
            user_id=202,
            skills=[renew],
            spawn_x_cm=0,
            spawn_z_cm=40,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=20,
            stamina_base=6,
        ),
        _participant(
            combatant_id="a2",
            team_id="a",
            slot_index=2,
            hero_id=103,
            user_id=203,
            skills=[stun_blast],
            spawn_x_cm=0,
            spawn_z_cm=0,
            attack_power=0,
            move_speed_cm_per_tick=100,
            basic_attack_range_cm=0,
            max_hp=30,
            stamina_base=6,
        ),
        _participant(
            combatant_id="b0",
            team_id="b",
            slot_index=0,
            hero_id=104,
            user_id=204,
            skills=[charged_bolt],
            spawn_x_cm=0,
            spawn_z_cm=200,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=30,
            stamina_base=50,
        ).model_copy(update={"initiative": 100, "accuracy": 1000}),
        _participant(
            combatant_id="b2",
            team_id="b",
            slot_index=2,
            hero_id=106,
            user_id=206,
            skills=[poison],
            spawn_x_cm=200,
            spawn_z_cm=60,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=25,
            stamina_base=6,
        ),
    ]

    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="skirmish",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase4a",
        snapshot_checksum=snapshot_checksum or f"checksum-{battle_uuid}",
        seed_fingerprint=seed_fingerprint or f"seed-{battle_uuid}",
        team_a_user_ids=[201, 202, 203],
        team_b_user_ids=[204, 206],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _prepared_manifest(initial_state: InitialBattleState) -> ReplayManifest:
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
            status="prepared",
            total_ticks=0,
            total_events=0,
        ),
        event_count=0,
        checkpoint_ticks=[],
        presentation_defaults={},
    )


async def _prepare_battle_package(async_session, initial_state: InitialBattleState) -> ReplayManifest:
    manifest = _prepared_manifest(initial_state)
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=manifest,
    )
    return manifest


async def _battle_rows(async_session, battle_uuid: str):
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    manifest_row = None
    events: list[CombatV2BattleEvent] = []
    checkpoints: list[CombatV2BattleCheckpoint] = []
    if battle is not None:
        manifest_row = (
            await async_session.execute(
                select(CombatV2ReplayManifest).where(
                    CombatV2ReplayManifest.battle_id == battle.id
                )
            )
        ).scalars().first()
        events = list(
            (
                await async_session.execute(
                    select(CombatV2BattleEvent)
                    .where(CombatV2BattleEvent.battle_id == battle.id)
                    .order_by(CombatV2BattleEvent.seq)
                )
            ).scalars().all()
        )
        checkpoints = list(
            (
                await async_session.execute(
                    select(CombatV2BattleCheckpoint)
                    .where(CombatV2BattleCheckpoint.battle_id == battle.id)
                    .order_by(CombatV2BattleCheckpoint.tick, CombatV2BattleCheckpoint.seq_after)
                )
            ).scalars().all()
        )
    return battle, manifest_row, events, checkpoints


async def _wipe_battle(async_session, battle_uuid: str) -> None:
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    if battle is None:
        return
    await async_session.execute(
        delete(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleParticipant).where(CombatV2BattleParticipant.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2Battle).where(CombatV2Battle.id == battle.id)
    )
    await async_session.commit()
    async_session.expire_all()


def _event_signature_from_rows(rows: list[CombatV2BattleEvent]) -> list[tuple]:
    return [
        (
            int(row.seq),
            int(row.tick),
            int(row.time_ms),
            str(row.phase),
            str(row.event_type),
            row.actor_combatant_id,
            row.primary_target_combatant_id,
            row.position_x_cm,
            row.position_z_cm,
            row.facing_deg,
            int(row.importance),
            list(row.target_ids_json),
            list(row.cinematic_tags_json),
            dict(row.presentation_hints_json),
            dict(row.payload_json),
        )
        for row in rows
    ]


def _event_signature_from_result(result) -> list[tuple]:
    return [
        (
            int(event.seq),
            int(event.tick),
            int(event.time_ms),
            str(event.phase),
            event.event_type.value,
            event.actor_combatant_id,
            event.target_ids[0] if event.target_ids else None,
            event.position_x_cm,
            event.position_z_cm,
            event.facing_deg,
            int(event.importance),
            list(event.target_ids),
            list(event.cinematic_tags),
            dict(event.presentation_hints),
            dict(event.payload),
        )
        for event in result.simulation_result.events
    ]


def _stable_json(value):
    return json.loads(json.dumps(value, sort_keys=True))


def _checkpoint_signature(rows: list[CombatV2BattleCheckpoint]) -> list[dict]:
    return [
        {
            "tick": int(row.tick),
            "seq_after": int(row.seq_after),
            "combatant_states_json": _stable_json(row.combatant_states_json),
            "arena_state_json": _stable_json(row.arena_state_json),
            "metadata_json": _stable_json(row.metadata_json),
        }
        for row in rows
    ]


def _state_by_id(states: list[dict], combatant_id: str) -> dict:
    return next(state for state in states if state["combatant_id"] == combatant_id)


def _normalize_cooldown_map(mapping: dict) -> dict[str, int]:
    return {str(key): int(value) for key, value in mapping.items()}


def _normalize_combatant_states(states: list[dict]) -> list[dict]:
    normalized: list[dict] = []
    for state in states:
        copied = _stable_json(state)
        copied["cooldowns_until_tick"] = _normalize_cooldown_map(
            copied.get("cooldowns_until_tick", {})
        )
        normalized.append(copied)
    return normalized


@pytest.mark.asyncio
async def test_simulation_persistence_persists_rich_event_stream_and_completed_manifest(async_session):
    initial = _rich_initial_state(battle_uuid=str(uuid4()))
    await _prepare_battle_package(async_session, initial)

    result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial,
        max_ticks=8,
    )
    battle, manifest_row, events, checkpoints = await _battle_rows(async_session, initial.battle_uuid)
    stored_manifest = ReplayManifest.model_validate(manifest_row.manifest_json)

    assert battle is not None
    assert manifest_row is not None
    assert battle.status == "completed"
    assert battle.winner_team == result.simulation_result.winner_team
    assert battle.total_ticks == result.simulation_result.total_ticks
    assert battle.total_events == result.simulation_result.total_events
    assert [int(row.seq) for row in events] == list(range(result.simulation_result.total_events))
    assert _event_signature_from_rows(events) == _event_signature_from_result(result)
    assert [int(row.tick) for row in checkpoints] == [0, result.simulation_result.total_ticks]
    assert [int(row.seq_after) for row in checkpoints] == [0, result.simulation_result.total_events]

    required_types = {
        CombatV2EventType.SKILL_CAST_START.value,
        CombatV2EventType.SKILL_CAST_COMMIT.value,
        CombatV2EventType.SKILL_CAST_END.value,
        CombatV2EventType.SKILL_INTERRUPTED.value,
        CombatV2EventType.STAMINA_SPENT.value,
        CombatV2EventType.COOLDOWN_STARTED.value,
        CombatV2EventType.BUFF_APPLIED.value,
        CombatV2EventType.BUFF_REFRESHED.value,
        CombatV2EventType.BUFF_EXPIRED.value,
        CombatV2EventType.DEBUFF_APPLIED.value,
        CombatV2EventType.DEBUFF_REFRESHED.value,
        CombatV2EventType.DEBUFF_EXPIRED.value,
        CombatV2EventType.CONTROL_APPLIED.value,
        CombatV2EventType.CONTROL_REFRESHED.value,
        CombatV2EventType.CONTROL_EXPIRED.value,
    }
    persisted_types = {str(row.event_type) for row in events}
    assert required_types.issubset(persisted_types)

    periodic_damage_rows = [
        row
        for row in events
        if row.event_type == CombatV2EventType.DAMAGE.value
        and row.payload_json.get("source_kind") == "periodic"
    ]
    periodic_heal_rows = [
        row
        for row in events
        if row.event_type == CombatV2EventType.HEAL.value
        and row.payload_json.get("source_kind") == "periodic"
    ]
    effect_rows = [
        row
        for row in events
        if row.event_type
        in {
            CombatV2EventType.BUFF_APPLIED.value,
            CombatV2EventType.BUFF_REFRESHED.value,
            CombatV2EventType.BUFF_EXPIRED.value,
            CombatV2EventType.DEBUFF_APPLIED.value,
            CombatV2EventType.DEBUFF_REFRESHED.value,
            CombatV2EventType.DEBUFF_EXPIRED.value,
            CombatV2EventType.CONTROL_APPLIED.value,
            CombatV2EventType.CONTROL_REFRESHED.value,
            CombatV2EventType.CONTROL_EXPIRED.value,
        }
    ]
    interrupt_row = next(
        row for row in events if row.event_type == CombatV2EventType.SKILL_INTERRUPTED.value
    )

    assert periodic_damage_rows
    assert periodic_heal_rows
    assert effect_rows
    assert all(row.payload_json["source_kind"] == "periodic" for row in periodic_damage_rows)
    assert all(row.payload_json["source_skill_id"] == 6 for row in periodic_damage_rows)
    assert all(row.payload_json["source_skill_code"] == "poison" for row in periodic_damage_rows)
    assert all(row.payload_json["effect_instance_id"] == "b2:a1:6:1:damage:periodic" for row in periodic_damage_rows)
    assert all(row.payload_json["source_kind"] == "periodic" for row in periodic_heal_rows)
    assert all(row.payload_json["source_skill_id"] == 3 for row in periodic_heal_rows)
    assert all(row.payload_json["source_skill_code"] == "renew" for row in periodic_heal_rows)
    assert all(row.payload_json["effect_instance_id"] == "a1:a1:3:1:heal:periodic" for row in periodic_heal_rows)
    assert all("effect_instance_id" in row.payload_json for row in effect_rows)
    assert interrupt_row.payload_json["skill_id"] == 5
    assert interrupt_row.payload_json["skill_code"] == "charged_bolt"
    assert interrupt_row.payload_json["interrupted_by_control"] == "stun"

    assert manifest_row.initial_state_json == initial.model_dump(mode="json")
    assert manifest_row.manifest_json == result.completed_manifest.model_dump(mode="json")
    assert stored_manifest.model_dump(mode="json") == result.completed_manifest.model_dump(mode="json")
    assert stored_manifest.summary.status == "completed"
    assert stored_manifest.summary.winner_team == result.simulation_result.winner_team
    assert stored_manifest.summary.total_ticks == result.simulation_result.total_ticks
    assert stored_manifest.summary.total_events == result.simulation_result.total_events
    assert battle.summary_json == stored_manifest.summary.model_dump(mode="json")
    assert stored_manifest.event_count == result.simulation_result.total_events
    assert stored_manifest.checkpoint_ticks == [0, result.simulation_result.total_ticks]


@pytest.mark.asyncio
async def test_simulation_persistence_checkpoints_capture_rich_runtime_state(async_session):
    initial = _rich_initial_state(battle_uuid=str(uuid4()))
    await _prepare_battle_package(async_session, initial)

    result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial,
        max_ticks=6,
    )
    _, _, _, checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    assert len(checkpoints) == 2
    assert int(checkpoints[0].tick) == 0
    assert int(checkpoints[1].tick) == result.simulation_result.total_ticks == 6
    assert int(checkpoints[1].seq_after) == result.simulation_result.total_events
    assert checkpoints[1].metadata_json["checkpoint_kind"] == "final"
    assert checkpoints[1].metadata_json["collapsed_initial"] is False

    persisted_states = _normalize_combatant_states(checkpoints[1].combatant_states_json)
    expected_states = _normalize_combatant_states(result.simulation_result.final_combatant_states)
    assert persisted_states == expected_states

    a0_state = _state_by_id(persisted_states, "a0")
    a1_state = _state_by_id(persisted_states, "a1")
    b0_state = _state_by_id(persisted_states, "b0")

    assert a0_state["effective_attack_power"] == 11
    assert a0_state["effective_move_speed_cm_per_tick"] == 0
    assert a0_state["effective_basic_attack_range_cm"] == 0
    assert a0_state["active_effects"][0]["effect_instance_id"] == "a0:a0:1:1:buff:attack_power"
    assert _normalize_cooldown_map(a0_state["cooldowns_until_tick"]) == {"1": 5, "2": 99}

    assert len(a1_state["active_effects"]) == 2
    assert {effect["effect_instance_id"] for effect in a1_state["active_effects"]} == {
        "a1:a1:3:1:heal:periodic",
        "b2:a1:6:1:damage:periodic",
    }
    assert {
        effect["effect_instance_id"]: effect["next_tick_at"]
        for effect in a1_state["active_effects"]
    } == {
        "a1:a1:3:1:heal:periodic": 6,
        "b2:a1:6:1:damage:periodic": 6,
    }
    assert _normalize_cooldown_map(a1_state["cooldowns_until_tick"]) == {"3": 5}

    assert b0_state["current_cast_skill_id"] is None
    assert b0_state["cast_started_tick"] is None
    assert b0_state["cast_commit_tick"] is None
    assert b0_state["cast_end_tick"] is None
    assert b0_state["cast_target_ids"] == []
    assert b0_state["control_state"] == "stun"
    assert b0_state["control_ends_at_tick"] == 6
    assert b0_state["effective_attack_power"] == 1
    assert b0_state["effective_move_speed_cm_per_tick"] == 0
    assert b0_state["effective_basic_attack_range_cm"] == 0
    assert b0_state["active_effects"][0]["effect_instance_id"] == "a2:b0:4:1:stun:stun"
    assert b0_state["active_effects"][0]["control_state"] == "stun"


@pytest.mark.asyncio
async def test_simulation_persistence_rich_outputs_are_deterministic_across_isolated_runs(async_session):
    initial = _rich_initial_state(
        battle_uuid=str(uuid4()),
        snapshot_checksum=f"checksum-{uuid4().hex}",
        seed_fingerprint=f"seed-{uuid4().hex}",
    )
    await _prepare_battle_package(async_session, initial)

    first = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial,
        max_ticks=6,
    )
    _, first_manifest_row, first_events, first_checkpoints = await _battle_rows(
        async_session,
        initial.battle_uuid,
    )

    first_manifest_json = _stable_json(first_manifest_row.manifest_json)
    first_event_signature = _event_signature_from_rows(first_events)
    first_checkpoint_signature = _checkpoint_signature(first_checkpoints)
    first_final_states = _stable_json(first_checkpoints[-1].combatant_states_json)

    await _wipe_battle(async_session, initial.battle_uuid)
    await _prepare_battle_package(async_session, initial)

    second = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial,
        max_ticks=6,
    )
    _, second_manifest_row, second_events, second_checkpoints = await _battle_rows(
        async_session,
        initial.battle_uuid,
    )

    assert first.simulation_result.model_dump(mode="json") == second.simulation_result.model_dump(
        mode="json"
    )
    assert first_event_signature == _event_signature_from_rows(second_events)
    assert first_checkpoint_signature == _checkpoint_signature(second_checkpoints)
    assert first_manifest_json == _stable_json(second_manifest_row.manifest_json)
    assert first_final_states == _stable_json(second_checkpoints[-1].combatant_states_json)


@pytest.mark.asyncio
async def test_simulation_persistence_rich_repeat_run_guard_preserves_completed_rows(async_session):
    initial = _rich_initial_state(battle_uuid=str(uuid4()))
    await _prepare_battle_package(async_session, initial)
    service = CombatV2SimulationPersistenceService(async_session)

    await service.run_and_persist(initial, max_ticks=6)
    battle, manifest_row, events, checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    first_status = battle.status
    first_summary = _stable_json(battle.summary_json)
    first_manifest = _stable_json(manifest_row.manifest_json)
    first_event_signature = _event_signature_from_rows(events)
    first_checkpoint_signature = _checkpoint_signature(checkpoints)

    with pytest.raises(CombatV2ConsistencyError):
        await service.run_and_persist(initial, max_ticks=6)

    after_battle, after_manifest_row, after_events, after_checkpoints = await _battle_rows(
        async_session,
        initial.battle_uuid,
    )

    assert after_battle.status == first_status == "completed"
    assert _stable_json(after_battle.summary_json) == first_summary
    assert _stable_json(after_manifest_row.manifest_json) == first_manifest
    assert _event_signature_from_rows(after_events) == first_event_signature
    assert _checkpoint_signature(after_checkpoints) == first_checkpoint_signature
