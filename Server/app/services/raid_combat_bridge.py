"""Canonical Raid V2 -> Combat V2 authority bridge.

The bridge is deliberately a thin adapter.  Raid owns eligibility and
post-combat lifecycle; Combat V2 owns simulation, events, checkpoints and
replay persistence.  No contribution, reward or settlement code is called
from this module.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Mapping
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import raid_configuration_issues, settings
from app.core import mvp_raid_profile as local_raid
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, CanonicalRaidRoomState, RaidBossIdentity,
    RaidBossIncarnation, RaidCanonicalRoomState, RaidCombatLinkage,
    RaidCombatLinkageStatus, RaidHeroReservation, RaidHeroReservationState,
    RaidIncarnationState, RaidLifecycleLease, RaidLifecycleLeaseStatus,
    RaidLifecycleTransition, RaidOutcome, RaidRoomLockSnapshot,
    RaidRoomParticipant, RaidTicketReservation,
    RaidTicketReservationState, RaidQueueStatus,
)
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.base_service import BaseService
from app.services.combat_v2.arena.arena_loader import (
    ArenaDefinitionLoadError, load_arena_definition, validate_arena_identity,
)
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityMode, resolve_combat_v2_authority_decision,
)
from app.services.combat_v2.persistence_service import (
    CombatV2DuplicateBattleError, CombatV2PersistenceService,
)
from app.services.combat_v2.replay_versioning import (
    CURRENT_ENGINE_VERSION, CURRENT_EVENT_SCHEMA_VERSION,
    CURRENT_CHECKPOINT_SCHEMA_VERSION, CURRENT_REPLAY_SCHEMA_VERSION,
    CURRENT_ARENA_SCHEMA_VERSION,
)
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService, CompletedBattlePersistenceResult,
)
from app.services.raid_lifecycle import ActorContext, RaidLifecycleError, RaidReservationService, now_utc
from app.services.raid_combat_bridge_metrics import raid_combat_bridge_metrics
from app.services.raid_phase2h_faults import active as phase2h_fault_active, inject as phase2h_fault_inject


class RaidCombatBridgeError(RaidLifecycleError):
    """Typed, fail-closed bridge error."""

    def __init__(self, code: str, message: str, status_code: int = 409, *, retryable: bool = False):
        super().__init__(code, message, status_code)
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class RaidCombatInput:
    initial_state: InitialBattleState
    input_checksum: str
    canonical_bytes: bytes
    snapshot_checksum: str
    boss_combatant_id: str


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha(value: Any) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else _canonical(value)).hexdigest()


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value))


def _spawn_for(arena: Any, team: str, slot: int, size: int) -> tuple[int, int, int]:
    zones = sorted([z for z in arena.spawn_zones if str(z.team).lower() == team], key=lambda z: z.id)
    if not zones:
        raise RaidCombatBridgeError("RAID_ARENA_SPAWN_MISSING", f"Arena has no {team} spawn zone.", 422)
    zone = zones[0]
    min_x, max_x, min_z, max_z = zone.bounding_box()
    x = int(round((min_x + max_x) / 2.0))
    z = int(round((min_z + max_z) / 2.0))
    if size > 1:
        offsets = [0]
        distance = 1
        while len(offsets) < size:
            offsets.extend([-distance, distance])
            distance += 1
        step = max(80, min(180, int((max_z - min_z) / max(1, size))))
        z = max(min_z, min(max_z, z + offsets[slot] * step))
    return x, z, int(zone.facing_deg)


def _model_fields() -> set[str]:
    return set(CombatantSnapshot.model_fields)


def _coerce_snapshot(raw: Mapping[str, Any], *, actor_type: str | None = None) -> CombatantSnapshot:
    payload = dict(raw)
    # Lock snapshots may wrap the immutable combatant under one of these keys.
    for key in ("combatant_snapshot", "snapshot", "combatant"):
        if isinstance(payload.get(key), Mapping):
            payload = dict(payload[key])
            break
    payload = {k: v for k, v in payload.items() if k in _model_fields()}
    if actor_type:
        diagnostics = dict(payload.get("snapshot_diagnostics") or {})
        diagnostics["actor_type"] = actor_type
        payload["snapshot_diagnostics"] = diagnostics
    try:
        return CombatantSnapshot.model_validate(payload)
    except Exception as exc:  # Pydantic's error is deliberately hidden at API boundary.
        raise RaidCombatBridgeError("RAID_LOCK_SNAPSHOT_INVALID", "Immutable raid combatant snapshot is invalid.", 422) from exc


class RaidCombatInputAdapter:
    """Build one deterministic Combat V2 InitialBattleState from lock data."""

    def __init__(self, session: Any):
        self.session = session

    async def build(self, linkage: RaidCombatLinkage | str) -> RaidCombatInput:
        if isinstance(linkage, str):
            linkage_row = await self.session.get(RaidCombatLinkage, linkage)
            if linkage_row is None:
                raise RaidCombatBridgeError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
            linkage = linkage_row
        context = await self._context(linkage.id)
        linkage, room, lock, incarnation, identity = context
        if _enum(room.state) != CanonicalRaidRoomState.STARTING.value:
            raise RaidCombatBridgeError("RAID_ROOM_NOT_STARTING", "Only STARTING rooms may execute combat.")
        if _enum(linkage.status) not in (RaidCombatLinkageStatus.PENDING.value, RaidCombatLinkageStatus.FAILED_RETRYABLE.value, RaidCombatLinkageStatus.IN_PROGRESS.value):
            raise RaidCombatBridgeError("RAID_LINKAGE_NOT_EXECUTABLE", "Raid combat linkage is not executable.")
        if lock is None or not lock.snapshot_checksum or int(lock.snapshot_version or 0) != 1:
            raise RaidCombatBridgeError("RAID_LOCK_SNAPSHOT_REQUIRED", "One valid immutable lock snapshot is required.", 422)
        raw_snapshot = lock.snapshot_json if isinstance(lock.snapshot_json, Mapping) else {}
        if raw_snapshot.get("snapshot_checksum") and str(raw_snapshot["snapshot_checksum"]) != str(lock.snapshot_checksum):
            raise RaidCombatBridgeError("RAID_LOCK_CHECKSUM_MISMATCH", "Lock snapshot checksum does not match its payload.", 422)
        if raw_snapshot.get("snapshot_version") and int(raw_snapshot["snapshot_version"]) != int(lock.snapshot_version):
            raise RaidCombatBridgeError("RAID_LOCK_VERSION_UNSUPPORTED", "Lock snapshot version is not supported.", 422)
        # Rich Phase 2C snapshots carry a canonical JSON checksum.  Verify it
        # before parsing any actor so a mutated payload cannot be accepted.
        if isinstance(raw_snapshot.get("combatants"), list):
            checksum_payload = dict(raw_snapshot)
            checksum_payload.pop("snapshot_checksum", None)
            computed_snapshot_checksum = _sha(checksum_payload)
            if computed_snapshot_checksum != str(lock.snapshot_checksum):
                raise RaidCombatBridgeError("RAID_LOCK_CHECKSUM_MISMATCH", "Immutable lock snapshot checksum is invalid.", 422)

        try:
            arena = validate_arena_identity(
                arena_id=str(lock.arena_id), arena_version=int(lock.arena_version), arena_checksum=str(lock.arena_checksum)
            )
        except (ArenaDefinitionLoadError, ValueError) as exc:
            raise RaidCombatBridgeError("RAID_ARENA_IDENTITY_INVALID", "Locked arena identity is not supported.", 422) from exc

        room_numeric_id = int(room.legacy_room_id) if room.legacy_room_id is not None else None
        decision = resolve_combat_v2_authority_decision(room_numeric_id)
        if not decision.configuration_valid or decision.effective_mode != CombatV2AuthorityMode.FULL_AUTHORITY:
            raise RaidCombatBridgeError("RAID_COMBAT_AUTHORITY_INVALID", "Combat V2 full authority is not enabled for this raid.", 503)

        source = raw_snapshot.get("combatants") or raw_snapshot.get("participants") or []
        if not isinstance(source, list) or not source:
            raise RaidCombatBridgeError("RAID_LOCK_COMBATANTS_MISSING", "Lock snapshot has no immutable Combat V2 combatants.", 422)
        raiders: list[CombatantSnapshot] = []
        for entry in source:
            if not isinstance(entry, Mapping):
                continue
            try:
                snap = _coerce_snapshot(entry)
            except RaidCombatBridgeError:
                # Phase 2C's old compact participant records are intentionally
                # rejected instead of rebuilding from mutable Hero rows.
                raise
            if snap.team_id == "a":
                raiders.append(snap)
        if not 1 <= len(raiders) <= 5:
            raise RaidCombatBridgeError("RAID_ROSTER_INVALID", "Raid lock snapshot must contain one to five raiders.", 422)
        raiders.sort(key=lambda item: (item.slot_index, item.combatant_id))
        local = local_raid.matches_policy(raw_snapshot)
        private = (lock.physical_sources or [{}])[0].get("profile_pin")
        if private:
            from app.services.combat_v2.profile_binding import verify_pin
            try:
                snapshots = {s.hero_id:s for s in raiders}
                for source in lock.physical_sources:
                    verify_pin(source, binding=lock.snapshot_checksum, snapshot=snapshots[source["hero_id"]])
            except (KeyError, TypeError, ValueError) as error:
                raise RaidCombatBridgeError("RAID_ITEM_SOURCE_INVALID", "Invalid committed profile", 409) from error
        frozen_boss = (private or {}).get("boss", {})
        policy = dict(raw_snapshot.get("boss_definition") or {}) if local else dict(
            frozen_boss["policy"] if frozen_boss else identity.policy_snapshot or {})
        if local:
            frozen = raw_snapshot.get("boss_state") or {}
            if (not local_raid.matches_policy(policy) or frozen.get("identity_id") != identity.id
                    or frozen.get("incarnation_id") != incarnation.id
                    or frozen.get("content_revision") != policy.get("content_revision")):
                raise RaidCombatBridgeError("MVP_RAID_FROZEN_BOSS_INVALID", "Committed local boss binding is inconsistent.", 422)
            if policy.get("content_revision") == "mvp-vault-warden-r2":
                from app.services.vault_warden_incarnation_v2 import verify_successor_candidate
                plan = raw_snapshot.get("warden_r2_candidate")
                try:
                    if not isinstance(plan, dict):
                        raise ValueError("missing candidate")
                    verify_successor_candidate(plan)
                    if (plan["boss_identity_id"] != identity.id or plan["incarnation_id"] != incarnation.id
                            or plan["incarnation_sequence"] != incarnation.incarnation_sequence
                            or plan["boss_state_snapshot"]["boss_definition"] != policy
                            or incarnation.balance_policy_version != "mvp-vault-warden-r2"):
                        raise ValueError("candidate binding mismatch")
                except (ValueError, KeyError, TypeError) as exc:
                    raise RaidCombatBridgeError("MVP_RAID_FROZEN_BOSS_INVALID", "Frozen r2 candidate or runtime changed.", 422) from exc
        boss_raw = policy.get("boss_combatant") or policy.get("combatant")
        if not isinstance(boss_raw, Mapping):
            raise RaidCombatBridgeError("RAID_BOSS_DEFINITION_MISSING", "Catalog does not contain a dedicated boss combatant definition.", 422)
        # Combat V2 persistence caps combatant_id at 64 characters.  The
        # compact identity remains collision-safe for canonical UUID ids while
        # retaining the full ids in diagnostics/input policy metadata.
        boss_id = f"raid-boss:{str(identity.id)[:16]}:{str(incarnation.id)[:16]}"
        boss_seed = int(_sha(boss_id.encode())[:7], 16)
        boss_payload = dict(boss_raw)
        boss_payload.update({"combatant_id": boss_id, "team_id": "b", "slot_index": 0})
        boss_payload.setdefault("display_name", (raw_snapshot.get("boss_state") or {}).get("display_name", frozen_boss.get("name", identity.display_name)))
        boss_payload.setdefault("primary_role", "raid_boss")
        boss_payload.setdefault("hero_id", 10_000_000 + boss_seed % 900_000_000)
        boss_payload.setdefault("user_id", 20_000_000 + boss_seed % 900_000_000)
        from app.services.combat_v2.anatomy_policy import healthy_state, zones_for
        anatomy_version = raiders[0].anatomy_version
        if any(actor.anatomy_version != anatomy_version for actor in raiders):
            raise RaidCombatBridgeError("RAID_ANATOMY_MISMATCH", "Mixed raid anatomy versions.", 422)
        if anatomy_version == 2:
            boss_payload.update(healthy_state())
        boss = _coerce_snapshot(boss_payload, actor_type="raid_boss")
        # Presentation identity is immutable replay metadata only. It remains
        # outside Combat V2 decisions, RNG, damage, reward and settlement
        # inputs; the durable actor type remains `raid_boss`.
        boss_diagnostics = dict(boss.snapshot_diagnostics or {})
        boss_diagnostics["actor_type"] = "raid_boss"
        boss_diagnostics["canonical_boss_code"] = str((raw_snapshot.get("boss_state") or {}).get("canonical_code", frozen_boss.get("code", identity.canonical_code)))
        presentation_boss_key = str(
            policy.get("presentation_boss_key", boss_diagnostics.get("presentation_boss_key", ""))
        ).strip()
        if presentation_boss_key:
            boss_diagnostics["presentation_boss_key"] = presentation_boss_key
        boss = boss.model_copy(update={
            "combatant_id": boss_id,
            "team_id": "b",
            "slot_index": 0,
            "snapshot_diagnostics": boss_diagnostics,
        })

        mode = "raid" if local else ("one_v_one" if len(raiders) == 1 else "five_v_five")
        participants: list[CombatantSnapshot] = []
        for slot, snap in enumerate(raiders):
            x, z, facing = _spawn_for(arena, "a", slot, len(raiders)) if snap.spawn_x_cm == 0 and snap.spawn_z_cm == 0 else (snap.spawn_x_cm, snap.spawn_z_cm, snap.spawn_facing_deg)
            participants.append(snap.model_copy(update={"team_id": "a", "slot_index": slot, "spawn_x_cm": x, "spawn_z_cm": z, "spawn_facing_deg": facing}))
        if boss.spawn_x_cm == 0 and boss.spawn_z_cm == 0:
            x, z, facing = _spawn_for(arena, "b", 0, 1)
            boss = boss.model_copy(update={"spawn_x_cm": x, "spawn_z_cm": z, "spawn_facing_deg": facing})
        participants.append(boss)
        seed_fingerprint = _sha(str(lock.rng_seed or "").encode())[:16]
        from app.services.physical_loadout import raid_battle_identity
        battle_uuid = raid_battle_identity(linkage.id, lock.snapshot_checksum)
        from app.services.combat_v2.raid_profile_contract import RAID_FULL, CAPABILITIES
        initial = InitialBattleState(
            **({"combat_profile": RAID_FULL, "required_capabilities": list(CAPABILITIES)} if local else {}),
            schema_version=3 if local else anatomy_version, anatomy_version=anatomy_version, zone_order=list(zones_for(anatomy_version)),
            battle_uuid=battle_uuid, room_id=room_numeric_id, mode=mode,
            arena_id=str(lock.arena_id), arena_version=int(lock.arena_version), arena_checksum=str(lock.arena_checksum),
            tick_rate=10, sim_version="raid-combat-v2-adapter-1", engine_version=CURRENT_ENGINE_VERSION,
            event_schema_version=anatomy_version, replay_schema_version=3 if local else anatomy_version,
            checkpoint_schema_version=anatomy_version, arena_schema_version=CURRENT_ARENA_SCHEMA_VERSION,
            snapshot_checksum=str(lock.snapshot_checksum), seed_fingerprint=seed_fingerprint,
            team_a_user_ids=sorted({int(item.user_id) for item in raiders}), team_b_user_ids=[int(boss.user_id)],
            team_directives={"a": {"raid_category": str(room.room_category)}, "b": {"actor_type": "raid_boss"}},
            participants=participants,
            build_warnings=["raid_snapshot_adapter_v1"],
        )
        canonical = _canonical(initial.model_dump(mode="json"))
        return RaidCombatInput(initial, _sha(canonical), canonical, str(lock.snapshot_checksum), boss_id)

    async def _context(self, linkage_id: str):
        stmt = (
            select(RaidCombatLinkage, CanonicalRaidRoom, RaidRoomLockSnapshot, RaidBossIncarnation, RaidBossIdentity)
            .join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidCombatLinkage.room_id)
            .outerjoin(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == CanonicalRaidRoom.id)
            .join(RaidBossIncarnation, RaidBossIncarnation.id == CanonicalRaidRoom.incarnation_id)
            .join(RaidBossIdentity, RaidBossIdentity.id == RaidBossIncarnation.boss_identity_id)
            .where(RaidCombatLinkage.id == linkage_id)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            raise RaidCombatBridgeError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
        return row


class RaidBossProgressionService(BaseService):
    """Idempotent boss XP/progression hook; no player reward effects."""

    async def apply(self, *, linkage_id: str, identity: RaidBossIdentity, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        key = f"boss-progression:{linkage_id}"
        prior = await self.session.scalar(select(RaidLifecycleTransition).where(RaidLifecycleTransition.operation_key == key))
        if prior:
            return dict((prior.transition_metadata or {}).get("after") or {})
        # A committed encounter never adopts the next catalog's consequences.
        definition = snapshot.get("locked_definition", identity.policy_snapshot) or {}
        policy = definition.get("progression_policy") or definition.get("progression")
        if not isinstance(policy, Mapping) or "xp" not in policy:
            raise RaidCombatBridgeError("RAID_BOSS_PROGRESSION_POLICY_INVALID", "Versioned boss progression policy is missing or invalid.", 422)
        xp = int(policy["xp"])
        if xp < 0:
            raise RaidCombatBridgeError("RAID_BOSS_PROGRESSION_POLICY_INVALID", "Boss progression XP must be non-negative.", 422)
        before = {"xp": int(identity.current_xp), "level": int(identity.current_level), "evolution_tier": int(identity.evolution_tier), "state_version": int(identity.state_version)}
        identity.current_xp += xp
        identity.current_level = int(policy.get("level", identity.current_level))
        identity.evolution_tier = int(policy.get("evolution_tier", identity.evolution_tier))
        identity.state_version += 1
        after = {"xp": int(identity.current_xp), "level": int(identity.current_level), "evolution_tier": int(identity.evolution_tier), "state_version": int(identity.state_version)}
        self.session.add(RaidLifecycleTransition(id=str(uuid5(NAMESPACE_URL, key)), incarnation_id=None, actor_type="WORKER", actor_id=None, operation="BOSS_PROGRESSION_APPLIED", from_state=None, to_state="APPLIED", operation_key=key, transition_metadata={"before": before, "after": after, "policy": dict(policy)}))
        await self.session.flush()
        return after


class RaidCombatBridgeService(BaseService):
    """Single durable bridge boundary for a canonical raid combat linkage."""

    def __init__(self, session: Any, *, worker_id: str | None = None):
        super().__init__(session)
        self.worker_id = worker_id or settings.RAID_COMBAT_BRIDGE_WORKER_ID
        self.adapter = RaidCombatInputAdapter(session)
        self._attempts: dict[str, int] = {}

    async def _check_claim(self, linkage_id: str):
        """A worker name is reusable; only the exact attempt can publish or release."""
        key = f"raid-combat-bridge:{linkage_id}"
        lease = await self.session.scalar(select(RaidLifecycleLease).where(
            RaidLifecycleLease.lease_key == key).with_for_update().execution_options(populate_existing=True))
        token = self._attempts.get(linkage_id)
        active = lease is not None and lease.status == RaidLifecycleLeaseStatus.CLAIMED.value
        if token is None and not active:
            return None  # Unleased direct call or a durable queue result under the linkage lock.
        now = await self.session.scalar(select(func.clock_timestamp()))
        if not active or token != lease.attempt_count or lease.owner_id != self.worker_id or lease.lease_expires_at <= now:
            raise RaidCombatBridgeError("RAID_BRIDGE_STALE_ATTEMPT", "The combat bridge lease changed or expired.")
        return lease

    def _require_enabled(self) -> None:
        if not settings.RAID_COMBAT_BRIDGE_ENABLED or not settings.RAID_V2_ENABLED or not settings.RAID_WRITES_ENABLED:
            raise RaidCombatBridgeError("RAID_COMBAT_BRIDGE_DISABLED", "Canonical raid combat bridge is disabled.", 503)
        issues = raid_configuration_issues()
        if issues:
            raise RaidCombatBridgeError("RAID_CONFIGURATION_INVALID", "; ".join(issues), 503)

    async def claim_pending(self, *, linkage_id: str | None = None, actor: Any = None) -> RaidCombatLinkage | None:
        self._require_enabled()
        principal = ActorContext.from_value(actor, actor_type="WORKER")
        if principal.actor_type not in {"WORKER", "ADMIN"} or principal.role not in {"worker", "admin"}:
            raise RaidCombatBridgeError("RAID_WORKER_REQUIRED", "Only the supervised combat bridge worker may claim combat.", 403)
        if settings.BOUNDED_RAID_EXECUTION_ENABLED:
            from app.services.battle_execution.raid_admission import completed_raid_linkage
            completed = await completed_raid_linkage(self.session)
            if completed is not None:
                return completed
        stmt = select(RaidCombatLinkage).where(RaidCombatLinkage.status.in_((RaidCombatLinkageStatus.PENDING.value, RaidCombatLinkageStatus.FAILED_RETRYABLE.value))).order_by(RaidCombatLinkage.created_at, RaidCombatLinkage.id).limit(1).with_for_update(skip_locked=True)
        if linkage_id:
            stmt = select(RaidCombatLinkage).where(RaidCombatLinkage.id == linkage_id).with_for_update()
        if local_raid.selected():
            await local_raid.require_owned(self.session)
            stmt = stmt.join(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == RaidCombatLinkage.room_id).where(
                cast(RaidRoomLockSnapshot.snapshot_json, JSONB)["local_profile"] == local_raid.marker()).with_for_update(of=RaidCombatLinkage, skip_locked=True)
        linkage = await self.session.scalar(stmt.execution_options(populate_existing=True))
        if linkage is None:
            return None
        if _enum(linkage.status) not in (RaidCombatLinkageStatus.PENDING.value, RaidCombatLinkageStatus.FAILED_RETRYABLE.value):
            return None
        linkage.status = RaidCombatLinkageStatus.IN_PROGRESS.value
        raid_combat_bridge_metrics.inc("claims", bridge_state="in_progress")
        linkage.attempt_number = max(1, int(linkage.attempt_number or 1))
        lease_key = f"raid-combat-bridge:{linkage.id}"
        lease = await self.session.scalar(select(RaidLifecycleLease).where(
            RaidLifecycleLease.lease_key == lease_key).with_for_update().execution_options(populate_existing=True))
        now = await self.session.scalar(select(func.clock_timestamp()))
        expires = now + timedelta(seconds=float(settings.RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS))
        if lease and lease.status == RaidLifecycleLeaseStatus.CLAIMED.value and lease.lease_expires_at > now:
            await self.session.rollback()
            raise RaidCombatBridgeError("RAID_BRIDGE_DUPLICATE_CLAIM", "Combat linkage is leased by another worker.", 409, retryable=True)
        if lease is None:
            lease = RaidLifecycleLease(id=str(uuid5(NAMESPACE_URL, lease_key)), lease_key=lease_key, subject_type="combat_bridge", subject_id=linkage.id, owner_id=self.worker_id, status=RaidLifecycleLeaseStatus.CLAIMED.value, lease_expires_at=expires, heartbeat_at=now_utc(), attempt_count=int(linkage.attempt_number or 1))
            self.session.add(lease)
        else:
            lease.owner_id = self.worker_id; lease.status = RaidLifecycleLeaseStatus.CLAIMED.value; lease.lease_expires_at = expires; lease.heartbeat_at = now_utc(); lease.attempt_count = int(lease.attempt_count or 0) + 1
        lease.released_at = None
        self._attempts[linkage.id] = lease.attempt_count
        await self.session.commit()
        phase2h_fault_inject("combat_claim_acquired_drain")
        return linkage

    async def build_input(self, linkage: RaidCombatLinkage | str) -> RaidCombatInput:
        if isinstance(linkage, str):
            row = await self.session.get(RaidCombatLinkage, linkage)
            if row is None:
                raise RaidCombatBridgeError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
            linkage = row
        return await self.adapter.build(linkage)

    async def build_initial_state(self, linkage: RaidCombatLinkage | str) -> InitialBattleState:
        """Compatibility helper for callers that need only Combat V2 state."""
        return (await self.build_input(linkage)).initial_state

    async def _verify_raid_sources(self, room_id, battle_uuid):
        from app.services.physical_loadout import verify_execution_sources
        from app.services.battle_execution.contract import ExecutionError
        frozen = await self.session.scalar(select(RaidRoomLockSnapshot.physical_sources).where(
            RaidRoomLockSnapshot.room_id == room_id))
        try:
            if not frozen:
                raise RaidCombatBridgeError("RAID_ITEM_SOURCE_INVALID", "Missing committed equipment", 409)
            await verify_execution_sources(self.session, {"physical_sources": frozen, "battle_uuid": battle_uuid})
        except ExecutionError as exc:
            raise RaidCombatBridgeError("RAID_ITEM_SOURCE_INVALID", exc.code, 409, retryable=False) from exc

    async def execute(self, linkage_id: str, *, actor: Any = None) -> RaidCombatLinkage:
        self._require_enabled()
        if actor is not None:
            principal = ActorContext.from_value(actor)
            if principal.role not in {"worker", "admin"}:
                raise RaidCombatBridgeError("RAID_WORKER_REQUIRED", "Only the supervised combat bridge worker may execute combat.", 403)
        linkage = await self.session.get(RaidCombatLinkage, linkage_id, with_for_update=True, populate_existing=True)
        if linkage is None:
            raise RaidCombatBridgeError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
        if local_raid.selected():
            await local_raid.require_owned(self.session)
            frozen = await self.session.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == linkage.room_id))
            if frozen is None or not local_raid.matches_policy(frozen.snapshot_json):
                raise RaidCombatBridgeError("MVP_RAID_ENCOUNTER_NOT_ENABLED", "The local worker cannot execute an unrelated encounter.", 403)
        if _enum(linkage.status) in {"COMPLETED", "FAILED_TERMINAL", "QUARANTINED"}:
            return linkage
        await self._check_claim(linkage_id)
        tactical = False
        try:
            input_data = await self.build_input(linkage)
            if not settings.BOUNDED_RAID_EXECUTION_ENABLED:
                await self._verify_raid_sources(linkage.room_id, input_data.initial_state.battle_uuid)
            from app.services.combat_v2.tactical_contract import active as tactical_execution
            tactical = tactical_execution(input_data.initial_state)
            battle = await CombatV2PersistenceService(self.session).get_battle_by_uuid(input_data.initial_state.battle_uuid)
            if settings.BOUNDED_RAID_EXECUTION_ENABLED:
                from app.services.battle_execution.raid_admission import enqueue_raid
                from app.services.battle_execution.contract import ExecutionError
                try:
                    job = await enqueue_raid(self.session, linkage, input_data.initial_state)
                except ExecutionError as exc:
                    if exc.code == "EXECUTION_QUEUE_FULL":
                        linkage.status = RaidCombatLinkageStatus.FAILED_RETRYABLE.value
                        linkage.last_error_code = "EXECUTION_QUEUE_FULL"
                        await self.session.commit()
                        return linkage
                    raise
                linkage.combat_battle_uuid = job.battle_uuid
                if job.state == "TECHNICAL_CANCELLED":
                    await self._failure(linkage, RaidCombatBridgeError("RAID_EXECUTION_CANCELLED",
                        "Scheduled simulation cancelled; no combat outcome or rewards.", 503, retryable=False))
                    return linkage
                if job.state != "COMPLETED":
                    await self._consume_tickets(linkage)
                    linkage.status = RaidCombatLinkageStatus.IN_PROGRESS.value
                    # Hand off to the signed execution attempt atomically. An
                    # expired bridge lease must not quarantine an admitted job.
                    lease = await self._check_claim(linkage_id)
                    if lease is not None:
                        lease.status = RaidLifecycleLeaseStatus.RELEASED.value
                        lease.released_at = lease.lease_expires_at = now_utc()
                    await self.session.commit()
                    self._attempts.pop(linkage_id, None)
                    return linkage
                # Shared queue has persisted the sole authoritative result.
                from app.database.models.combat_execution import CombatExecutionJob
                job = await self.session.get(CombatExecutionJob, job.job_id, with_for_update=True, populate_existing=True)
                battle = await CombatV2PersistenceService(self.session).get_battle_by_uuid(job.battle_uuid)
            if battle is None:
                manifest = ReplayManifest(
                    **({"combat_profile": input_data.initial_state.combat_profile,
                        "required_capabilities": input_data.initial_state.required_capabilities} if input_data.initial_state.combat_profile is not None else {}),
                    schema_version=input_data.initial_state.replay_schema_version,
                    replay_schema_version=input_data.initial_state.replay_schema_version,
                    anatomy_version=input_data.initial_state.anatomy_version,
                    battle_uuid=input_data.initial_state.battle_uuid, room_id=input_data.initial_state.room_id,
                    mode=input_data.initial_state.mode, arena_id=input_data.initial_state.arena_id,
                    arena_version=input_data.initial_state.arena_version, arena_checksum=input_data.initial_state.arena_checksum,
                    sim_version=input_data.initial_state.sim_version, engine_version=input_data.initial_state.engine_version,
                    event_schema_version=input_data.initial_state.event_schema_version, checkpoint_schema_version=input_data.initial_state.checkpoint_schema_version,
                    arena_schema_version=input_data.initial_state.arena_schema_version, tick_rate=input_data.initial_state.tick_rate,
                    seed_fingerprint=input_data.initial_state.seed_fingerprint, snapshot_checksum=input_data.initial_state.snapshot_checksum,
                    initial_state=input_data.initial_state, summary=BattleSummary(schema_version=input_data.initial_state.replay_schema_version, battle_uuid=input_data.initial_state.battle_uuid, status="prepared"),
                )
                package = None
                try:
                    async with self._txn():
                        package = await CombatV2PersistenceService(self.session).create_prepared_battle_package(initial_state=input_data.initial_state, manifest=manifest)
                        linkage.combat_battle_uuid = package.battle.battle_uuid
                        journal_key = f"raid-combat-input:{linkage.id}"
                        if not await self.session.scalar(select(RaidLifecycleTransition).where(RaidLifecycleTransition.operation_key == journal_key)):
                            self.session.add(RaidLifecycleTransition(id=str(uuid5(NAMESPACE_URL, journal_key)), room_id=linkage.room_id, actor_type="WORKER", operation="COMBAT_BATTLE_IDENTITY_CREATED", from_state="PENDING", to_state="IN_PROGRESS", operation_key=journal_key, transition_metadata={"battle_uuid": package.battle.battle_uuid, "input_checksum": input_data.input_checksum, "snapshot_checksum": input_data.snapshot_checksum, "seed_fingerprint": input_data.initial_state.seed_fingerprint, "arena_checksum": input_data.initial_state.arena_checksum}))
                        await self._consume_tickets(linkage)
                except CombatV2DuplicateBattleError:
                    # Another bridge worker won the unique battle UUID race.
                    # Reuse that durable identity instead of converting a
                    # duplicate callback into a retryable/terminal failure.
                    package = None
                if package is None:
                    battle = await CombatV2PersistenceService(self.session).get_battle_by_uuid(input_data.initial_state.battle_uuid)
                    if battle is None:
                        raise RaidCombatBridgeError("RAID_DUPLICATE_BATTLE_CONFLICT", "Duplicate battle identity could not be reloaded.", 503, retryable=True)
                    linkage.combat_battle_uuid = battle.battle_uuid
                else:
                    battle = package.battle
                await self.session.commit()
            else:
                if linkage.combat_battle_uuid and linkage.combat_battle_uuid != battle.battle_uuid:
                    raise RaidCombatBridgeError("RAID_DUPLICATE_BATTLE_CONFLICT", "Linkage points to an incompatible battle identity.")
                linkage.combat_battle_uuid = battle.battle_uuid
            if battle.status == "completed":
                result = await self._completed_result(linkage, input_data, battle)
            else:
                result = await CombatV2SimulationPersistenceService(self.session).run_and_persist(input_data.initial_state)
            # The normal bridge finalizes Combat and Raid in one command.  The
            # isolated Phase 2H rehearsal intentionally commits the completed
            # Combat package first, then loses the worker before the Raid
            # marker.  Recovery must finalize the one durable battle rather
            # than run a second simulation.
            if not tactical and (phase2h_fault_active("battle_persisted_before_terminalization") or phase2h_fault_active("replay_persisted_before_bridge_marker")):
                await self.session.commit()
                phase2h_fault_inject("battle_persisted_before_terminalization")
                phase2h_fault_inject("replay_persisted_before_bridge_marker")
            await self._check_claim(linkage_id)
            if tactical and getattr(result.simulation_result, "terminal_recovery", None) is not None:
                await self._finalize_recovery(linkage, input_data, result)
            elif (input_data.initial_state.combat_profile == "raid_full_hero_v2"
                    and getattr(result.simulation_result, "end_reason", None) == "technical_failure"):
                # The existing Raid kernel reports technical cancellation with
                # no winner. Keep its real replay and release, never award it.
                await self._failure(linkage, RaidCombatBridgeError("MVP_RAID_TECHNICAL_CANCELLED",
                    "Authoritative Raid simulation cancelled without victory.", 503, retryable=False), commit=False)
            else:
                await self._finalize(linkage, input_data, result)
            await self.session.commit()
            return linkage
        except RaidCombatBridgeError as exc:
            if tactical or exc.code in {"RAID_FINALIZATION_CONFLICT", "RAID_ITEM_SOURCE_INVALID", "RAID_BRIDGE_STALE_ATTEMPT"}:
                # A stale worker must not downgrade a committed result to a
                # technical failure merely because its retry payload differs.
                await self.session.rollback()
                raise
            await self._failure(linkage, exc)
            return linkage
        except (SQLAlchemyError, RuntimeError, ValueError) as exc:
            if tactical:
                await self.session.rollback()
                raise
            error = RaidCombatBridgeError("RAID_COMBAT_TRANSIENT_FAILURE", "Combat bridge execution failed before canonical finalization.", 503, retryable=True)
            await self._failure(linkage, error)
            return linkage

    async def _completed_result(self, linkage: RaidCombatLinkage, input_data: RaidCombatInput, battle: Any) -> CompletedBattlePersistenceResult:
        # A completed battle can be finalized after a worker restart.  The
        # simulation service is intentionally not re-run.
        manifest_row = await CombatV2PersistenceService(self.session).get_replay_manifest_by_battle_id(int(battle.id))
        if manifest_row is None or not isinstance(manifest_row.manifest_json, Mapping) or manifest_row.manifest_json.get("summary", {}).get("status") != "completed":
            raise RaidCombatBridgeError("RAID_REPLAY_PACKAGE_INCOMPLETE", "Completed Combat V2 battle has no coherent replay manifest.", 503, retryable=True)
        from types import SimpleNamespace
        from app.database.models.combat_v2 import CombatV2BattleEvent, CombatV2BattleCheckpoint
        events = list((await self.session.scalars(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id).order_by(CombatV2BattleEvent.seq))).all())
        checkpoints = list((await self.session.scalars(select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id).order_by(CombatV2BattleCheckpoint.tick))).all())
        summary = manifest_row.manifest_json.get("summary", {})
        if int(manifest_row.manifest_json.get("event_count", -1)) != len(events) or not checkpoints:
            raise RaidCombatBridgeError("RAID_REPLAY_PACKAGE_INCOMPLETE", "Completed Combat V2 replay has incoherent events/checkpoints.", 503, retryable=True)
        return SimpleNamespace(battle=battle, replay_manifest=manifest_row, completed_manifest=manifest_row.manifest_json, simulation_result=SimpleNamespace(winner_team=summary.get("winner_team"), total_ticks=summary.get("total_ticks", 0)), events=events, checkpoints=checkpoints)

    async def _consume_tickets(self, linkage: RaidCombatLinkage) -> None:
        room = await self.session.get(CanonicalRaidRoom, linkage.room_id)
        if room is None or str(room.room_category) not in {"THREE_CLAN", "APEX"}:
            return
        rows = list((await self.session.scalars(select(RaidTicketReservation).where(RaidTicketReservation.room_id == room.id).with_for_update())).all())
        for row in rows:
            if _enum(row.state) == RaidTicketReservationState.RESERVED.value:
                row.state = RaidTicketReservationState.CONSUMED.value; row.consumed_at = now_utc()
                key = f"tickets-consume:{linkage.id}:{row.user_id}"
                if not await self.session.scalar(select(RaidLifecycleTransition).where(RaidLifecycleTransition.operation_key == key)):
                    self.session.add(RaidLifecycleTransition(id=str(uuid5(NAMESPACE_URL, key)), room_id=room.id, actor_type="WORKER", operation="TICKETS_CONSUMED", from_state="RESERVED", to_state="CONSUMED", operation_key=key, transition_metadata={"linkage_id": linkage.id, "user_id": row.user_id}))
        await self.session.flush()

    async def _finalize(self, linkage: RaidCombatLinkage, input_data: RaidCombatInput, result: Any) -> None:
        winner = getattr(getattr(result, "simulation_result", result), "winner_team", None)
        if winner not in {"a", "b"}:
            raise RaidCombatBridgeError("RAID_COMBAT_RESULT_INVALID", "Combat V2 produced no canonical winner.", 503, retryable=True)
        room = await self.session.get(CanonicalRaidRoom, linkage.room_id, with_for_update=True, populate_existing=True)
        if room is None:
            raise RaidCombatBridgeError("RAID_ROOM_NOT_FOUND", "Raid room disappeared during finalization.", 503, retryable=True)
        expected_outcome = RaidOutcome.RAIDERS_VICTORY.value if winner == "a" else RaidOutcome.BOSS_VICTORY.value
        if _enum(room.state) == CanonicalRaidRoomState.COMPLETED.value:
            prior = await self.session.scalar(select(RaidLifecycleTransition).where(
                RaidLifecycleTransition.operation_key == f"raid-combat-finalized:{linkage.id}"))
            metadata = dict(prior.transition_metadata or {}) if prior else {}
            if (metadata.get("outcome") != expected_outcome
                    or metadata.get("battle_uuid") != linkage.combat_battle_uuid
                    or metadata.get("input_checksum") != input_data.input_checksum):
                raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Finalization retry differs from the committed outcome.")
            await RaidReservationService(self.session).release_room(room.id, reason="bridge-completed")
            room.queue_status = RaidQueueStatus.NONE.value
            await self.session.flush()
            return
        context = await self.adapter._context(linkage.id)
        _, _, lock, incarnation, identity = context
        await self._verify_raid_sources(linkage.room_id, input_data.initial_state.battle_uuid)
        frozen = dict(lock.snapshot_json or {})
        local = local_raid.matches_policy(frozen)
        private_boss = (lock.physical_sources or [{}])[0].get("profile_pin", {}).get("boss")
        consequence_policy = dict(frozen.get("boss_definition") or {}) if local else dict(
            private_boss["policy"] if private_boss else identity.policy_snapshot or {})
        if local and not local_raid.matches_policy(consequence_policy):
            raise RaidCombatBridgeError("MVP_RAID_FROZEN_BOSS_INVALID", "Committed nonfatal policy is missing.", 422)
        linkage.status = RaidCombatLinkageStatus.COMPLETED.value; linkage.outcome = RaidOutcome.RAIDERS_VICTORY.value if winner == "a" else RaidOutcome.BOSS_VICTORY.value; linkage.completed_at = now_utc(); linkage.replay_manifest_id = str(getattr(getattr(result, "replay_manifest", None), "id", "")) or None; linkage.last_error_code = None
        raid_combat_bridge_metrics.inc("completed", outcome=linkage.outcome, bridge_state="completed")
        linkage.replay_visible_to_participants_at = linkage.completed_at
        linkage.replay_visible_to_clans_at = linkage.completed_at + timedelta(minutes=5)
        linkage.replay_public_at = linkage.completed_at + timedelta(seconds=(0 if winner == "a" else 86400))
        room.state = CanonicalRaidRoomState.COMPLETED.value; room.state_version += 1; room.is_active_challenge = False
        room.queue_status = RaidQueueStatus.NONE.value
        from app.services.hero_hp import record_combat
        await record_combat(self.session, input_data.initial_state, getattr(result, "events", None), team="a")
        await RaidReservationService(self.session).release_room(room.id, reason="bridge-completed")
        incarnation.current_challenge_room_id = None
        if winner == "a":
            incarnation.state = RaidIncarnationState.DEFEATED.value; incarnation.defeated_at = now_utc(); incarnation.respawn_at = incarnation.defeated_at + timedelta(seconds=int((consequence_policy.get("respawn_seconds") or 86400)))
            await self._cancel_other_rooms(incarnation.id, room.id)
        else:
            incarnation.state = RaidIncarnationState.ALIVE.value
            if not local:
                await RaidBossProgressionService(self.session).apply(linkage_id=linkage.id, identity=identity,
                    snapshot={"snapshot_checksum": input_data.snapshot_checksum, "locked_definition": consequence_policy})
        self.session.add(RaidLifecycleTransition(id=str(uuid5(NAMESPACE_URL, f"raid-combat-finalized:{linkage.id}")), room_id=room.id, incarnation_id=incarnation.id, actor_type="WORKER", operation="RAID_COMBAT_FINALIZED", from_state="STARTING", to_state=room.state, operation_key=f"raid-combat-finalized:{linkage.id}", transition_metadata={"outcome": linkage.outcome, "battle_uuid": linkage.combat_battle_uuid, "input_checksum": input_data.input_checksum}))
        from app.database.models.combat_execution import CombatExecutionJob
        job = await self.session.scalar(select(CombatExecutionJob).where(CombatExecutionJob.battle_uuid == linkage.combat_battle_uuid))
        if job is not None:
            from app.services.fixed_betting import FixedBettingService
            await FixedBettingService(self.session).settle(job,
                raid_outcome="victory" if linkage.outcome == RaidOutcome.RAIDERS_VICTORY.value else "defeat")
        await self.session.flush()

    async def _cancel_other_rooms(self, incarnation_id: str, completed_room_id: str) -> None:
        rows = list((await self.session.scalars(select(CanonicalRaidRoom).where(CanonicalRaidRoom.incarnation_id == incarnation_id, CanonicalRaidRoom.id != completed_room_id, CanonicalRaidRoom.state.in_(("PREPARING", "LOCKED", "READY_COUNTDOWN"))).with_for_update())).all())
        for room in rows:
            room.state = CanonicalRaidRoomState.CANCELLED.value; room.state_version += 1; room.is_active_challenge = False; room.cancellation_reason = "incarnation-defeated"
            room.queue_status = RaidQueueStatus.CANCELLED.value
            await self.session.execute(update(RaidHeroReservation).where(RaidHeroReservation.room_id == room.id, RaidHeroReservation.state.in_(("PREPARING", "LOCKED", "READY_COUNTDOWN", "STARTING"))).values(state=RaidHeroReservationState.RELEASED.value, released_at=now_utc(), release_reason="incarnation-defeated"))
            await self.session.execute(update(RaidTicketReservation).where(RaidTicketReservation.room_id == room.id, RaidTicketReservation.state == RaidTicketReservationState.RESERVED.value).values(state=RaidTicketReservationState.RELEASED.value, released_at=now_utc(), release_reason="incarnation-defeated"))

    async def _finalize_recovery(self, linkage, input_data, result) -> None:
        """T-only cancellation; existing release policy in the outer replay transaction."""
        from app.services.combat_v2.tactical_recovery import validate_package
        from app.services.combat_v2.tactical_persistence import event_json, checkpoint_json
        record = validate_package(result.completed_manifest,
            [event_json(result.battle.battle_uuid, e) for e in result.events],
            [checkpoint_json(result.battle.battle_uuid, c) for c in result.checkpoints])
        if record is None:
            raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Recovery evidence required.")
        linkage = await self.session.get(RaidCombatLinkage, linkage.id, with_for_update=True, populate_existing=True)
        if (linkage.combat_battle_uuid != result.battle.battle_uuid
                or input_data.initial_state.battle_uuid != result.battle.battle_uuid):
            raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Recovery linkage/battle identity mismatch.")
        room = await self.session.get(CanonicalRaidRoom, linkage.room_id, with_for_update=True, populate_existing=True)
        if room is None:
            raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Recovery room missing.")
        key = f"raid-combat-recovery:{linkage.id}"
        metadata = {"battle_uuid": result.battle.battle_uuid, "input_checksum": input_data.input_checksum,
                    "recovery_sha256": result.completed_manifest.terminal_recovery["sha256"]}
        prior = await self.session.scalar(select(RaidLifecycleTransition).where(RaidLifecycleTransition.operation_key == key))
        if prior is not None:
            if (prior.transition_metadata != metadata or _enum(linkage.status) != RaidCombatLinkageStatus.FAILED_TERMINAL.value
                    or _enum(room.state) != CanonicalRaidRoomState.FAILED_TERMINAL.value):
                raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Recovery retry differs from committed cancellation.")
            return
        if _enum(room.state) in {CanonicalRaidRoomState.COMPLETED.value, CanonicalRaidRoomState.FAILED_TERMINAL.value}:
            raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Room already has another terminal outcome.")
        incarnation = await self.session.get(RaidBossIncarnation, room.incarnation_id, with_for_update=True, populate_existing=True)
        if incarnation is None or incarnation.current_challenge_room_id not in (None, room.id):
            raise RaidCombatBridgeError("RAID_FINALIZATION_CONFLICT", "Incarnation belongs to another challenge.")
        previous = _enum(room.state)
        await self._failure(linkage, RaidCombatBridgeError(record["error"]["code"], "Technical combat cancellation.", 503, retryable=False), commit=False)
        self.session.add(RaidLifecycleTransition(id=str(uuid5(NAMESPACE_URL, key)), room_id=room.id,
            actor_type="WORKER", operation="RAID_COMBAT_RECOVERY", from_state=previous, to_state=room.state,
            operation_key=key, transition_metadata=metadata))
        await self.session.flush()

    async def _failure(self, linkage: RaidCombatLinkage, error: RaidCombatBridgeError, *, commit: bool = True) -> None:
        await self._check_claim(linkage.id)
        try:
            max_attempts = min(int(linkage.max_attempts or 3), int(settings.RAID_COMBAT_BRIDGE_MAX_ATTEMPTS or 3))
            linkage.last_error_code = error.code
            linkage.attempt_number = max(1, int(linkage.attempt_number or 1))
            terminal = (not error.retryable) or linkage.attempt_number >= max_attempts
            if terminal:
                raid_combat_bridge_metrics.inc("terminal_failures", failure_class=error.code, bridge_state="failed_terminal")
                linkage.status = RaidCombatLinkageStatus.FAILED_TERMINAL.value; linkage.outcome = RaidOutcome.TECHNICAL_FAILURE.value
                room = await self.session.get(CanonicalRaidRoom, linkage.room_id)
                if room:
                    room.state = CanonicalRaidRoomState.FAILED_TERMINAL.value; room.state_version += 1; room.is_active_challenge = False
                    room.queue_status = RaidQueueStatus.NONE.value
                    incarnation = await self.session.get(RaidBossIncarnation, room.incarnation_id)
                    if incarnation is not None:
                        incarnation.current_challenge_room_id = None
                        if incarnation.state == RaidIncarnationState.CHALLENGED.value:
                            incarnation.state = RaidIncarnationState.ALIVE.value
                await self.session.execute(
                    update(RaidHeroReservation)
                    .where(
                        RaidHeroReservation.room_id == linkage.room_id,
                        RaidHeroReservation.state.in_(
                            (
                                RaidHeroReservationState.PREPARING.value,
                                RaidHeroReservationState.LOCKED.value,
                                RaidHeroReservationState.READY_COUNTDOWN.value,
                                RaidHeroReservationState.STARTING.value,
                                RaidHeroReservationState.RUNNING.value,
                            )
                        ),
                    )
                    .values(
                        state=RaidHeroReservationState.RELEASED.value,
                        released_at=now_utc(),
                        release_reason="bridge-technical-failure",
                    )
                )
                await self.session.execute(update(RaidTicketReservation).where(RaidTicketReservation.room_id == linkage.room_id, RaidTicketReservation.state.in_((RaidTicketReservationState.RESERVED.value, RaidTicketReservationState.CONSUMED.value))).values(state=RaidTicketReservationState.RELEASED.value, released_at=now_utc(), release_reason="bridge-technical-failure"))
            else:
                raid_combat_bridge_metrics.inc("retries", failure_class=error.code, bridge_state="failed_retryable")
                linkage.status = RaidCombatLinkageStatus.FAILED_RETRYABLE.value; linkage.attempt_number += 1
            if commit:
                await self.session.commit()
            else:
                await self.session.flush()
        except Exception:
            if not commit:
                raise
            await self.session.rollback()

    async def run_once(self, *, actor: Any = None) -> RaidCombatLinkage | None:
        linkage = await self.claim_pending(actor=actor)
        if linkage is None:
            return None
        # `execute()` can roll back the session on an unexpected persistence
        # failure.  Preserve the durable key before that boundary so lease
        # cleanup never relies on an expired ORM attribute.
        linkage_id = str(linkage.id)
        try:
            result = await self.execute(linkage_id, actor=actor)
        except Exception:
            await self.session.rollback()
            # The durable linkage's failure transaction remains authoritative;
            # this only makes a completed/rolled-back claim recoverable.
            await self.release_lease(linkage_id, failed=True)
            raise
        await self.release_lease(linkage_id)
        return result

    async def heartbeat(self, linkage_id: str) -> bool:
        if linkage_id not in self._attempts:
            return False
        try:
            lease = await self._check_claim(linkage_id)
        except RaidCombatBridgeError:
            await self.session.rollback()
            return False
        lease.heartbeat_at = now_utc(); lease.lease_expires_at = now_utc() + timedelta(seconds=float(settings.RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS))
        await self.session.commit()
        return True

    async def release_lease(self, linkage_id: str, *, failed: bool = False) -> bool:
        if linkage_id not in self._attempts:
            return False
        try:
            lease = await self._check_claim(linkage_id)
        except RaidCombatBridgeError:
            await self.session.rollback()
            return False
        lease.status = RaidLifecycleLeaseStatus.FAILED.value if failed else RaidLifecycleLeaseStatus.RELEASED.value
        lease.released_at = now_utc(); lease.lease_expires_at = now_utc()
        await self.session.commit()
        self._attempts.pop(linkage_id, None)
        return True

    async def readiness(self) -> dict[str, Any]:
        issues = raid_configuration_issues()
        return {"ready": not issues and (not settings.RAID_COMBAT_BRIDGE_WORKER_ENABLED or bool(settings.RAID_COMBAT_BRIDGE_ENABLED)), "issues": issues, "worker_id": self.worker_id, "authority": resolve_combat_v2_authority_decision(None).as_dict()}

    process = execute


RaidCombatBridgeWorker = RaidCombatBridgeService


__all__ = [
    "RaidCombatBridgeError", "RaidCombatInput", "RaidCombatInputAdapter",
    "RaidBossProgressionService", "RaidCombatBridgeService", "RaidCombatBridgeWorker",
]
