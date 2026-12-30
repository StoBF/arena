"""PostgreSQL execution journal with DB-time leases and caller-owned COMMIT.

The kernel may execute more than once. Only the current fenced attempt may
publish. No method commits, starts a background task or changes hero life.
Finalization also stages an explicitly committed DEV material receipt/effect;
a return from finalize is staged, not acknowledgement of COMMIT.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
import gzip
import hashlib
import hmac
import json
import secrets
from uuid import uuid4
import zlib

from sqlalchemy import DateTime, Numeric, and_, cast, event, func, literal, literal_column, or_, select, text
from sqlalchemy.orm import aliased

from app.database.models.combat_execution import (
    CombatExecutionArtifact, CombatExecutionAttempt, CombatExecutionBudget,
    CombatExecutionJob, CombatExecutionOutbox, ExecutionRoomBinding,
)
from app.services.battle_execution.contract import (
    ExecutionError, ExecutionPolicy, canonical_bytes, checksum, classify,
    source_identity, validate_contract,
)

ACTIVE = ("LEASED", "RUNNING", "RESULT_READY")
PENDING = ("QUEUED", "RETRY_PENDING")
TERMINAL = ("COMPLETED", "TECHNICAL_CANCELLED")
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
REQUIRED_SCHEMA_REVISION = "0043_execution_prefix_guard"
SUPPORTED_SCHEMA_REVISIONS = {REQUIRED_SCHEMA_REVISION, "0044_execution_claim_indexes",
    "0045_execution_notifications", "0046_sponsorship_domain", "0047_hero_generation_operations",
    "0048_hero_market_commands", "0049_mvp_raid_single_boss", "0050_raid_sponsorship_context", "0051_room_snapshot_version", "0052_durable_battle_messages", "0053_recipe_widget_policy", "0054_bounded_arena_scheduling", "0055_fixed_coin_betting", "0056_sponsor_board_bindings", "0057_chat_contacts", "0061_stage1_finality", "0062_dodge_lesson", "0063_hero_hp_recovery"}


@dataclass(frozen=True, slots=True)
class Lease:
    job_id: str
    owner: str
    generation: int
    attempt_id: str
    secret: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class OutboxLease:
    id: int
    owner: str
    generation: int
    secret: str = field(repr=False)
    payload: dict


def _secret_hash(secret):
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def _copy(value):
    return json.loads(canonical_bytes(value))


def _decode_artifact(raw):
    try:
        reader = zlib.decompressobj(31)
        decoded = reader.decompress(raw, MAX_ARTIFACT_BYTES + 1)
        if len(decoded) > MAX_ARTIFACT_BYTES or reader.unconsumed_tail or not reader.eof or reader.unused_data:
            raise ValueError("artifact expansion/truncation")
        return json.loads(decoded)
    except (ValueError, zlib.error, UnicodeError) as exc:
        raise ExecutionError("INVALID_STAGED_ARTIFACT", str(exc)) from exc


class ExecutionStore:
    def __init__(self, session, policy: ExecutionPolicy):
        self.session = session
        self.policy = policy

    async def _now(self):
        return await self.session.scalar(select(func.clock_timestamp()))

    async def ensure_schema(self):
        transaction = self.session.sync_session.get_transaction()
        if transaction is None or self.session.info.get("execution_schema_transaction") is not transaction:
            if self.session.get_bind().dialect.name != "postgresql":
                raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "PostgreSQL fencing required")
            if await self.session.scalar(select(func.to_regclass("public.alembic_version"))) is None:
                raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "migration authority missing")
            revisions = list((await self.session.scalars(text("SELECT version_num FROM alembic_version"))).all())
            if len(revisions) != 1 or revisions[0] not in SUPPORTED_SCHEMA_REVISIONS:
                raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "required deferred fencing/prefix revision")
            self.session.info["execution_schema_transaction"] = self.session.sync_session.get_transaction()

    async def _db_bounds(self):
        await self.ensure_schema()
        # An OS-frozen worker can leave an open transaction holding a job lock.
        # PostgreSQL terminates that idle transaction independently of Python.
        timeout = str(self.policy.lease_seconds * 1000)
        await self.session.execute(select(
            func.set_config("idle_in_transaction_session_timeout", timeout, True),
            func.set_config("statement_timeout", timeout, True),
            func.set_config("lock_timeout", timeout, True)))

    async def _budget(self):
        await self._db_bounds()
        row = await self.session.get(CombatExecutionBudget, 1, with_for_update=True, populate_existing=True)
        if row is None:
            raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "admission mutex")
        if row.policy_checksum != self.policy.sha256:
            # Only a leased battle can belong to a dispatcher that still runs under
            # the previous limits. Waiting jobs survive a restart with new limits
            # and keep their own frozen ceilings; see _limit.
            if row.policy_checksum is not None and await self._count(ACTIVE):
                raise ExecutionError("EXECUTION_POLICY_MISMATCH", "global policy can rotate only without leased battles")
            row.policy_checksum, row.policy_json = self.policy.sha256, self.policy.as_dict()
            await self.session.flush()

    async def _count(self, states, *, heavy=False):
        stmt = select(func.count()).select_from(CombatExecutionJob).where(CombatExecutionJob.state.in_(states))
        if heavy:
            stmt = stmt.where(CombatExecutionJob.cost_class == "heavy")
        return int(await self.session.scalar(stmt))

    def _identity(self, job):
        if (checksum(job.payload) != job.input_checksum
                or job.payload["source_identity"]["sha256"] != job.source_sha256
                or job.payload["battle_uuid"] != job.battle_uuid):
            raise ExecutionError("EXECUTION_INPUT_CHANGED", job.job_id)

    async def create(self, payload, input_checksum, *, job_id, room_id=None, room_epoch=None, cost_class=None):
        """Persist the existing prepared battle package and immutable job together."""
        payload = _copy(payload)
        await asyncio.to_thread(validate_contract, payload)
        if (not self.policy.enabled or not isinstance(job_id, str) or not 1 <= len(job_id) <= 128
                or checksum(payload) != input_checksum):
            raise ExecutionError("EXECUTION_ADMISSION_REJECTED", "policy/job/input identity")
        computed_cost = classify(payload)
        if cost_class is not None and cost_class != computed_cost:
            raise ExecutionError("EXECUTION_COST_MISMATCH")
        reservation = payload["reservation"]
        if reservation is not None:
            room_id = reservation["room_id"] if room_id is None else room_id
            room_epoch = reservation["epoch"] if room_epoch is None else room_epoch
            if (room_id, room_epoch) != (reservation["room_id"], reservation["epoch"]):
                raise ExecutionError("EXECUTION_RESERVATION_MISMATCH")
        elif room_id is not None or room_epoch is not None:
            raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "missing frozen reservation")
        # A duplicate planning request may already hold the room lock. Read the
        # immutable job without a job lock; finalization takes job -> room.
        existing = await self.session.get(CombatExecutionJob, job_id, populate_existing=True)
        if existing is not None:
            if (existing.input_checksum != input_checksum or existing.payload != payload
                    or (existing.room_id, existing.room_epoch) != (room_id, room_epoch)):
                raise ExecutionError("EXECUTION_IDEMPOTENCY_CONFLICT")
            return existing
        await self._budget()
        existing = await self.session.scalar(select(CombatExecutionJob).where(
            (CombatExecutionJob.job_id == job_id) | (CombatExecutionJob.battle_uuid == payload["battle_uuid"])))
        if existing is not None:
            if existing.job_id == job_id and existing.input_checksum == input_checksum and existing.payload == payload:
                return existing
            raise ExecutionError("EXECUTION_IDEMPOTENCY_CONFLICT", "battle already admitted")
        pending = await self._count(PENDING)
        outstanding = await self._count((*PENDING, *ACTIVE, "RECOVERY_BLOCKED"))
        if pending >= self.policy.max_queued or outstanding >= self.policy.max_queued + self.policy.max_running:
            raise ExecutionError("EXECUTION_QUEUE_FULL")
        binding = None
        if room_id is not None:
            binding = await self.session.get(ExecutionRoomBinding, room_id, with_for_update=True, populate_existing=True)
            if (binding is None or binding.epoch != room_epoch or binding.job_id is not None
                    or binding.policy_checksum != self.policy.sha256):
                raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "room binding")
        from app.schemas.combat_v2_replay import InitialBattleState, ReplayManifest
        from app.services.combat_v2.persistence_service import CombatV2PersistenceService
        initial = InitialBattleState.model_validate(payload["initial_state"])
        from app.services.physical_loadout import verify_execution_sources
        await verify_execution_sources(self.session, payload)
        from app.services.combat_v2.profile_binding import check_start
        await check_start(self.session, payload.get("physical_sources"))
        manifest = ReplayManifest.model_validate(payload["manifest"])
        package = await CombatV2PersistenceService(self.session).create_prepared_battle_package(
            initial_state=initial, manifest=manifest)
        job = CombatExecutionJob(job_id=job_id, battle_id=package.battle.id,
            battle_uuid=initial.battle_uuid, room_id=room_id, room_epoch=room_epoch,
            input_checksum=input_checksum, source_sha256=payload["source_identity"]["sha256"],
            payload=payload, policy_checksum=self.policy.sha256, policy_json=self.policy.as_dict(),
            cost_class=computed_cost, arena_key=initial.arena_id, state="QUEUED", status_version=1, generation=0,
            attempt_count=0, prefix_json=[], prefix_checksum=checksum([]))
        self.session.add(job)
        from app.services.fixed_betting import FixedBettingService
        await FixedBettingService(self.session).issue(job)
        await self.session.flush()
        if binding is not None:
            binding.job_id = job.job_id
        await self.session.flush()
        # Presentation runs in its own post-commit transaction and can lose the
        # race with claiming; in that case the venue remains neutral.
        from app.services.sponsor_boards import schedule_admission_binding
        schedule_admission_binding(self.session, job.battle_uuid)
        return job

    def _limit(self, job, name):
        # A subsequent dispatcher cannot loosen an admitted job's ceiling.
        return min(getattr(self.policy, name), int(job.policy_json[name]))

    async def _verified_source(self, expected_sha256):
        """Fresh bytes under a file fence held through the caller's real COMMIT.

        The transaction owns the handles, including rollback/session-close paths.
        An idle claim never enters this method. Database ownership still comes
        exclusively from the existing budget/job locks and deferred lease fence.
        """
        from .source_fence import SourceFence, SourceFenceError

        session = self.session.sync_session
        transaction = session.get_transaction()
        if transaction is None:
            raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "source fence requires a transaction")
        guards = session.info.setdefault("execution_source_fences", {})
        if transaction not in guards:
            guard = SourceFence()
            try:
                guard.acquire()
            except SourceFenceError as exc:
                guard.close()
                raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "source fence unavailable") from exc
            guards[transaction] = guard
        if not session.info.get("execution_source_fence_listeners"):
            def before_commit(sync_session):
                try:
                    for guard in sync_session.info.get("execution_source_fences", {}).values():
                        guard.verify_inventory()
                except SourceFenceError as exc:
                    raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "source inventory changed") from exc

            def transaction_end(sync_session, ended):
                guard = sync_session.info.get("execution_source_fences", {}).pop(ended, None)
                if guard is not None:
                    guard.close()

            event.listen(session, "before_commit", before_commit)
            event.listen(session, "after_transaction_end", transaction_end)
            session.info["execution_source_fence_listeners"] = True
        actual = await asyncio.to_thread(source_identity)
        try:
            guards[transaction].verify_inventory()
        except SourceFenceError as exc:
            raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "source inventory changed") from exc
        if actual["sha256"] != expected_sha256:
            raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "installed execution package")
        return actual

    async def claim(self, owner, *, source_sha256):
        if not self.policy.enabled:
            return None
        if not isinstance(owner, str) or not 1 <= len(owner) <= 128:
            raise ExecutionError("INVALID_EXECUTION_OWNER")
        await self._budget()
        from .training_worker import training_turn
        if await training_turn(self.session):
            return None
        if await self._count(ACTIVE) >= self.policy.max_running:
            return None
        heavy_full = await self._count(ACTIVE, heavy=True) >= self.policy.max_heavy
        # Select only a scalar key: neither decode nor lock all queued payloads.
        # The budget serializes admission; SKIP LOCKED preserves the established
        # ability to defer a row currently held by another transaction.
        # Closed contract constants stay SQL literals so PostgreSQL can prove
        # the partial-index predicates even for a generic prepared query plan.
        query = select(CombatExecutionJob.job_id).where(text(
            "combat_execution_jobs.state IN ('QUEUED', 'RETRY_PENDING')"))
        active_arena = aliased(CombatExecutionJob)
        query = query.where(CombatExecutionJob.eligible_at <= func.clock_timestamp(), ~select(active_arena.job_id).where(
            active_arena.state.in_(ACTIVE), active_arena.arena_key == CombatExecutionJob.arena_key).exists())
        if heavy_full:
            query = query.where(CombatExecutionJob.cost_class == literal_column("'light'"))
        query = query.order_by(CombatExecutionJob.queued_at, CombatExecutionJob.job_id).limit(1).with_for_update(skip_locked=True)
        verified = False
        for _ in range(self.policy.max_queued + self.policy.max_running):
            candidate_id = await self.session.scalar(query)
            if candidate_id is None:
                return None
            if not verified:
                await self._verified_source(source_sha256)
                verified = True
            job = await self.session.get(CombatExecutionJob, candidate_id, populate_existing=True)
            # Row and admission budget remain locked across verification. This
            # is authoritative revalidation, not permission from a cached hint.
            if job.state not in PENDING or (heavy_full and job.cost_class == "heavy"):
                raise ExecutionError("EXECUTION_ADMISSION_REJECTED", "candidate changed under lock")
            now = await self._now()
            if job.source_sha256 != source_sha256:
                # Another server version must never compute this battle, and the
                # version that froze it is gone: no winner, heroes and bets return.
                await self._cancel_or_quarantine(job, now, "EXECUTION_SOURCE_MISMATCH")
                continue
            self._identity(job)
            if (now - job.created_at).total_seconds() >= self._limit(job, "max_job_age_seconds") or (
                    now - job.queued_at).total_seconds() >= self._limit(job, "max_queue_age_seconds"):
                await self._cancel_or_quarantine(job, now, "EXECUTION_AGE_EXHAUSTED")
                continue
            if job.attempt_count >= self._limit(job, "max_attempts"):
                await self._cancel_or_quarantine(job, now, "EXECUTION_ATTEMPTS_EXHAUSTED")
                continue
            from app.services.sponsor_boards import freeze_before_claim
            await freeze_before_claim(self.session, job.battle_uuid)
            from app.services.fixed_betting import FixedBettingService
            await FixedBettingService(self.session).close(job)
            secret = secrets.token_hex(32)
            job.generation += 1
            job.attempt_count += 1
            job.owner, job.attempt_id, job.secret_hash = owner, str(uuid4()), _secret_hash(secret)
            job.lease_expires_at = now + timedelta(seconds=self._limit(job, "lease_seconds"))
            job.heartbeat_at = now
            # A source with a real expiry is checked at the first successful
            # start. A replacement worker may neither renew it nor invent a
            # new time basis. Unversioned jobs retain their old lease policy.
            if not any(item.get("valid_until") for source in job.payload.get("physical_sources", ())
                       for item in source.get("profile_pin", {}).get("profile", {}).get("sources", ())):
                job.started_at = None
            await self._transition(job, "LEASED", now, None)
            self.session.add(CombatExecutionAttempt(attempt_id=job.attempt_id, job_id=job.job_id,
                generation=job.generation, owner=owner, state="LEASED", started_at=now))
            await self.session.flush()
            return Lease(job.job_id, owner, job.generation, job.attempt_id, secret)
        return None

    def _credential(self, job, lease):
        return (isinstance(lease, Lease) and type(lease.generation) is int
                and job.owner == lease.owner
                and job.generation == lease.generation and job.attempt_id == lease.attempt_id
                and isinstance(lease.secret, str) and len(lease.secret) == 64
                and all(c in "0123456789abcdef" for c in lease.secret) and isinstance(job.secret_hash, str)
                and hmac.compare_digest(job.secret_hash, _secret_hash(lease.secret)))

    async def _locked(self, lease, *, terminal_ack=False):
        if not isinstance(lease, Lease):
            raise ExecutionError("STALE_EXECUTION_FENCE")
        await self._db_bounds()
        job = await self.session.get(CombatExecutionJob, lease.job_id, with_for_update=True, populate_existing=True)
        if job is None or not self._credential(job, lease):
            raise ExecutionError("STALE_EXECUTION_FENCE")
        if terminal_ack and job.state in TERMINAL:
            return job
        now = await self._now()
        if job.state not in ACTIVE or job.lease_expires_at is None or job.lease_expires_at <= now:
            raise ExecutionError("STALE_EXECUTION_FENCE", "state or DB-time expiry")
        if job.started_at and (now - job.started_at).total_seconds() >= self._limit(job, "max_runtime_seconds"):
            raise ExecutionError("EXECUTION_RUNTIME_EXHAUSTED")
        if (now - job.created_at).total_seconds() >= self._limit(job, "max_job_age_seconds"):
            raise ExecutionError("EXECUTION_AGE_EXHAUSTED")
        context = {"job_id":job.job_id,"owner":lease.owner,"generation":lease.generation,
                   "attempt_id":lease.attempt_id,"secret_hash":job.secret_hash}
        remaining_ms = max(1, int((job.lease_expires_at-now).total_seconds()*1000))
        await self.session.execute(select(
            func.set_config("arena.execution_fence", canonical_bytes(context).decode("ascii"), True),
            func.set_config("idle_in_transaction_session_timeout", str(remaining_ms), True)))
        return job

    async def _flush_fenced(self, job, original_expiry):
        await self.session.flush()
        now = await self._now()
        if original_expiry <= now:
            raise ExecutionError("STALE_EXECUTION_FENCE", "expired during mutation; rollback required")
        if ((now-job.created_at).total_seconds() >= self._limit(job,"max_job_age_seconds")
                or (job.started_at is not None and (now-job.started_at).total_seconds() >= self._limit(job,"max_runtime_seconds"))):
            raise ExecutionError("EXECUTION_AGE_EXHAUSTED", "expired during mutation; rollback required")

    async def _transition(self, job, state, now, error):
        job.state, job.last_error = state, error
        job.status_version += 1
        if state in TERMINAL:
            job.finished_at = now
        if job.attempt_id:
            attempt = await self.session.get(CombatExecutionAttempt, job.attempt_id)
            if attempt is not None:
                attempt.state, attempt.error_code = state, error
                if state not in ACTIVE:
                    attempt.finished_at = now

    async def start(self, lease):
        from .execution_timing import span
        with span("start_lease_checks"):
            job = await self._locked(lease)
        original_expiry = job.lease_expires_at
        with span("start_input_checksum"):
            self._identity(job)
        with span("start_source_fence"):
            await self._verified_source(job.source_sha256)
        if job.state == "LEASED":
            with span("start_loadout_import"):
                from app.services.physical_loadout import verify_execution_sources
            with span("start_loadout_verify"):
                await verify_execution_sources(self.session, job.payload)
            with span("start_profile_import"):
                from app.services.combat_v2.profile_binding import check_start
            # A resumed generation keeps the original authorized start time.
            with span("start_profile_verify"):
                await check_start(self.session, job.payload.get("physical_sources"), instant=job.started_at)
            with span("start_transition"):
                now = await self._now()
                job.started_at = job.started_at or now
                await self._transition(job, "RUNNING", now, None)
            with span("start_flush"):
                await self._flush_fenced(job, original_expiry)
        elif job.state != "RUNNING":
            raise ExecutionError("INVALID_EXECUTION_TRANSITION")
        return job

    async def heartbeat(self, lease):
        job = await self._locked(lease)
        original_expiry = job.lease_expires_at
        now = await self._now()
        job.heartbeat_at = now
        job.lease_expires_at = now + timedelta(seconds=self._limit(job, "lease_seconds"))
        await self._flush_fenced(job, original_expiry)
        return job.lease_expires_at

    async def load_payload(self, lease):
        job = await self._locked(lease)
        self._identity(job)
        return _copy(job.payload)

    async def load_prefix(self, lease):
        job = await self._locked(lease)
        if checksum(job.prefix_json) != job.prefix_checksum:
            raise ExecutionError("EXECUTION_PREFIX_MISMATCH", "stored commitment")
        return _copy(job.prefix_json)

    async def prefix(self, lease, events):
        from app.schemas.combat_v2_replay import InitialBattleState
        from app.services.battle_execution.execution import validate_prefix
        # Validate the growing event prefix away from the event loop and before
        # locking the row. Heartbeats can renew during CPU-heavy validation.
        view = await self.session.get(CombatExecutionJob, lease.job_id, populate_existing=True)
        if view is None:
            raise ExecutionError("STALE_EXECUTION_FENCE")
        initial = _copy(view.payload["initial_state"])
        def prepare():
            detached = _copy(events)
            validate_prefix(InitialBattleState.model_validate(initial), detached)
            return detached, checksum(detached)
        events, events_checksum = await asyncio.to_thread(prepare)
        job = await self._locked(lease)
        original_expiry = job.lease_expires_at
        if (checksum(job.prefix_json) != job.prefix_checksum
                or len(events) < len(job.prefix_json) or events[:len(job.prefix_json)] != job.prefix_json):
            raise ExecutionError("EXECUTION_PREFIX_MISMATCH")
        if events != job.prefix_json:
            job.prefix_json, job.prefix_checksum = events, events_checksum
            job.status_version += 1
        await self._flush_fenced(job, original_expiry)
        return len(events)

    async def stage(self, lease, artifact):
        from app.services.battle_execution.execution import validate_artifact
        if not isinstance(lease, Lease):
            raise ExecutionError("STALE_EXECUTION_FENCE")
        # Detach before asynchronous validation: external mutation cannot change
        # the artifact after authentication or poison the bytes we stage.
        raw = canonical_bytes(artifact)
        if len(raw) > MAX_ARTIFACT_BYTES:
            raise ExecutionError("EXECUTION_ARTIFACT_BUDGET")
        artifact = json.loads(raw)
        view = await self.session.get(CombatExecutionJob, lease.job_id, populate_existing=True)
        if view is None:
            raise ExecutionError("STALE_EXECUTION_FENCE")
        payload = _copy(view.payload)
        await asyncio.to_thread(validate_artifact, payload, artifact, lease.secret)
        packed = await asyncio.to_thread(gzip.compress, raw, mtime=0)
        body_checksum = checksum(artifact["body"])
        job = await self._locked(lease, terminal_ack=True)
        original_expiry = job.lease_expires_at
        if job.payload != payload:
            raise ExecutionError("EXECUTION_INPUT_CHANGED")
        if job.state in TERMINAL:
            if job.artifact_checksum != body_checksum:
                raise ExecutionError("EXECUTION_TERMINAL_CONFLICT")
            return job
        if job.state not in ("RUNNING", "RESULT_READY"):
            raise ExecutionError("INVALID_EXECUTION_TRANSITION", "producer must be started")
        events = artifact["body"]["simulation_result"]["events"]
        if checksum(job.prefix_json) != job.prefix_checksum or events[:len(job.prefix_json)] != job.prefix_json:
            raise ExecutionError("EXECUTION_PREFIX_MISMATCH")
        existing = await self.session.get(CombatExecutionArtifact, job.job_id, populate_existing=True)
        if existing is not None and existing.body_checksum != body_checksum:
            raise ExecutionError("EXECUTION_TERMINAL_CONFLICT", "deterministic retry changed result")
        if existing is None:
            existing = CombatExecutionArtifact(job_id=job.job_id)
            self.session.add(existing)
        existing.generation, existing.attempt_id = lease.generation, lease.attempt_id
        existing.body_checksum, existing.artifact_bytes = body_checksum, packed
        job.artifact_checksum = body_checksum
        if job.state != "RESULT_READY":
            await self._transition(job, "RESULT_READY", await self._now(), None)
        await self._flush_fenced(job, original_expiry)
        return job

    async def finalize(self, lease, artifact=None):
        if artifact is not None:
            await self.stage(lease, artifact)
        job = await self._locked(lease, terminal_ack=True)
        if job.state in TERMINAL:
            return job
        if job.state != "RESULT_READY":
            raise ExecutionError("INVALID_EXECUTION_TRANSITION", "result not staged")
        row = await self.session.get(CombatExecutionArtifact, job.job_id, populate_existing=True)
        if row is None or (row.generation, row.attempt_id) != (lease.generation, lease.attempt_id):
            raise ExecutionError("STALE_EXECUTION_FENCE", "staged attempt")
        artifact = await asyncio.to_thread(_decode_artifact, row.artifact_bytes)
        body = artifact["body"]
        if (checksum(body) != row.body_checksum or row.body_checksum != job.artifact_checksum
                or not hmac.compare_digest(artifact["signature"], hmac.new(
                    lease.secret.encode("ascii"), canonical_bytes(body), hashlib.sha256).hexdigest())):
            raise ExecutionError("INVALID_STAGED_ARTIFACT", "durable commitment")
        await self._verified_source(job.source_sha256)
        from app.schemas.combat_v2_replay import InitialBattleState
        from app.services.combat_v2.simulation_kernel import SimulationResult
        from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
        from app.services.combat_v2.tactical_contract import active
        initial = InitialBattleState.model_validate(job.payload["initial_state"])
        from app.services.physical_loadout import verify_execution_sources
        await verify_execution_sources(self.session, job.payload)
        result = SimulationResult.model_validate(body["simulation_result"])
        service = CombatV2SimulationPersistenceService(self.session)
        if active(initial):
            from app.services.combat_v2.tactical_persistence import persist_result
            await persist_result(service, initial, result)
        else:
            await self._persist_legacy(service, initial, result, job.payload["manifest"])
        now = await self._now()
        terminal = "TECHNICAL_CANCELLED" if result.end_reason == "technical_failure" else "COMPLETED"
        if terminal == "COMPLETED" and "duel_learning" in job.payload:
            from app.services.hero_training import settle_duel
            await settle_duel(self.session, job, body["dodge_counters"])
        if terminal == "COMPLETED" and job.room_id is not None:
            # A raid job has no room here; the raid bridge records its heroes.
            from app.services.hero_hp import record_combat
            await record_combat(self.session, initial, result.events, now)
        await self._transition(job, terminal, now, result.end_reason if terminal == "TECHNICAL_CANCELLED" else None)
        await self._release_room(job, now, terminal, result=result)
        from app.services.fixed_betting import FixedBettingService
        await FixedBettingService(self.session).settle(job,
            refund_reason="TECHNICAL_FAILURE" if terminal == "TECHNICAL_CANCELLED" else None)
        await self._outbox(job)
        await self.session.flush()
        # Recheck after all SQL and before returning staged success. A contender
        # cannot publish while this row remains locked. Caller commits directly.
        if job.lease_expires_at <= await self._now():
            raise ExecutionError("STALE_EXECUTION_FENCE", "expired during finalization; rollback required")
        self.session.info.setdefault("execution_provisional", {})[job.job_id] = self.session.sync_session.get_transaction()
        return job

    async def confirm_finalization(self, lease):
        """Last fenced DB-time check after any caller pre-COMMIT work/hook.

        Must run in the SAME transaction as finalize, immediately before COMMIT.
        It never turns an already expired provisional transaction into authority.
        """
        job = await self._locked(lease, terminal_ack=True)
        provisional = self.session.info.get("execution_provisional", {}).get(job.job_id)
        if job.state not in TERMINAL or (provisional is self.session.sync_session.get_transaction()
                and job.lease_expires_at <= await self._now()):
            raise ExecutionError("STALE_EXECUTION_FENCE", "final COMMIT precondition")
        return job

    async def _persist_legacy(self, service, initial, result, prepared_manifest):
        """Use existing legacy writers and exact terminal comparison, never rerun."""
        from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
        from app.schemas.combat_v2_replay import ReplayManifest
        from app.services.combat_v2.tactical_persistence import rows, event_json, checkpoint_json
        battle = await self.session.scalar(select(CombatV2Battle).where(
            CombatV2Battle.battle_uuid == initial.battle_uuid).with_for_update().execution_options(populate_existing=True))
        manifest_row = await self.session.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id))
        prepared = ReplayManifest.model_validate(prepared_manifest)
        if manifest_row.initial_state_json != initial.model_dump(mode="json"):
            raise ExecutionError("EXECUTION_INPUT_CHANGED")
        checkpoints = service._build_checkpoints(initial_state=initial, simulation_result=result)
        completed = service._build_completed_manifest(prepared_manifest=prepared, simulation_result=result, checkpoints=checkpoints)
        existing_events, existing_checkpoints = await rows(self.session, battle.id)
        if battle.status != "prepared":
            if (manifest_row.manifest_json != completed.model_dump(mode="json")
                    or battle.summary_json != completed.summary.model_dump(mode="json")
                    or [event_json(initial.battle_uuid, e) for e in existing_events] != [e.model_dump(mode="json") for e in result.events]
                    or [checkpoint_json(initial.battle_uuid, c) for c in existing_checkpoints] != [c.model_dump(mode="json") for c in checkpoints]):
                raise ExecutionError("EXECUTION_TERMINAL_CONFLICT")
            return
        service._validate_prepared_package(battle=battle, manifest=ReplayManifest.model_validate(manifest_row.manifest_json), initial_state=initial)
        if existing_events or existing_checkpoints:
            raise ExecutionError("EXECUTION_TERMINAL_CONFLICT", "prepared runtime rows")
        await service.persistence.create_events(battle=battle, events=result.events)
        await service.persistence.create_checkpoints(battle=battle, checkpoints=checkpoints)
        await service.persistence.update_battle_completion(battle=battle, summary=completed.summary)
        await service.persistence.update_replay_manifest(battle=battle, manifest=completed)

    async def _release_room(self, job, now, terminal, *, result=None):
        if job.room_id is None:
            return
        from app.database.models.battle_room import BattleRoom, BattleRoomStatus
        from app.database.models.combat_v2 import CombatV2Battle
        from app.services.battle_execution.planning import project_terminal_room
        from app.services.tactical_room_cleanup import cleanup_room_terminal_state
        binding = await self.session.get(ExecutionRoomBinding, job.room_id, with_for_update=True, populate_existing=True)
        room = await self.session.get(BattleRoom, job.room_id, with_for_update=True, populate_existing=True)
        if binding is None or room is None or (binding.job_id, binding.epoch) != (job.job_id, job.room_epoch):
            raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "foreign room epoch")
        expected_heroes = set(job.payload["reservation"]["hero_ids"])
        actual_heroes = set((room.team_a_hero_ids or []) + (room.team_b_hero_ids or []))
        if expected_heroes != actual_heroes:
            raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "frozen roster")
        battle = await self.session.get(CombatV2Battle, job.battle_id)
        await project_terminal_room(self.session, job, battle, result=result)
        await cleanup_room_terminal_state(self.session, room,
            final_status=BattleRoomStatus.completed if terminal == "COMPLETED" else BattleRoomStatus.cancelled,
            reason="durable_execution_terminal", execution_job_id=job.job_id, execution_epoch=job.room_epoch)

    async def _outbox(self, job):
        existing = await self.session.scalar(select(CombatExecutionOutbox).where(CombatExecutionOutbox.job_id == job.job_id))
        if existing is None:
            self.session.add(CombatExecutionOutbox(job_id=job.job_id, payload=await self._status(job)))

    async def _cancel(self, job, now, code):
        from app.database.models.combat_v2 import CombatV2Battle
        from app.schemas.combat_v2_replay import BattleSummary
        battle = await self.session.get(CombatV2Battle, job.battle_id, with_for_update=True, populate_existing=True)
        if battle is None or battle.status != "prepared":
            raise ExecutionError("EXECUTION_TERMINAL_CONFLICT", "infrastructure cancellation requires prepared battle")
        # Invalidate the old prepared authority without inventing a replay or
        # final combat state. The manifest deliberately remains prepared.
        summary = BattleSummary(battle_uuid=job.battle_uuid, status="cancelled", notes=[f"infrastructure:{code}"])
        battle.status, battle.winner_team = "cancelled", None
        battle.finished_at = now.replace(tzinfo=None)
        battle.summary_json = summary.model_dump(mode="json")
        await self._transition(job, "TECHNICAL_CANCELLED", now, code)
        await self._release_room(job, now, "TECHNICAL_CANCELLED")
        from app.services.fixed_betting import FixedBettingService
        await FixedBettingService(self.session).settle(job, refund_reason=code)
        await self._outbox(job)
        await self.session.flush()

    async def _cancel_or_quarantine(self, job, now, code):
        """One inconsistent reservation cannot roll back healthy peers.

        A foreign epoch/result is preserved for explicit integrity repair. Its
        bounded admission slot stays occupied; it is not automatically retried
        or falsely marked as a successful reservation release.
        """
        try:
            async with self.session.begin_nested():
                await self._cancel(job, now, code)
        except ExecutionError as exc:
            if exc.code not in {"EXECUTION_RESERVATION_MISMATCH", "EXECUTION_RESERVATION_OWNERSHIP",
                                "EXECUTION_ROOM_RESULT_CONFLICT", "EXECUTION_TERMINAL_CONFLICT"}:
                raise
            await self.session.refresh(job)
            await self._transition(job, "RECOVERY_BLOCKED", now,
                ("EXECUTION_RECOVERY_INTEGRITY:"+exc.code)[:128])
            from app.services.fixed_betting import FixedBettingService
            await FixedBettingService(self.session).settle(job, refund_reason="RECOVERY_INTEGRITY")
            await self.session.flush()

    async def cancel_pending(self, job_id, *, user_id):
        await self._db_bounds()
        job = await self.session.get(CombatExecutionJob, job_id, with_for_update=True, populate_existing=True)
        if job is None:
            raise ExecutionError("EXECUTION_NOT_FOUND")
        owners = {p.get("user_id") for p in job.payload["initial_state"].get("participants", [])}
        if user_id not in owners:
            raise ExecutionError("EXECUTION_FORBIDDEN")
        if job.state == "TECHNICAL_CANCELLED":
            return job
        if job.state not in (*PENDING, "RECOVERY_BLOCKED"):
            raise ExecutionError("EXECUTION_ALREADY_CLAIMED")
        await self._cancel(job, await self._now(), "MATCH_ABANDONED")
        return job

    async def fail(self, lease, code, *, retryable=True):
        job = await self._locked(lease)
        original_expiry = job.lease_expires_at
        now = await self._now()
        code = str(code)[:128]
        if retryable and job.attempt_count < self._limit(job, "max_attempts"):
            await self._transition(job, "RETRY_PENDING", now, code)
            job.queued_at = now
        else:
            await self._cancel_or_quarantine(job, now, code)
        await self._flush_fenced(job, original_expiry)
        return job

    async def reap(self):
        await self._db_bounds()
        now = await self._now()
        # Filter on small immutable policy/clock fields before transferring and
        # decoding payload/prefix JSON or locking a healthy worker's row. Keep
        # the original sampled DB time and the authoritative post-lock checks.
        job_type = CombatExecutionJob
        db_now = literal(now, type_=DateTime(timezone=True))

        def elapsed_limit(column, name):
            effective = func.least(
                literal(Decimal(getattr(self.policy, name)), type_=Numeric()),
                cast(job_type.policy_json[name].as_string(), Numeric()),
            )
            return func.extract("epoch", db_now - column) >= effective

        due = or_(
            elapsed_limit(job_type.created_at, "max_job_age_seconds"),
            and_(job_type.state.in_(PENDING),
                 elapsed_limit(job_type.queued_at, "max_queue_age_seconds")),
            and_(job_type.state.in_(ACTIVE), job_type.started_at.is_not(None),
                 elapsed_limit(job_type.started_at, "max_runtime_seconds")),
            and_(job_type.state.in_(ACTIVE), job_type.lease_expires_at <= db_now),
            # Left by server versions that blocked such battles and kept the
            # heroes. Integrity conflicts are excluded below.
            job_type.state == "RECOVERY_BLOCKED",
        )
        jobs = (await self.session.scalars(select(CombatExecutionJob).where(
            CombatExecutionJob.state.in_((*ACTIVE, *PENDING, "RECOVERY_BLOCKED")),
            CombatExecutionJob.last_error.is_(None) | ~CombatExecutionJob.last_error.like("EXECUTION_RECOVERY_INTEGRITY:%"),
            due)
            .order_by(CombatExecutionJob.created_at)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))).all()
        changed = []
        for job in jobs:
            aged = (now - job.created_at).total_seconds() >= self._limit(job, "max_job_age_seconds")
            queue_aged = job.state in PENDING and (now-job.queued_at).total_seconds() >= self._limit(job, "max_queue_age_seconds")
            runtime = job.state in ACTIVE and job.started_at is not None and (now-job.started_at).total_seconds() >= self._limit(job, "max_runtime_seconds")
            expired = job.state in ACTIVE and job.lease_expires_at <= now
            blocked = job.state == "RECOVERY_BLOCKED"
            if not (aged or queue_aged or runtime or expired or blocked):
                continue
            if blocked:
                await self._cancel_or_quarantine(job, now, job.last_error or "EXECUTION_RECOVERY_BLOCKED")
            elif aged or queue_aged or job.attempt_count >= self._limit(job, "max_attempts"):
                await self._cancel_or_quarantine(job, now, "EXECUTION_AGE_EXHAUSTED" if aged or queue_aged else "EXECUTION_ATTEMPTS_EXHAUSTED")
            else:
                await self._transition(job, "RETRY_PENDING", now, "EXECUTION_RUNTIME_EXHAUSTED" if runtime else "EXECUTION_LEASE_EXPIRED")
                job.queued_at = now
            changed.append(job.job_id)
        await self.session.flush()
        return changed

    async def _status(self, job):
        from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
        battle = await self.session.get(CombatV2Battle, job.battle_id, populate_existing=True)
        manifest = await self.session.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == job.battle_id))
        replay_available = (battle is not None and battle.status != "prepared" and manifest is not None
            and manifest.manifest_json.get("summary", {}).get("status") in ("completed", "cancelled"))
        now = await self._now()
        return {"contract": "execution_status_v1", "job_id": job.job_id, "battle_uuid": job.battle_uuid,
            "room_id": job.room_id, "state": job.state, "status_version": job.status_version,
            "terminal": job.state in TERMINAL,
            "result_available": job.state in TERMINAL, "replay_available": replay_available,
            "winner_team": battle.winner_team if replay_available and job.state == "COMPLETED" else None,
            "error_code": job.last_error, "arena_key": job.arena_key,
            "queued_at": job.queued_at.isoformat(), "eligible_at": job.eligible_at.isoformat(),
            "queue_age_seconds": max(0, (now - job.queued_at).total_seconds()) if job.state in PENDING else 0,
            "wait_seconds": max(0, ((job.started_at or job.finished_at or now) - job.created_at).total_seconds()),
            "attempt_count": job.attempt_count, "retry_count": max(0, job.attempt_count - 1),
            "queue_position": None,
            "waiting_reason": ("pre_match_window" if job.eligible_at > now else "arena_or_capacity") if job.state in PENDING else None}

    async def status(self, job_id, *, user_id=None, admin=False):
        job = await self.session.get(CombatExecutionJob, job_id, populate_existing=True)
        if job is None:
            raise ExecutionError("EXECUTION_NOT_FOUND")
        participants = {x.get("user_id") for x in job.payload["initial_state"].get("participants", [])}
        if not admin and (type(user_id) is not int or user_id <= 0 or user_id not in participants):
            raise ExecutionError("EXECUTION_FORBIDDEN")
        return await self._status(job)

    async def queue(self):
        now = await self._now()
        oldest = await self.session.scalar(select(func.min(CombatExecutionJob.queued_at)).where(CombatExecutionJob.state.in_(PENDING)))
        retries = await self.session.scalar(select(func.coalesce(func.sum(CombatExecutionJob.attempt_count - 1), 0)).where(CombatExecutionJob.attempt_count > 1))
        active = (await self.session.execute(select(CombatExecutionJob.job_id, CombatExecutionJob.arena_key,
            CombatExecutionJob.state, CombatExecutionJob.attempt_count).where(CombatExecutionJob.state.in_(ACTIVE)))).mappings().all()
        return {"outstanding": await self._count((*PENDING, *ACTIVE, "RECOVERY_BLOCKED")),
            "queued": await self._count(PENDING), "running": await self._count(ACTIVE),
            "heavy": await self._count(ACTIVE, heavy=True), "blocked": await self._count(("RECOVERY_BLOCKED",)),
            "oldest_queue_age_seconds": max(0, (now-oldest).total_seconds()) if oldest else 0,
            "retry_count": int(retries), "active_jobs": [dict(row) for row in active],
            "ordering": "eligible FIFO by queued_at, job_id; busy arenas skipped; retries join tail",
            "limits": self.policy.as_dict()}

    async def claim_outbox(self, owner):
        await self._db_bounds()
        now = await self._now()
        row = await self.session.scalar(select(CombatExecutionOutbox).where(
            CombatExecutionOutbox.delivered_at.is_(None),
            (CombatExecutionOutbox.lease_expires_at.is_(None)) | (CombatExecutionOutbox.lease_expires_at <= now))
            .order_by(CombatExecutionOutbox.id).with_for_update(skip_locked=True).limit(1))
        if row is None:
            return None
        secret = secrets.token_hex(32)
        row.owner, row.secret_hash = owner, _secret_hash(secret)
        row.generation += 1
        row.lease_expires_at = now + timedelta(seconds=self.policy.lease_seconds)
        await self.session.flush()
        return OutboxLease(row.id, owner, row.generation, secret, _copy(row.payload))

    async def acknowledge_outbox(self, lease):
        await self._db_bounds()
        row = await self.session.get(CombatExecutionOutbox, lease.id, with_for_update=True, populate_existing=True)
        if (row is None or row.owner != lease.owner or row.generation != lease.generation
                or not hmac.compare_digest(row.secret_hash or "", _secret_hash(lease.secret))):
            raise ExecutionError("STALE_OUTBOX_FENCE")
        if row.delivered_at is not None:
            return
        if row.lease_expires_at <= await self._now():
            raise ExecutionError("STALE_OUTBOX_FENCE")
        row.delivered_at = await self._now()
        await self.session.flush()
