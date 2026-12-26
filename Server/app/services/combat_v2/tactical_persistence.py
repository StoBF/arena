"""T replay finalization under one battle row lock and caller-owned transaction.

Return means staged/verified in the transaction, never an acknowledged COMMIT.
Callers must commit their outer transaction (including reservation release).
"""
from sqlalchemy import select

from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent, CombatV2BattleCheckpoint, CombatV2ReplayManifest
from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import BattleSummary, ReplayCheckpoint, ReplayManifest
from app.services.combat_v2.precision_numeric import PrecisionError, public_tree
from app.services.combat_v2.tactical_contract import active
from app.services.combat_v2.tactical_recovery import validate_package


def event_json(uuid, row):
    return BattleEvent(schema_version=row.event_schema_version, battle_uuid=uuid, seq=row.seq,
        tick=row.tick, time_ms=row.time_ms, phase=row.phase, event_type=row.event_type,
        actor_combatant_id=row.actor_combatant_id, target_ids=row.target_ids_json,
        position_x_cm=row.position_x_cm, position_z_cm=row.position_z_cm, facing_deg=row.facing_deg,
        importance=row.importance, cinematic_tags=row.cinematic_tags_json,
        presentation_hints=row.presentation_hints_json, payload=row.payload_json).model_dump(mode="json")


def checkpoint_json(uuid, row):
    return ReplayCheckpoint(schema_version=row.checkpoint_schema_version,
        checkpoint_schema_version=row.checkpoint_schema_version, battle_uuid=uuid,
        tick=row.tick, seq_after=row.seq_after, combatant_states=row.combatant_states_json,
        arena_state=row.arena_state_json, metadata=row.metadata_json).model_dump(mode="json")


async def rows(session, battle_id):
    events = list((await session.scalars(select(CombatV2BattleEvent).where(
        CombatV2BattleEvent.battle_id == battle_id).order_by(CombatV2BattleEvent.seq)
        .execution_options(populate_existing=True))).all())
    checkpoints = list((await session.scalars(select(CombatV2BattleCheckpoint).where(
        CombatV2BattleCheckpoint.battle_id == battle_id).order_by(CombatV2BattleCheckpoint.tick)
        .execution_options(populate_existing=True))).all())
    return events, checkpoints


def conflict(detail):
    raise PrecisionError("TERMINAL_FINALIZATION_CONFLICT", detail)


async def persist_result(service, initial, result):
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    reject_experimental_result(result)
    from app.services.combat_v2.simulation_persistence import CompletedBattlePersistenceResult
    if not active(initial) or result.battle_uuid != initial.battle_uuid:
        conflict("execution/battle identity")
    if result.terminal_recovery is not None and (result.final_combatant_states or result.surviving_combatant_ids
                                                or result.end_reason != "technical_failure" or result.winner_team is not None):
        conflict("unavailable final state must not contain final actors or winner")
    # BaseService._txn() owns/commits when no transaction exists. Establish the
    # caller's pending outer transaction first, so this method only releases a
    # savepoint; rollback and COMMIT acknowledgement remain the caller's boundary.
    if not service.session.in_transaction():
        await service.session.begin()
    async with service._txn():
        battle = await service.session.scalar(select(CombatV2Battle).where(
            CombatV2Battle.battle_uuid == initial.battle_uuid).with_for_update().execution_options(populate_existing=True))
        if battle is None:
            conflict("missing prepared battle")
        row = await service.session.scalar(select(CombatV2ReplayManifest).where(
            CombatV2ReplayManifest.battle_id == battle.id).execution_options(populate_existing=True))
        if row is None:
            conflict("missing frozen manifest")
        stored = ReplayManifest.model_validate(row.manifest_json)
        if (stored.initial_state.model_dump(mode="json") != initial.model_dump(mode="json")
                or row.initial_state_json != initial.model_dump(mode="json")):
            conflict("frozen initial input changed")
        service.persistence._validate_manifest_matches_battle(battle=battle, manifest=stored)
        prepared = stored.model_copy(update={"terminal_recovery": None,
            "summary": BattleSummary(schema_version=stored.replay_schema_version, battle_uuid=initial.battle_uuid, status="prepared"),
            "event_count": 0, "checkpoint_ticks": []})
        checkpoints = service._build_checkpoints(initial_state=initial, simulation_result=result)
        completed = service._build_completed_manifest(prepared_manifest=prepared, simulation_result=result, checkpoints=checkpoints)
        completed = ReplayManifest.model_validate(completed.model_dump(mode="json"))
        evidence = validate_package(completed, result.events, checkpoints)
        if evidence is not None:
            from app.services.combat_v2.rational_evidence import source_identity
            if evidence["source_sha256"] != source_identity(True)["checksum"]:
                conflict("untrusted execution source; hash integrity alone is insufficient")
        event_payloads = [event.model_dump(mode="json") for event in result.events]
        checkpoint_payloads = [cp.model_dump(mode="json") for cp in checkpoints]
        public_tree([completed.model_dump(mode="json"), event_payloads, checkpoint_payloads], "persistence")
        existing_events, existing_checkpoints = await rows(service.session, battle.id)
        if battle.status != "prepared":
            if (battle.status != completed.summary.status or battle.winner_team != completed.summary.winner_team
                    or battle.summary_json != completed.summary.model_dump(mode="json")
                    or battle.total_events != result.total_events or battle.total_ticks != result.total_ticks
                    or stored.model_dump(mode="json") != completed.model_dump(mode="json")
                    or [event_json(initial.battle_uuid, e) for e in existing_events] != event_payloads
                    or [checkpoint_json(initial.battle_uuid, cp) for cp in existing_checkpoints] != checkpoint_payloads):
                conflict("committed/staged terminal differs; no overwrite permitted")
            event_rows, checkpoint_rows = existing_events, existing_checkpoints
        else:
            service._validate_prepared_package(battle=battle, manifest=stored, initial_state=initial)
            if existing_events or existing_checkpoints:
                conflict("unexpected prepared runtime rows")
            event_rows = await service.persistence.create_events(battle=battle, events=result.events)
            checkpoint_rows = await service.persistence.create_checkpoints(battle=battle, checkpoints=checkpoints)
            await service.persistence.update_battle_completion(battle=battle, summary=completed.summary)
            row = await service.persistence.update_replay_manifest(battle=battle, manifest=completed)
        return CompletedBattlePersistenceResult(battle=battle, replay_manifest=row, events=event_rows,
            checkpoints=checkpoint_rows, completed_manifest=completed, simulation_result=result)


async def run_and_persist(service, initial, max_ticks):
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, default_max_ticks_for_initial_state
    # Verify the admitted input before executing; persist_result rechecks under lock.
    battle = await service.persistence.get_battle_by_uuid(initial.battle_uuid)
    if battle is None:
        conflict("missing admitted battle")
    row = await service.persistence.get_replay_manifest_by_battle_id(battle.id)
    if row is None or row.initial_state_json != initial.model_dump(mode="json"):
        conflict("missing/mismatched admitted input")
    result = CombatV2SimulationKernel(max_ticks=default_max_ticks_for_initial_state(initial) if max_ticks is None else max_ticks).run_battle(initial)
    return await persist_result(service, initial, result)
