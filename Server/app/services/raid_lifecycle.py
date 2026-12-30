"""Canonical Raid V2 lifecycle services.

This module is deliberately a control-plane implementation.  It owns durable
catalog, incarnation, room, reservation, queue, lock/readiness and operator
transitions, but never runs Combat V2 or grants rewards.  Every command is
principal-bound and commits one PostgreSQL transaction; duplicate operation
keys return the original durable identity.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Sequence
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core import mvp_raid_profile as local_raid
from app.database.models.clan import ClanMember, ClanRole, RaidTicket
from app.database.models.hero import Hero, HeroCondition, HeroActivityClaim
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIdentity, RaidBossIncarnation,
    RaidCatalogCategory, RaidCatalogPublication, RaidCatalogVersion,
    RaidCanonicalRoomState, RaidCombatLinkage, RaidCombatLinkageStatus,
    RaidHeroReservation, RaidHeroReservationState, RaidIncarnationState,
    RaidLifecycleLease, RaidLifecycleLeaseStatus, RaidLifecycleTransition,
    RaidOutcome, RaidParticipantRole, RaidParticipantState, RaidQueueStatus,
    RaidRoomCancellationVote, RaidRoomClan, RaidRoomLockSnapshot,
    RaidRoomParticipant, RaidSettlementState, RaidTicketReservation,
    RaidContributionSnapshot, RaidRewardSettlement, RaidSettlementEffect, RaidOutbox,
    RaidTicketReservationState,
)
from app.services.combat_v2.arena.arena_loader import load_arena_definition, load_default_arena_definition
from app.services.combat_v2.hero_combat_input import (
    RAID_LEGACY, RaidProjectionContext, capture_hero_combat_input,
)
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from app.services.raid_phase2h_faults import inject as phase2h_fault_inject
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest, CombatV2BattleEvent, CombatV2BattleCheckpoint


UTC = timezone.utc
ACTIVE_RESERVATION_STATES = (
    RaidHeroReservationState.PREPARING.value,
    RaidHeroReservationState.LOCKED.value,
    RaidHeroReservationState.READY_COUNTDOWN.value,
    RaidHeroReservationState.STARTING.value,
    RaidHeroReservationState.RUNNING.value,
)
ACTIVE_INCARNATION_STATES = (
    RaidIncarnationState.SCHEDULED.value,
    RaidIncarnationState.ALIVE.value,
    RaidIncarnationState.CHALLENGED.value,
    RaidIncarnationState.RESPAWN_PENDING.value,
)


class RaidLifecycleError(Exception):
    """Typed service failure suitable for an HTTP or worker boundary."""

    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ActorContext:
    user_id: int | None
    role: str = "user"
    actor_type: str = "USER"

    @classmethod
    def from_value(cls, value: Any, *, actor_type: str | None = None) -> "ActorContext":
        if value is None:
            return cls(None, "worker", actor_type or "WORKER")
        if isinstance(value, cls):
            return cls(value.user_id, value.role, actor_type or value.actor_type)
        if isinstance(value, dict):
            uid = value.get("user_id", value.get("id"))
            role = str(value.get("role", "user"))
        else:
            uid = getattr(value, "user_id", getattr(value, "id", None))
            role = str(getattr(value, "role", "user"))
        return cls(int(uid) if uid is not None else None, role, actor_type or ("ADMIN" if role == "admin" else "USER"))

    def require_user(self) -> int:
        if self.user_id is None:
            raise RaidLifecycleError("RAID_PRINCIPAL_REQUIRED", "Authenticated player principal required.", 403)
        return self.user_id

    def require_admin(self) -> None:
        if self.role != "admin":
            raise RaidLifecycleError("RAID_ADMIN_REQUIRED", "Administrator/operator principal required.", 403)


def now_utc() -> datetime:
    return datetime.now(UTC)


def _value(value: Any) -> str:
    return str(getattr(value, "value", value))


def _uuid() -> str:
    return str(uuid4())


def _error_from_integrity(exc: IntegrityError, *, fallback: str = "RAID_IDEMPOTENCY_CONFLICT") -> RaidLifecycleError:
    text = str(exc).lower()
    if "active_hero" in text or "ix_raid_active_hero" in text or "hero" in text and "unique" in text:
        return RaidLifecycleError("RAID_HERO_ALREADY_RESERVED", "Hero is already reserved in another active raid room.")
    if "participant_room_hero" in text:
        return RaidLifecycleError("RAID_HERO_ALREADY_RESERVED", "Hero is already registered in this room.")
    if "room_creator_idempotency" in text:
        return RaidLifecycleError("RAID_ROOM_IDEMPOTENCY_CONFLICT", "Room idempotency key already belongs to another request.")
    if "start_operation" in text:
        return RaidLifecycleError("RAID_DUPLICATE_START", "Start operation has already been claimed.")
    if "challenge_operation" in text:
        return RaidLifecycleError("RAID_DUPLICATE_CHALLENGE", "Challenge operation has already been claimed.")
    return RaidLifecycleError(fallback, "The lifecycle operation conflicts with an existing durable identity.")


async def _commit(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise


async def _transition(
    session: AsyncSession,
    *,
    room: CanonicalRaidRoom | None = None,
    incarnation: RaidBossIncarnation | None = None,
    actor: ActorContext,
    operation: str,
    operation_key: str,
    to_state: str,
    expected_version: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> RaidLifecycleTransition:
    existing = await session.scalar(select(RaidLifecycleTransition).where(RaidLifecycleTransition.operation_key == operation_key))
    if existing:
        # A retry must be reconciled by its command *before* changing a vote,
        # reservation or linkage. A prior transition cannot certify new writes.
        raise RaidLifecycleError("RAID_OPERATION_KEY_CONFLICT", "The transition key is already in use.")
    from_state = _value(room.state if room is not None else incarnation.state) if (room is not None or incarnation is not None) else None
    current_version = room.state_version if room is not None else (incarnation.state_version if incarnation is not None else None)
    if expected_version is not None and current_version != expected_version:
        raise RaidLifecycleError("RAID_STATE_VERSION_CONFLICT", "Lifecycle state version is stale.")
    if room is not None:
        room.state = to_state
        room.state_version = int(room.state_version) + 1
        new_version = room.state_version
    elif incarnation is not None:
        incarnation.state = to_state
        incarnation.state_version = int(incarnation.state_version) + 1
        new_version = incarnation.state_version
    else:
        new_version = None
    row = RaidLifecycleTransition(
        id=_uuid(), room_id=room.id if room else None,
        incarnation_id=incarnation.id if incarnation else None,
        actor_type=actor.actor_type, actor_id=str(actor.user_id) if actor.user_id is not None else None,
        operation=operation, from_state=from_state, to_state=to_state,
        expected_state_version=expected_version, new_state_version=new_version,
        operation_key=operation_key, transition_metadata=metadata or {},
    )
    session.add(row)
    return row


class RaidCatalogService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def publish(
        self,
        actor: Any,
        *,
        operation_key: str,
        catalog_key: str,
        bosses: Sequence[dict[str, Any]],
        policy_snapshot: dict[str, Any] | None = None,
    ) -> RaidCatalogPublication:
        principal = ActorContext.from_value(actor)
        principal.require_admin()
        if not operation_key or len(operation_key) > 160:
            raise RaidLifecycleError("RAID_OPERATION_KEY_REQUIRED", "A bounded idempotency key is required.", 422)
        existing = await self.session.scalar(select(RaidCatalogPublication).where(RaidCatalogPublication.operation_key == operation_key))
        if existing:
            return existing
        local = catalog_key == local_raid.PROFILE and local_raid.matches_policy(policy_snapshot)
        if local:
            await local_raid.require_owned(self.session)
            from app.services.mvp_raid_input import BOSS_CODE
            if (len(bosses) != 1 or bosses[0].get("canonical_code") != BOSS_CODE
                    or _value(bosses[0].get("category")) != "SOLO"
                    or bosses[0].get("max_heroes") != 5
                    or not local_raid.matches_policy(bosses[0].get("policy_snapshot"))):
                raise RaidLifecycleError("MVP_RAID_CATALOG_INVALID", "Local publication requires its single five-hero boss.", 422)
            # Do not replace or deactivate an unrelated authored catalog.
            active = await self.session.scalar(select(RaidCatalogVersion.id).where(RaidCatalogVersion.is_active.is_(True)).with_for_update())
            if active is not None:
                raise RaidLifecycleError("MVP_RAID_CATALOG_CONFLICT", "An active catalog already exists; no replacement is allowed.")
        elif len(bosses) != 9:
            raise RaidLifecycleError("RAID_CATALOG_REQUIRES_NINE_BOSSES", "Canonical publication requires exactly nine bosses.", 422)
        codes = [str(item.get("canonical_code", item.get("code", ""))).strip() for item in bosses]
        if any(not code for code in codes) or len(set(codes)) != len(bosses):
            raise RaidLifecycleError("RAID_DUPLICATE_BOSS_CODE", "Boss codes must be unique within a catalog version.", 422)
        counts = {category: sum(1 for item in bosses if _value(item.get("category")) == category) for category in ("SOLO", "TWO_CLAN", "THREE_CLAN", "APEX")}
        if not local and counts != {"SOLO": 3, "TWO_CLAN": 3, "THREE_CLAN": 2, "APEX": 1}:
            raise RaidLifecycleError("RAID_CATALOG_CATEGORY_LAYOUT_INVALID", "Catalog must contain 3/3/2/1 category layout.", 422)
        prior = await self.session.scalar(select(func.max(RaidCatalogVersion.version)).where(RaidCatalogVersion.catalog_key == catalog_key))
        version = int(prior or 0) + 1
        snapshot = dict(policy_snapshot or {})
        snapshot.setdefault("schema_version", "raid-policy-v2")
        snapshot.setdefault("category_counts", counts)
        catalog = RaidCatalogVersion(id=_uuid(), catalog_key=catalog_key, version=version, is_active=False, policy_snapshot=snapshot)
        self.session.add(catalog)
        await self.session.flush()
        for item, code in zip(bosses, codes):
            category = _value(item.get("category"))
            identity = RaidBossIdentity(
                id=_uuid(), catalog_version_id=catalog.id, canonical_code=code,
                display_name=str(item.get("display_name", item.get("name", code))),
                category=category, max_clans=int(item.get("max_clans", {"SOLO": 1, "TWO_CLAN": 2, "THREE_CLAN": 3, "APEX": 5}[category])),
                max_heroes=int(item.get("max_heroes", 5)), current_level=int(item.get("current_level", 1)),
                current_xp=0, evolution_tier=0, arena_family=str(item.get("arena_family", category.lower())),
                balance_policy_version=str(item.get("balance_policy_version", "raid-policy-v2")),
                policy_snapshot=dict(item.get("policy_snapshot", {})),
            )
            self.session.add(identity)
        if not local:
            await self.session.execute(RaidCatalogVersion.__table__.update().where(RaidCatalogVersion.id != catalog.id).values(is_active=False))
        catalog.is_active = True
        publication = RaidCatalogPublication(
            id=_uuid(), catalog_version_id=catalog.id, operation_key=operation_key,
            publisher_type=principal.actor_type, publisher_id=str(principal.user_id) if principal.user_id else None,
            boss_count=len(bosses), policy_snapshot=snapshot,
        )
        self.session.add(publication)
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_CATALOG_PUBLICATION_CONFLICT") from exc
        return publication

    async def active(self) -> RaidCatalogVersion | None:
        rows = (await self.session.scalars(select(RaidCatalogVersion).where(RaidCatalogVersion.is_active.is_(True)).order_by(RaidCatalogVersion.version.desc()))).all()
        if local_raid.selected():
            return next((row for row in rows if row.catalog_key == local_raid.PROFILE and local_raid.matches_policy(row.policy_snapshot)), None)
        return next(iter(rows), None)


class RaidIncarnationService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def current(self, identity_id: str) -> RaidBossIncarnation | None:
        """Read-only current projection; historical incarnations stay intact."""
        return await self.session.scalar(select(RaidBossIncarnation).where(
            RaidBossIncarnation.boss_identity_id == identity_id).order_by(
                RaidBossIncarnation.incarnation_sequence.desc()).limit(1).execution_options(populate_existing=True))

    @staticmethod
    def _scheduled(identity: RaidBossIdentity, sequence: int, operation_key: str,
                   *, predecessor: RaidBossIncarnation | None = None) -> RaidBossIncarnation:
        seed = hashlib.sha256(f"{identity.id}:{sequence}:{identity.balance_policy_version}".encode()).hexdigest()
        snapshot = {"identity_id": identity.id, "level": identity.current_level,
                    "xp": identity.current_xp, "evolution_tier": identity.evolution_tier}
        if predecessor is not None:
            snapshot.update(predecessor_incarnation_id=predecessor.id,
                predecessor_respawn_at=predecessor.respawn_at.astimezone(UTC).isoformat())
        return RaidBossIncarnation(
            id=str(uuid5(NAMESPACE_URL, f"raid-incarnation:{operation_key}")) if predecessor else _uuid(),
            boss_identity_id=identity.id, incarnation_sequence=sequence,
            state=RaidIncarnationState.SCHEDULED, deterministic_respawn_seed=seed,
            balance_policy_version=identity.balance_policy_version, arena_family=identity.arena_family,
            boss_state_snapshot=snapshot, open_operation_key=operation_key)

    async def _successor_blockers(self, predecessor: RaidBossIncarnation) -> list[str]:
        """Never clear another authority's unfinished work to make a boss spawn."""
        rooms = select(CanonicalRaidRoom.id).where(CanonicalRaidRoom.incarnation_id == predecessor.id)
        linkages = select(RaidCombatLinkage.id).where(RaidCombatLinkage.room_id.in_(rooms))
        settlements = select(RaidRewardSettlement.id).where(RaidRewardSettlement.room_id.in_(rooms))
        victories = select(RaidCombatLinkage.id).where(RaidCombatLinkage.room_id.in_(rooms),
            RaidCombatLinkage.status == "COMPLETED", RaidCombatLinkage.outcome == "RAIDERS_VICTORY")
        checks = {
            "unfinished_room": select(CanonicalRaidRoom.id).where(CanonicalRaidRoom.id.in_(rooms),
                CanonicalRaidRoom.state.notin_(("COMPLETED", "CANCELLED", "EXPIRED", "FAILED_TERMINAL"))),
            "active_reservation": select(RaidHeroReservation.id).where(RaidHeroReservation.room_id.in_(rooms),
                RaidHeroReservation.state.notin_(("RELEASED", "CONSUMED"))),
            "reserved_ticket": select(RaidTicketReservation.id).where(RaidTicketReservation.room_id.in_(rooms),
                RaidTicketReservation.state.in_(("RESERVED", "QUARANTINED"))),
            "unfinished_execution": select(RaidCombatLinkage.id).where(RaidCombatLinkage.room_id.in_(rooms),
                RaidCombatLinkage.status.notin_(("COMPLETED", "FAILED_TERMINAL"))),
            "unsettled_victory": select(RaidCombatLinkage.id).outerjoin(RaidRewardSettlement,
                RaidRewardSettlement.combat_linkage_id == RaidCombatLinkage.id).where(
                    RaidCombatLinkage.id.in_(victories), or_(RaidRewardSettlement.id.is_(None),
                        RaidRewardSettlement.state != "COMPLETED")),
            "unfinished_settlement": select(RaidRewardSettlement.id).where(RaidRewardSettlement.id.in_(settlements),
                RaidRewardSettlement.state != "COMPLETED"),
            "unfinished_effect": select(RaidSettlementEffect.id).where(RaidSettlementEffect.settlement_id.in_(settlements),
                RaidSettlementEffect.state != "APPLIED"),
            "undelivered_outbox": select(RaidOutbox.id).where(RaidOutbox.aggregate_type == "raid_settlement",
                RaidOutbox.aggregate_id.in_(settlements), RaidOutbox.state != "DELIVERED"),
            "unresolved_lease": select(RaidLifecycleLease.id).where(
                RaidLifecycleLease.status.in_(("CLAIMED", "QUARANTINED")), or_(
                    and_(RaidLifecycleLease.subject_type == "INCARNATION", RaidLifecycleLease.subject_id == predecessor.id),
                    and_(RaidLifecycleLease.subject_type.in_(("combat_bridge", "settlement")),
                        RaidLifecycleLease.subject_id.in_(linkages)))),
        }
        blockers = [name for name, query in checks.items() if await self.session.scalar(query.limit(1)) is not None]
        if await self.session.scalar(victories.limit(1)) is None:
            blockers.append("missing_terminal_victory")
        if predecessor.current_challenge_room_id is not None or (
                predecessor.scheduler_lease_expires_at is not None
                and predecessor.scheduler_lease_expires_at > now_utc()):
            blockers.append("incarnation_claim")
        return blockers

    async def schedule_due_local_successor(self, *, identity_id: str) -> RaidBossIncarnation | None:
        """Worker catch-up for the one owned-local boss; no caller clock or reset."""
        if not local_raid.selected():
            return None
        try:
            await local_raid.require_owned(self.session)
            identity = await self.session.scalar(select(RaidBossIdentity).where(
                RaidBossIdentity.id == identity_id).with_for_update().execution_options(populate_existing=True))
            if identity is None or not local_raid.matches_policy(identity.policy_snapshot):
                await _commit(self.session)
                return None
            from app.services.mvp_raid_input import BOSS_CODE, CONTENT_REVISION, boss_definition
            catalog = await self.session.get(RaidCatalogVersion, identity.catalog_version_id)
            if (identity.canonical_code != BOSS_CODE or catalog is None or not catalog.is_active
                    or catalog.catalog_key != local_raid.PROFILE or not local_raid.matches_policy(catalog.policy_snapshot)):
                await _commit(self.session)
                return None
            policy = identity.policy_snapshot or {}
            material = dict(policy.get("reward_policy") or {}).get("local_material")
            expected = boss_definition(material or {})
            if (identity.balance_policy_version != CONTENT_REVISION
                    or any(getattr(getattr(identity, field), "value", getattr(identity, field)) != value
                        for field, value in expected.items())
                    or identity.current_xp != 0 or identity.evolution_tier != 0
                    or policy.get("respawn_seconds") != 86400
                    or (material or {}).get("template_item_id") != settings.MVP_RAID_MATERIAL_TEMPLATE_ID):
                raise RaidLifecycleError("MVP_RAID_SUCCESSOR_CONTENT_CONFLICT", "The approved local boss definition must remain exact.")
            latest = await self.current(identity.id)
            # Re-read authoritative UTC only after the per-boss lock was acquired.
            now = now_utc()
            if (latest is None or _value(latest.state) != "DEFEATED" or latest.defeated_at is None
                    or latest.respawn_at is None or latest.respawn_at > now):
                await _commit(self.session)
                return latest if latest is not None and _value(latest.state) != "DEFEATED" else None
            if await self._successor_blockers(latest):
                await _commit(self.session)
                return None
            predecessor_revision = latest.balance_policy_version
            if predecessor_revision not in (CONTENT_REVISION, "mvp-vault-warden-r2"):
                raise RaidLifecycleError("MVP_RAID_SUCCESSOR_CONTENT_CONFLICT", "Unknown predecessor revision.")
            continuing_r2 = predecessor_revision == "mvp-vault-warden-r2"
            if continuing_r2:
                from app.services.vault_warden_incarnation_v2 import verify_settled_predecessor_candidate
                from app.services.vault_warden_content_v2 import candidate_definition
                previous_state = dict(latest.boss_state_snapshot or {})
                previous_plan = previous_state.get("warden_r2_candidate")
                try:
                    if not isinstance(previous_plan, dict):
                        raise ValueError("missing predecessor candidate")
                    # A completed predecessor is historical evidence, not an
                    # executable new fight. Verify its frozen content and
                    # binding after the deadline and blocker checks above;
                    # the new successor below is fingerprinted and verified
                    # against the current runtime before it can be created.
                    verify_settled_predecessor_candidate(previous_plan,
                        expected_policy=candidate_definition(material)["policy_snapshot"])
                    if (previous_plan["boss_identity_id"] != identity.id
                            or previous_plan["incarnation_id"] != latest.id
                            or previous_plan["incarnation_sequence"] != latest.incarnation_sequence
                            or any(previous_state.get(key) != value for key, value in previous_plan["boss_state_snapshot"].items())):
                        raise ValueError("predecessor candidate binding mismatch")
                except (ValueError, KeyError, TypeError) as exc:
                    raise RaidLifecycleError("MVP_RAID_R2_CANDIDATE_INVALID", "Predecessor r2 candidate or runtime changed.") from exc
            operation_key = f"{local_raid.PROFILE}:successor:{latest.id}"
            row = self._scheduled(identity, int(latest.incarnation_sequence) + 1,
                operation_key, predecessor=latest)
            if continuing_r2 or os.environ.get("MVP_WARDEN_R2_SUCCESSOR") == "explicit-local-r2-v1":
                from app.services.vault_warden_incarnation_v2 import prepare_successor_candidate, verify_successor_candidate
                identity_data = {field: _value(getattr(identity, field)) if field == "category" else getattr(identity, field)
                                 for field in expected}
                identity_data.update(id=identity.id, current_xp=identity.current_xp, evolution_tier=identity.evolution_tier)
                predecessor_data = dict(id=latest.id, boss_identity_id=latest.boss_identity_id,
                    incarnation_sequence=latest.incarnation_sequence, state=_value(latest.state),
                    defeated_at=latest.defeated_at, respawn_at=latest.respawn_at)
                plan = prepare_successor_candidate(identity=identity_data, predecessor=predecessor_data, opt_in=True)
                verify_successor_candidate(plan)
                if (plan["incarnation_id"] != row.id or plan["incarnation_sequence"] != row.incarnation_sequence
                        or plan["boss_identity_id"] != identity.id or plan["open_operation_key"] != operation_key):
                    raise RaidLifecycleError("MVP_RAID_R2_CANDIDATE_INVALID", "Successor candidate identity mismatch.")
                row.balance_policy_version = plan["balance_policy_version"]
                row.deterministic_respawn_seed = plan["deterministic_respawn_seed"]
                row.boss_state_snapshot = {**plan["boss_state_snapshot"], "warden_r2_candidate": plan}
            self.session.add(row)
            await _transition(self.session, incarnation=row, actor=ActorContext(None, "worker", "WORKER"),
                operation="INCARNATION_SCHEDULE", operation_key=f"transition:{operation_key}",
                to_state="SCHEDULED", metadata={"sequence": row.incarnation_sequence,
                    "predecessor_incarnation_id": latest.id,
                    "predecessor_respawn_at": latest.respawn_at.astimezone(UTC).isoformat()})
            await _commit(self.session)
            return row
        except BaseException:
            await self.session.rollback()
            raise

    async def schedule(self, actor: Any, *, identity_id: str, operation_key: str) -> RaidBossIncarnation:
        principal = ActorContext.from_value(actor, actor_type="WORKER" if actor is None else None)
        if principal.actor_type not in {"WORKER", "ADMIN"}:
            principal.require_admin()
        existing = await self.session.scalar(select(RaidBossIncarnation).where(RaidBossIncarnation.open_operation_key == operation_key))
        if existing:
            return existing
        identity = await self.session.scalar(select(RaidBossIdentity).where(RaidBossIdentity.id == identity_id).with_for_update())
        if not identity:
            raise RaidLifecycleError("RAID_BOSS_NOT_FOUND", "Canonical boss identity not found.", 404)
        if local_raid.matches_policy(identity.policy_snapshot):
            await local_raid.require_owned(self.session)
            latest = await self.current(identity.id)
            if latest is not None:
                # Repeated installer/admin intents never bypass the worker's deadline.
                await _commit(self.session)
                return latest
        active = await self.session.scalar(select(RaidBossIncarnation).where(RaidBossIncarnation.boss_identity_id == identity.id, RaidBossIncarnation.state.in_(ACTIVE_INCARNATION_STATES)).with_for_update())
        if active:
            return active
        last = await self.session.scalar(select(func.max(RaidBossIncarnation.incarnation_sequence)).where(RaidBossIncarnation.boss_identity_id == identity.id))
        sequence = int(last or 0) + 1
        row = self._scheduled(identity, sequence, operation_key)
        self.session.add(row)
        await _transition(self.session, incarnation=row, actor=principal, operation="INCARNATION_SCHEDULE", operation_key=f"transition:{operation_key}", to_state=RaidIncarnationState.SCHEDULED.value, metadata={"sequence": sequence})
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_INCARNATION_ALREADY_EXISTS") from exc
        return row

    async def open_due(self, actor: Any, *, incarnation_id: str, operation_key: str) -> RaidBossIncarnation:
        principal = ActorContext.from_value(actor, actor_type="WORKER" if actor is None else None)
        if principal.actor_type not in {"WORKER", "ADMIN"}:
            principal.require_admin()
        row = await self.session.scalar(select(RaidBossIncarnation).where(RaidBossIncarnation.id == incarnation_id).with_for_update())
        if not row:
            raise RaidLifecycleError("RAID_INCARNATION_NOT_FOUND", "Canonical incarnation not found.", 404)
        if row.state == RaidIncarnationState.ALIVE:
            return row
        if row.state not in {RaidIncarnationState.SCHEDULED, RaidIncarnationState.RESPAWN_PENDING}:
            raise RaidLifecycleError("RAID_INCARNATION_STATE_CONFLICT", "Incarnation is not schedulable.")
        identity = await self.session.get(RaidBossIdentity, row.boss_identity_id)
        if identity is not None and local_raid.matches_policy(identity.policy_snapshot):
            await local_raid.require_owned(self.session)
            current = await self.current(identity.id)
            if current is None or current.id != row.id:
                raise RaidLifecycleError("RAID_INCARNATION_NOT_CURRENT", "Only the current local incarnation may open.")
            predecessor_id = (row.boss_state_snapshot or {}).get("predecessor_incarnation_id")
            if predecessor_id:
                predecessor = await self.session.get(RaidBossIncarnation, predecessor_id)
                if (predecessor is None or predecessor.boss_identity_id != identity.id
                        or _value(predecessor.state) != "DEFEATED" or predecessor.respawn_at is None
                        or predecessor.respawn_at > now_utc()):
                    raise RaidLifecycleError("RAID_RESPAWN_NOT_DUE", "The persisted predecessor deadline is not due.")
        row.spawned_at = row.spawned_at or now_utc()
        await _transition(self.session, incarnation=row, actor=principal, operation="INCARNATION_OPEN", operation_key=operation_key, to_state=RaidIncarnationState.ALIVE.value)
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_INCARNATION_OPEN_CONFLICT") from exc
        return row

    @staticmethod
    def deterministic_respawn(*, defeated_at: datetime, base_delay_seconds: int, level_delay_seconds: int, level: int, max_delay_seconds: int, seed: str) -> datetime:
        jitter_seconds = int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) % max(1, min(3600, base_delay_seconds // 10 or 1))
        delay = min(max_delay_seconds, base_delay_seconds + (max(0, level - 1) * level_delay_seconds) + jitter_seconds)
        return defeated_at.astimezone(UTC) + timedelta(seconds=delay)


class RaidRoomService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _room(self, room_id: str, *, lock: bool = False) -> CanonicalRaidRoom:
        stmt = select(CanonicalRaidRoom).where(CanonicalRaidRoom.id == str(room_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        room = await self.session.scalar(stmt)
        if not room:
            raise RaidLifecycleError("RAID_ROOM_NOT_FOUND", "Canonical raid room not found.", 404)
        return room

    async def create(self, actor: Any, *, incarnation_id: str, category: str, idempotency_key: str, clan_id: int | None = None) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        existing = await self.session.scalar(select(CanonicalRaidRoom).where(CanonicalRaidRoom.creator_user_id == user_id, CanonicalRaidRoom.room_idempotency_key == idempotency_key))
        if existing:
            if existing.incarnation_id != incarnation_id or _value(existing.room_category) != _value(category):
                raise RaidLifecycleError("RAID_OPERATION_KEY_CONFLICT", "Room key belongs to a different intent.")
            return existing
        incarnation = await self.session.scalar(select(RaidBossIncarnation).where(RaidBossIncarnation.id == incarnation_id, RaidBossIncarnation.state == RaidIncarnationState.ALIVE).with_for_update())
        if not incarnation:
            raise RaidLifecycleError("RAID_INCARNATION_NOT_ALIVE", "Rooms may target only an alive incarnation.")
        identity = await self.session.get(RaidBossIdentity, incarnation.boss_identity_id)
        if not identity or _value(category) != _value(identity.category):
            raise RaidLifecycleError("RAID_CATEGORY_MISMATCH", "Room category does not match the catalog identity.", 422)
        local = local_raid.matches_policy(identity.policy_snapshot)
        if local or local_raid.selected():
            await local_raid.require_owned(self.session)
            if not local:
                raise RaidLifecycleError("MVP_RAID_BOSS_NOT_ENABLED", "Only the named local boss is admitted by this profile.", 403)
            current = await RaidIncarnationService(self.session).current(identity.id)
            if current is None or current.id != incarnation.id:
                raise RaidLifecycleError("RAID_INCARNATION_NOT_CURRENT", "A new room must target the current local incarnation.")
        required_clans = {"SOLO": 1, "TWO_CLAN": 2, "THREE_CLAN": 3, "APEX": 5}.get(_value(category), 1)
        capacity = {"max_heroes": min(5, int(identity.max_heroes)), "category": _value(category)}
        if local:
            capacity["local_profile"] = local_raid.marker()
        room = CanonicalRaidRoom(
            id=_uuid(), incarnation_id=incarnation.id, creator_user_id=user_id, raid_leader_user_id=user_id,
            room_category=_value(category), state=RaidCanonicalRoomState.PREPARING,
            room_idempotency_key=idempotency_key, capacity_snapshot=capacity,
            clan_count_required=required_clans, hero_count_required=2 if local else (1 if _value(category) == "SOLO" else required_clans),
            preparing_expires_at=now_utc() + timedelta(minutes=30), empty_expires_at=now_utc() + timedelta(minutes=2),
            preparing_last_activity_at=now_utc(), queue_status=RaidQueueStatus.NONE,
            cancellation_votes_required=1 if _value(category) == "SOLO" else required_clans,
        )
        self.session.add(room)
        await self.session.flush()
        await _transition(self.session, room=room, actor=principal, operation="ROOM_CREATE", operation_key=f"transition:{idempotency_key}", to_state=RaidCanonicalRoomState.PREPARING.value, metadata={"category": _value(category)})
        if clan_id is not None:
            await self._assert_clan_officer(principal, clan_id)
            self.session.add(RaidRoomClan(id=_uuid(), room_id=room.id, clan_id=clan_id, role="LEADER", accepted=True, officer_user_id=user_id))
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_ROOM_IDEMPOTENCY_CONFLICT") from exc
        return room

    async def _assert_clan_officer(self, actor: ActorContext, clan_id: int) -> ClanMember:
        user_id = actor.require_user()
        member = await self.session.scalar(select(ClanMember).where(ClanMember.clan_id == clan_id, ClanMember.user_id == user_id))
        if not member or _value(member.role).lower() not in {"leader", "co_leader", "officer", "raid_captain"}:
            raise RaidLifecycleError("RAID_CLAN_OFFICER_REQUIRED", "Clan leader/officer authority required.", 403)
        return member

    async def join(self, actor: Any, *, room_id: str, hero_id: int, operation_key: str,
                   clan_id: int | None = None, expected_owner_epoch: int | None = None) -> RaidRoomParticipant:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        existing = await self.session.scalar(select(RaidRoomParticipant).where(RaidRoomParticipant.operation_key == operation_key))
        if existing:
            if (existing.user_id != user_id or existing.room_id != room_id
                    or existing.hero_id != hero_id or existing.clan_id != clan_id
                    or (expected_owner_epoch is not None and
                        existing.expected_hero_ownership_version != expected_owner_epoch)):
                raise RaidLifecycleError("RAID_OPERATION_KEY_CONFLICT", "Join key belongs to a different actor or intent.")
            return existing
        room = await self._room(room_id, lock=True)
        if local_raid.matches_policy(room.capacity_snapshot):
            await local_raid.require_owned(self.session)
        if room.state != RaidCanonicalRoomState.PREPARING:
            raise RaidLifecycleError("RAID_ROOM_NOT_PREPARING", "Hero registration is closed after lock.")
        active_count = await self.session.scalar(select(func.count()).select_from(RaidRoomParticipant).where(RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.participant_state.in_((RaidParticipantState.ACTIVE.value, RaidParticipantState.DISCONNECTED.value))))
        max_heroes = min(5, int((room.capacity_snapshot or {}).get("max_heroes", 5)))
        if int(active_count or 0) >= max_heroes:
            raise RaidLifecycleError("RAID_ROOM_FULL", "Room capacity is full.")
        if clan_id is not None:
            await self._assert_clan_member(user_id, clan_id, room.id)
        hero = await self.session.scalar(select(Hero).where(Hero.id == hero_id).with_for_update(of=Hero).execution_options(populate_existing=True))
        if not hero or int(hero.owner_id) != user_id:
            raise RaidLifecycleError("RAID_HERO_OWNERSHIP_FORBIDDEN", "Authenticated actor does not own this hero.", 403)
        from app.services.hero_activity import require_owner_epoch
        require_owner_epoch(hero, expected_owner_epoch)
        from app.services import hero_hp
        if hero_hp.enabled() and not (hero.is_deleted or hero.is_dead):
            from app.services.hero_operational_state import validate_hero_for_combat_engagement
            await validate_hero_for_combat_engagement(self.session, hero)
            await hero_hp.admit_to_raid(self.session, hero)
        if bool(getattr(hero, "is_deleted", False)) or bool(getattr(hero, "is_dead", False)) or int(getattr(hero, "current_hp", 0)) < int(getattr(hero, "max_hp_override", None) or getattr(hero, "current_hp", 0)):
            raise RaidLifecycleError("RAID_HERO_NOT_ELIGIBLE", "Hero is not at full eligible health.")
        from app.services.hero_operational_state import validate_hero_for_raid_engagement
        await validate_hero_for_raid_engagement(self.session, hero)
        reservation = RaidHeroReservation(id=_uuid(), room_id=room.id, user_id=user_id,
            hero_id=hero_id, clan_id=clan_id, state=RaidHeroReservationState.PREPARING,
            reservation_business_key=f"{room.id}:{hero_id}", expected_hero_ownership_version=hero.owner_epoch)
        participant = RaidRoomParticipant(id=_uuid(), room_id=room.id, user_id=user_id, hero_id=hero_id, clan_id=clan_id, reservation_id=reservation.id, role=RaidParticipantRole.LEADER if user_id == room.raid_leader_user_id and not await self.session.scalar(select(RaidRoomParticipant.id).where(RaidRoomParticipant.room_id == room.id)) else RaidParticipantRole.PARTICIPANT, operation_key=operation_key)
        participant.expected_hero_ownership_version = hero.owner_epoch
        self.session.add(reservation)
        self.session.add(participant)
        room.preparing_last_activity_at = now_utc()
        room.empty_expires_at = now_utc() + timedelta(minutes=2)
        room.state_version += 1
        await self._reset_readiness(room.id)
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_HERO_ALREADY_RESERVED") from exc
        return participant

    async def _assert_clan_member(self, user_id: int, clan_id: int, room_id: str) -> None:
        member = await self.session.scalar(select(ClanMember).where(ClanMember.user_id == user_id,
            ClanMember.clan_id == clan_id).with_for_update().execution_options(populate_existing=True))
        if not member:
            raise RaidLifecycleError("RAID_CLAN_NOT_ACCEPTED", "Actor is not a member of the selected clan.", 403)
        accepted = await self.session.scalar(select(RaidRoomClan).where(RaidRoomClan.room_id == room_id,
            RaidRoomClan.clan_id == clan_id, RaidRoomClan.accepted.is_(True))
            .with_for_update().execution_options(populate_existing=True))
        if not accepted:
            raise RaidLifecycleError("RAID_CLAN_NOT_ACCEPTED", "Clan participation has not been accepted.")

    async def _reset_readiness(self, room_id: str) -> None:
        await self.session.execute(RaidRoomParticipant.__table__.update().where(RaidRoomParticipant.room_id == room_id, RaidRoomParticipant.participant_state.in_((RaidParticipantState.ACTIVE.value, RaidParticipantState.DISCONNECTED.value))).values(is_ready=False, readiness_at=None, readiness_state_version=RaidRoomParticipant.readiness_state_version + 1))

    async def leave(self, actor: Any, *, room_id: str, hero_id: int, operation_key: str) -> None:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        room = await self._room(room_id, lock=True)
        if room.state != RaidCanonicalRoomState.PREPARING:
            raise RaidLifecycleError("RAID_ROOM_LOCKED", "Participants cannot leave after lock.")
        participant = await self.session.scalar(select(RaidRoomParticipant).where(RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.hero_id == hero_id, RaidRoomParticipant.user_id == user_id, RaidRoomParticipant.participant_state.in_((RaidParticipantState.ACTIVE.value, RaidParticipantState.DISCONNECTED.value))).with_for_update())
        if not participant:
            raise RaidLifecycleError("RAID_PARTICIPANT_NOT_FOUND", "Participant is not registered.", 404)
        reservation = await self.session.scalar(
            select(RaidHeroReservation)
            .where(RaidHeroReservation.id == participant.reservation_id)
            .with_for_update()
        )
        participant.participant_state = RaidParticipantState.LEFT
        participant.removed_at = now_utc()
        if reservation:
            reservation.state = RaidHeroReservationState.RELEASED
            reservation.released_at = now_utc()
            reservation.terminal_at = now_utc()
        room.state_version += 1
        room.preparing_last_activity_at = now_utc()
        await self._reset_readiness(room.id)
        await _transition(self.session, room=room, actor=principal, operation="PARTICIPANT_LEAVE", operation_key=operation_key, to_state=_value(room.state), metadata={"hero_id": hero_id})
        await _commit(self.session)

    async def queue(self, actor: Any, *, room_id: str, operation_key: str) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        room = await self._room(room_id, lock=True)
        member = await self.session.scalar(select(RaidRoomParticipant.id).where(RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.user_id == user_id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value).limit(1))
        if principal.role != "admin" and user_id != room.creator_user_id and member is None:
            raise RaidLifecycleError("RAID_PARTICIPANT_REQUIRED", "Only a room member may queue its challenge.", 403)
        if local_raid.matches_policy(room.capacity_snapshot):
            await local_raid.require_owned(self.session)
        if room.state != RaidCanonicalRoomState.PREPARING:
            raise RaidLifecycleError("RAID_ROOM_NOT_PREPARING", "Only preparing rooms may queue.")
        if room.queue_status in {RaidQueueStatus.QUEUED, RaidQueueStatus.ACTIVE_CHALLENGER}:
            return room
        count = await self.session.scalar(select(func.count()).select_from(CanonicalRaidRoom).where(CanonicalRaidRoom.incarnation_id == room.incarnation_id, CanonicalRaidRoom.queue_status.in_((RaidQueueStatus.QUEUED.value, RaidQueueStatus.ACTIVE_CHALLENGER.value))))
        room.queue_position = int(count or 0) + 1
        room.queue_status = RaidQueueStatus.QUEUED
        room.challenge_operation_key = operation_key
        room.state_version += 1
        await _transition(self.session, room=room, actor=principal, operation="ROOM_QUEUE", operation_key=f"transition:{operation_key}", to_state=_value(room.state), metadata={"queue_position": room.queue_position})
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_DUPLICATE_CHALLENGE") from exc
        return room

    async def claim_next(self, actor: Any, *, incarnation_id: str, operation_key: str) -> CanonicalRaidRoom | None:
        principal = ActorContext.from_value(actor, actor_type="WORKER" if actor is None else None)
        if principal.actor_type not in {"WORKER", "ADMIN"}:
            principal.require_admin()
        incarnation = await self.session.scalar(select(RaidBossIncarnation).where(RaidBossIncarnation.id == incarnation_id).with_for_update())
        if not incarnation or incarnation.state not in {RaidIncarnationState.ALIVE, RaidIncarnationState.CHALLENGED}:
            return None
        existing = await self.session.scalar(select(CanonicalRaidRoom).where(CanonicalRaidRoom.incarnation_id == incarnation_id, CanonicalRaidRoom.queue_status == RaidQueueStatus.ACTIVE_CHALLENGER.value).with_for_update())
        if existing:
            return existing
        room = await self.session.scalar(select(CanonicalRaidRoom).where(CanonicalRaidRoom.incarnation_id == incarnation_id, CanonicalRaidRoom.queue_status == RaidQueueStatus.QUEUED.value, CanonicalRaidRoom.state == RaidCanonicalRoomState.PREPARING.value).order_by(CanonicalRaidRoom.queue_position, CanonicalRaidRoom.created_at, CanonicalRaidRoom.id).with_for_update(skip_locked=False).limit(1))
        if not room:
            return None
        if principal.actor_type == "WORKER":
            # One incarnation can have multiple successive challengers.
            operation_key = f"worker-challenge:{incarnation.id}:{room.id}"
        room.queue_status = RaidQueueStatus.ACTIVE_CHALLENGER
        room.is_active_challenge = True
        room.challenge_operation_key = operation_key
        incarnation.state = RaidIncarnationState.CHALLENGED
        incarnation.state_version += 1
        await _transition(self.session, room=room, actor=principal, operation="CHALLENGE_CLAIM", operation_key=f"transition:{operation_key}", to_state=_value(room.state), metadata={"incarnation_id": incarnation_id})
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_CHALLENGE_ALREADY_CLAIMED") from exc
        return room

    async def lock(self, actor: Any, *, room_id: str, operation_key: str) -> RaidRoomLockSnapshot:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        room = await self._room(room_id, lock=True)
        if room.raid_leader_user_id != user_id and principal.role != "admin":
            raise RaidLifecycleError("RAID_LEADER_REQUIRED", "Only the raid leader may lock the roster.", 403)
        existing = await self.session.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == room.id))
        if existing:
            return existing
        if room.state != RaidCanonicalRoomState.PREPARING or not room.is_active_challenge:
            raise RaidLifecycleError("RAID_CHALLENGE_OWNERSHIP_REQUIRED", "Room must own the active challenge before lock.")
        participants = list((await self.session.scalars(select(RaidRoomParticipant).where(
            RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value
        ).with_for_update().execution_options(populate_existing=True))).all())
        self._validate_roster(room, participants)
        local = local_raid.matches_policy(room.capacity_snapshot)
        if local:
            await local_raid.require_owned(self.session)
        from app.services.hero_operational_state import validate_hero_for_raid_engagement
        for participant in sorted(participants, key=lambda row: (row.user_id, row.clan_id or 0)):
            if participant.clan_id is not None:
                await self._assert_clan_member(participant.user_id, participant.clan_id, room.id)
        for participant in sorted(participants, key=lambda row: row.hero_id):
            hero = await self.session.scalar(select(Hero).where(Hero.id == participant.hero_id, Hero.owner_id == participant.user_id).with_for_update(of=Hero).execution_options(populate_existing=True))
            if not hero or bool(getattr(hero, "is_dead", False)):
                raise RaidLifecycleError("RAID_HERO_NOT_ELIGIBLE", "Roster contains an ineligible hero.")
            if (participant.expected_hero_ownership_version != hero.owner_epoch
                    or not await self._reserved_by(room.id, participant, RaidHeroReservationState.PREPARING)):
                raise RaidLifecycleError("RAID_OWNERSHIP_CHANGED", "Cancel and rejoin with current hero authority.")
            await validate_hero_for_raid_engagement(self.session, hero, allow_raid_room_id=room.id)
        from app.services.physical_loadout import capture_sources
        from app.services.item_ownership import ItemOwnershipError
        try:
            sources = await capture_sources(self.session, [p.hero_id for p in participants])
        except ItemOwnershipError as exc:
            raise RaidLifecycleError("RAID_ITEM_SOURCE_INVALID", exc.code, 409) from exc
        await self._reserve_tickets(room, participants)
        # Retain a Combat V2-compatible immutable hero projection.  The bridge
        # never re-reads mutable Hero rows after this point.  This deliberately
        # captures only authority inputs; contribution/reward data is absent.
        combatants: list[dict[str, Any]] = []
        from app.services import hero_hp
        from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
        loaded = await CombatSnapshotBuilder(self.session)._load_roster_heroes([p.hero_id for p in participants])
        resolved_roster = []
        for slot, participant in enumerate(sorted(participants, key=lambda item: (item.user_id, item.hero_id, item.id))):
            if local:
                from app.services.mvp_raid_input import project_saved_hero
                from app.services.combat_v2.raid_profile_contract import RaidAdmissionError
                try:
                    snapshot = project_saved_hero(loaded[participant.hero_id], RaidProjectionContext(slot, participant.clan_id))
                except RaidAdmissionError as exc:
                    raise RaidLifecycleError("MVP_RAID_" + exc.code, "A required saved hero capability is unsupported: " + exc.detail, 422) from exc
            else:
                hero = loaded[participant.hero_id]
                captured = capture_hero_combat_input(hero, profile=RAID_LEGACY)
                snapshot = resolve_hero_combat(captured, RaidProjectionContext(slot, participant.clan_id)).to_snapshot()
            snapshot = hero_hp.at_battle_start(snapshot, loaded[participant.hero_id])
            combatants.append(snapshot.model_dump(mode="json"))
            resolved_roster.append(snapshot)
        lock_incarnation = await self.session.get(RaidBossIncarnation, room.incarnation_id)
        lock_identity = await self.session.get(RaidBossIdentity, lock_incarnation.boss_identity_id) if lock_incarnation is not None else None
        identity_policy = dict(lock_identity.policy_snapshot or {}) if lock_identity is not None else {}
        warden_r2_candidate = None
        if local and lock_incarnation is not None and lock_incarnation.balance_policy_version == "mvp-vault-warden-r2":
            from app.services.vault_warden_incarnation_v2 import verify_successor_candidate
            from app.services.vault_warden_content_v2 import candidate_definition
            incarnation_state = dict(lock_incarnation.boss_state_snapshot or {})
            warden_r2_candidate = incarnation_state.get("warden_r2_candidate")
            try:
                if not isinstance(warden_r2_candidate, dict):
                    raise ValueError("missing candidate")
                verify_successor_candidate(warden_r2_candidate)
                frozen = warden_r2_candidate["boss_state_snapshot"]
                material = (identity_policy.get("reward_policy") or {}).get("local_material")
                if (warden_r2_candidate["boss_identity_id"] != lock_identity.id
                        or warden_r2_candidate["incarnation_id"] != lock_incarnation.id
                        or warden_r2_candidate["incarnation_sequence"] != lock_incarnation.incarnation_sequence
                        or any(incarnation_state.get(key) != value for key, value in frozen.items())
                        or frozen["boss_definition"] != candidate_definition(material)["policy_snapshot"]):
                    raise ValueError("candidate binding mismatch")
                identity_policy = dict(frozen["boss_definition"])
            except (ValueError, KeyError, TypeError) as exc:
                raise RaidLifecycleError("MVP_RAID_R2_CANDIDATE_INVALID", "Frozen r2 candidate or runtime changed.") from exc
        elif local and lock_incarnation is not None and lock_incarnation.balance_policy_version != lock_identity.balance_policy_version:
            raise RaidLifecycleError("MVP_RAID_PROFILE_CONFLICT", "Unknown local boss revision.")
        if local and not local_raid.matches_policy(identity_policy):
            raise RaidLifecycleError("MVP_RAID_PROFILE_CONFLICT", "Boss profile changed before commitment.")
        reward_policy = identity_policy.get("reward_policy")
        if not isinstance(reward_policy, dict):
            reward_policy = {
                "schema_version": 1,
                "version": "raid-reward-v1",
                "entries": [
                    {
                        "key": "personal_currency",
                        "scope": "PERSONAL",
                        "effect_type": "CURRENCY",
                        "base_amount": 100,
                        "contribution_scaled": True,
                        "guaranteed": True,
                    }
                ],
                "contribution_probability_cap": 0.75,
            }
        contribution_policy = identity_policy.get("contribution_policy")
        if not isinstance(contribution_policy, dict):
            contribution_policy = {
                "schema_version": 1,
                "version": "raid-contribution-v1",
                "weights": {
                    "damage": 1.0, "healing": 0.6, "prevented": 0.7,
                    "control": 1.0, "buff": 0.4, "tanking": 0.25,
                    "resurrection": 1.0, "survival": 0.1,
                },
                "minimum_share": 0.01,
            }
        boss_state = dict((lock_incarnation.boss_state_snapshot if lock_incarnation is not None else {}) or {})
        lock_payload = {
            "room_id": room.id,
            "incarnation_id": room.incarnation_id,
            "snapshot_version": 1,
            "combatants": combatants,
            "participants": [{"id": p.id, "user_id": p.user_id, "hero_id": p.hero_id, "clan_id": p.clan_id,
                              "owner_epoch": p.expected_hero_ownership_version} for p in participants],
            "reward_policy": reward_policy,
            "contribution_policy": contribution_policy,
            "boss_state": {
                "identity_id": lock_incarnation.boss_identity_id if lock_incarnation is not None else None,
                # The incarnation is part of the immutable reward/contribution
                # authority input.  Keeping it in the lock snapshot prevents
                # settlement from having to infer which boss generation was
                # challenged after mutable lifecycle rows advance.
                "incarnation_id": lock_incarnation.id if lock_incarnation is not None else room.incarnation_id,
                "level": int(boss_state.get("level", 1) or 1),
                "evolution_tier": int(boss_state.get("evolution_tier", 0) or 0),
            },
        }
        if local:
            # Freeze content and all consequence policies with the roster. The
            # bridge never substitutes later catalog/configuration values.
            lock_payload["local_profile"] = local_raid.marker()
            lock_payload["boss_definition"] = json.loads(json.dumps(identity_policy))
            if warden_r2_candidate is not None:
                lock_payload["warden_r2_candidate"] = json.loads(json.dumps(warden_r2_candidate))
            lock_payload["boss_state"]["canonical_code"] = lock_identity.canonical_code
            lock_payload["boss_state"]["display_name"] = lock_identity.display_name
            lock_payload["boss_state"]["content_revision"] = identity_policy.get("content_revision")
        lock_checksum = hashlib.sha256(json.dumps(lock_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        from app.services.combat_v2.profile_binding import pin, RAID_FULL
        # Metadata is outside snapshot_json: the established checksum, UUID,
        # RNG and contact rolls must not change when a card gains fields.
        await pin(self.session, sources, loaded, resolved_roster, "raid",
                  RAID_FULL if local else RAID_LEGACY, binding=lock_checksum,
                  boss=None if local or not lock_identity else {
                      "policy":identity_policy, "name":lock_identity.display_name,
                      "code":lock_identity.canonical_code})
        # Already locked rooms/replays retain their saved arena identity. Only
        # a new local Vault Warden roster receives the dedicated lair.
        arena = load_arena_definition("vault_warden_lair_v1") if local else load_default_arena_definition()
        snapshot = RaidRoomLockSnapshot(
            id=_uuid(), room_id=room.id, snapshot_version=1, snapshot_checksum=lock_checksum,
            physical_sources=sources,
            snapshot_json=lock_payload, rng_seed=hashlib.sha256(f"rng:{room.incarnation_id}:{room.id}".encode()).hexdigest(),
            arena_id=arena.arena_id, arena_version=str(arena.arena_version), arena_checksum=str(arena.checksum),
            contribution_policy_version=str(contribution_policy.get("version", "raid-contribution-v1")), reward_policy_version=str(reward_policy.get("version", "raid-reward-v1")),
        )
        self.session.add(snapshot)
        room.lock_operation_key = operation_key
        room.locked_at = now_utc()
        room.ready_deadline = now_utc() + timedelta(minutes=5)
        await _transition(self.session, room=room, actor=principal, operation="ROOM_LOCK", operation_key=f"transition:{operation_key}", to_state=RaidCanonicalRoomState.LOCKED.value, metadata={"snapshot_id": snapshot.id})
        await self.session.execute(RaidHeroReservation.__table__.update().where(RaidHeroReservation.room_id == room.id, RaidHeroReservation.state == RaidHeroReservationState.PREPARING.value).values(state=RaidHeroReservationState.LOCKED.value))
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_LOCK_CONFLICT") from exc
        return snapshot

    def _validate_roster(self, room: CanonicalRaidRoom, participants: Sequence[RaidRoomParticipant]) -> None:
        if not participants:
            raise RaidLifecycleError("RAID_ROSTER_EMPTY", "At least one hero is required.")
        category = _value(room.room_category)
        clans = {p.clan_id for p in participants if p.clan_id is not None}
        players = {p.user_id for p in participants}
        if local_raid.matches_policy(room.capacity_snapshot):
            if category != "SOLO" or not 2 <= len(players) <= 5 or not 2 <= len(participants) <= 5 or len({p.hero_id for p in participants}) != len(participants):
                raise RaidLifecycleError("MVP_RAID_COOPERATIVE_ROSTER_INVALID", "Local Raid requires two accounts and two to five distinct heroes total.")
        elif category == "SOLO":
            if len(players) != 1 or not 1 <= len(participants) <= 5:
                raise RaidLifecycleError("RAID_SOLO_ROSTER_INVALID", "Solo roster must contain one player and one to five heroes.")
        elif category == "TWO_CLAN":
            if len(clans) != 2 or not 2 <= len(participants) <= 5 or any(sum(p.user_id == user for p in participants) > 2 for user in players):
                raise RaidLifecycleError("RAID_TWO_CLAN_ROSTER_INVALID", "Two-clan roster policy is not satisfied.")
        elif category == "THREE_CLAN":
            if len(clans) != 3 or not 3 <= len(participants) <= 5 or any(sum(p.user_id == user for p in participants) > 2 for user in players):
                raise RaidLifecycleError("RAID_THREE_CLAN_ROSTER_INVALID", "Three-clan roster policy is not satisfied.")
        elif category == "APEX":
            if len(clans) != 5 or len(players) != 5 or len(participants) != 5 or len({p.hero_id for p in participants}) != 5:
                raise RaidLifecycleError("RAID_APEX_ROSTER_INVALID", "Apex requires five distinct clans, players and heroes.")

    async def _reserve_tickets(self, room: CanonicalRaidRoom, participants: Sequence[RaidRoomParticipant]) -> None:
        if _value(room.room_category) not in {"THREE_CLAN", "APEX"}:
            return
        for participant in participants:
            existing = await self.session.scalar(select(RaidTicketReservation).where(RaidTicketReservation.room_id == room.id, RaidTicketReservation.user_id == participant.user_id))
            if existing:
                continue
            ticket = await self.session.scalar(select(RaidTicket).where(RaidTicket.owner_user_id == participant.user_id).with_for_update().limit(1))
            if not ticket:
                raise RaidLifecycleError("RAID_TICKET_REQUIRED", "A Raid Ticket is required at roster lock.")
            self.session.add(RaidTicketReservation(id=_uuid(), room_id=room.id, reservation_id=participant.reservation_id, user_id=participant.user_id, ticket_id=ticket.id, reservation_business_key=f"{room.id}:{participant.user_id}", state=RaidTicketReservationState.RESERVED))

    async def _reserved_by(self, room_id, member, state):
        # A participant row alone is neither a live reservation nor a transfer grant.
        r, c, h = RaidHeroReservation, HeroActivityClaim, Hero
        return await self.session.scalar(select(r.id).join(c, c.hero_id == r.hero_id).join(h, h.id == r.hero_id)
            .where(r.id == member.reservation_id, r.room_id == room_id, r.state == state,
                   r.user_id == member.user_id, r.hero_id == member.hero_id,
                   r.expected_hero_ownership_version == member.expected_hero_ownership_version,
                   c.kind == "raid", c.operation_id == room_id, c.owner_id == r.user_id,
                   c.owner_epoch == r.expected_hero_ownership_version, h.owner_id == r.user_id,
                   h.owner_epoch == c.owner_epoch, h.is_dead.is_(False), h.is_permadead.is_(False),
                   h.is_deleted.is_(False)).with_for_update(of=(r, c, h)))

    async def ready(self, actor: Any, *, room_id: str, hero_id: int, ready: bool, operation_key: str,
                    expected_readiness_version: int | None = None, expected_lock_id: str | None = None) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        if type(ready) is not bool:
            raise RaidLifecycleError("RAID_INVALID_PAYLOAD", "Readiness must be a boolean.", 422)
        room = await self._room(room_id, lock=True)
        key = f"transition:{operation_key}"
        previous = await self.session.scalar(select(RaidLifecycleTransition).where(
            RaidLifecycleTransition.operation_key == key))
        if previous is not None:
            evidence = previous.transition_metadata or {}
            if (previous.room_id != room.id or previous.actor_id != str(user_id)
                    or previous.actor_type != principal.actor_type
                    or previous.operation not in {"ROOM_READY_COUNTDOWN", "PARTICIPANT_READY"}
                    or evidence.get("hero_id") != hero_id or evidence.get("ready") is not ready
                    or evidence.get("expected_readiness_version") != expected_readiness_version
                    or evidence.get("expected_lock_id") != expected_lock_id):
                raise RaidLifecycleError("RAID_OPERATION_KEY_CONFLICT", "Readiness key belongs to a different intent.")
            # Report current state; never reinstate a withdrawn confirmation.
            return room
        if room.state not in {RaidCanonicalRoomState.LOCKED, RaidCanonicalRoomState.READY_COUNTDOWN}:
            raise RaidLifecycleError("RAID_READINESS_STATE_CONFLICT", "Room is not accepting readiness changes.")
        participant = await self.session.scalar(select(RaidRoomParticipant).where(
            RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.hero_id == hero_id,
            RaidRoomParticipant.user_id == user_id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value
        ).with_for_update().execution_options(populate_existing=True))
        if not participant:
            raise RaidLifecycleError("RAID_PARTICIPANT_NOT_FOUND", "Only a registered participant may change readiness.", 403)
        snapshot_id = await self.session.scalar(select(RaidRoomLockSnapshot.id).where(
            RaidRoomLockSnapshot.room_id == room.id))
        if (not snapshot_id or not room.is_active_challenge
                or not await self._reserved_by(room.id, participant, RaidHeroReservationState.LOCKED)):
            raise RaidLifecycleError("RAID_OWNERSHIP_CHANGED", "The current reservation does not match the roster.")
        if ready or expected_readiness_version is not None or expected_lock_id is not None:
            if (type(expected_readiness_version) is not int
                    or participant.readiness_state_version != expected_readiness_version
                    or expected_lock_id != snapshot_id):
                raise RaidLifecycleError("READINESS_STALE", "Refresh the room and explicitly confirm the current roster.")
        participant.is_ready = ready
        participant.readiness_at = now_utc() if ready else None
        participant.readiness_state_version += 1
        await self.session.flush()
        all_ready = ready and not await self.session.scalar(select(RaidRoomParticipant.id).where(
            RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value,
            RaidRoomParticipant.is_ready.is_(False)).limit(1))
        metadata = {"hero_id": hero_id, "ready": ready, "participant_id": participant.id,
                    "expected_readiness_version": expected_readiness_version, "expected_lock_id": expected_lock_id}
        if all_ready:
            if room.state != RaidCanonicalRoomState.READY_COUNTDOWN:
                room.countdown_deadline = now_utc() + timedelta(seconds=30)
            metadata["countdown_seconds"] = 30
        else:
            room.countdown_deadline = None
        await _transition(self.session, room=room, actor=principal,
                          operation="ROOM_READY_COUNTDOWN" if all_ready else "PARTICIPANT_READY",
                          operation_key=key, to_state="READY_COUNTDOWN" if all_ready else "LOCKED",
                          metadata=metadata)
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_OPERATION_KEY_CONFLICT") from exc
        return room

    async def start(self, actor: Any, *, room_id: str, operation_key: str, early: bool = False) -> RaidCombatLinkage:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        room = await self._room(room_id, lock=True)
        if room.raid_leader_user_id != user_id and principal.role != "admin":
            raise RaidLifecycleError("RAID_LEADER_REQUIRED", "Only the raid leader may start early.", 403)
        existing = await self.session.scalar(select(RaidCombatLinkage).where(RaidCombatLinkage.room_id == room.id))
        if existing:
            return existing
        if room.state != RaidCanonicalRoomState.READY_COUNTDOWN:
            raise RaidLifecycleError("RAID_START_NOT_READY", "Room is not ready for the atomic handoff.")
        if not early and room.countdown_deadline and room.countdown_deadline > now_utc():
            raise RaidLifecycleError("RAID_COUNTDOWN_ACTIVE", "Countdown has not elapsed.")
        # Reject old boolean-only votes and revalidate the complete locked roster
        # in this transaction, before creating any worker linkage.
        snapshot = await self.session.scalar(select(RaidRoomLockSnapshot).where(
            RaidRoomLockSnapshot.room_id == room.id).execution_options(populate_existing=True))
        members = (await self.session.scalars(select(RaidRoomParticipant).where(
            RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE
        ).order_by(RaidRoomParticipant.hero_id).with_for_update().execution_options(populate_existing=True))).all()
        locked = (snapshot.snapshot_json or {}).get("participants", []) if snapshot else []
        if not room.is_active_challenge or not locked or len(members) != len(locked):
            raise RaidLifecycleError("RAID_START_NOT_READY", "The locked roster changed.")
        if snapshot.physical_sources:
            from app.services.physical_loadout import verify_sources
            from app.services.combat_v2.profile_binding import physical_only, check_start
            from app.services.item_ownership import ItemOwnershipError
            try:
                await verify_sources(self.session, physical_only(snapshot.physical_sources))
                await check_start(self.session, snapshot.physical_sources)
            except ItemOwnershipError as exc:
                raise RaidLifecycleError(exc.code, "The committed source changed or expired.", 409) from exc
        for member in members:
            identity = {"id": member.id, "hero_id": member.hero_id, "user_id": member.user_id,
                        "clan_id": member.clan_id, "owner_epoch": member.expected_hero_ownership_version}
            receipt = await self.session.scalar(select(RaidLifecycleTransition.transition_metadata).where(
                RaidLifecycleTransition.room_id == room.id, RaidLifecycleTransition.actor_id == str(member.user_id),
                RaidLifecycleTransition.operation.in_(("ROOM_READY_COUNTDOWN", "PARTICIPANT_READY")),
                RaidLifecycleTransition.transition_metadata["hero_id"].as_integer() == member.hero_id
            ).order_by(RaidLifecycleTransition.new_state_version.desc()).limit(1))
            if (not member.is_ready or identity not in locked or not receipt or receipt.get("ready") is not True
                    or receipt.get("participant_id") != member.id or receipt.get("expected_lock_id") != snapshot.id
                    or receipt.get("expected_readiness_version") != member.readiness_state_version - 1
                    or not await self._reserved_by(room.id, member, RaidHeroReservationState.LOCKED)):
                raise RaidLifecycleError("RAID_START_NOT_READY", "Each participant must confirm the current lineup.")
        pending = RaidCombatLinkage(id=_uuid(), room_id=room.id, logical_operation_key=f"raid-start:{room.id}", status=RaidCombatLinkageStatus.PENDING, attempt_number=1, max_attempts=3)
        await _transition(self.session, room=room, actor=principal, operation="ROOM_START_HANDOFF", operation_key=operation_key, to_state=RaidCanonicalRoomState.STARTING.value, metadata={"combat_linkage_id": pending.id, "combat_execution": False})
        self.session.add(pending)
        room.start_operation_key = operation_key
        try:
            await _commit(self.session)
        except IntegrityError as exc:
            raise _error_from_integrity(exc, fallback="RAID_DUPLICATE_START") from exc
        return pending

    async def _release_room_reservations(self, room_id: str) -> None:
        await self.session.execute(RaidHeroReservation.__table__.update().where(RaidHeroReservation.room_id == room_id, RaidHeroReservation.state.in_(ACTIVE_RESERVATION_STATES)).values(state=RaidHeroReservationState.RELEASED.value, released_at=now_utc(), terminal_at=now_utc(), release_reason="lifecycle"))
        await self.session.execute(RaidTicketReservation.__table__.update().where(RaidTicketReservation.room_id == room_id, RaidTicketReservation.state == RaidTicketReservationState.RESERVED.value).values(state=RaidTicketReservationState.RELEASED.value, released_at=now_utc(), release_reason="lifecycle"))

    async def _fence_stopped_bridge(self, room: CanonicalRaidRoom) -> None:
        """Under the room lock, do not release an executing or unfinalized roster."""
        from app.database.models.combat_execution import CombatExecutionJob

        def busy():
            return RaidLifecycleError("RAID_EXECUTION_IN_FLIGHT",
                "Combat is claimed or its result is unresolved. Reconcile the bridge before cancellation.")

        # A finalizer can already own the linkage and be waiting for this room.
        # Never wait in the opposite order, or treat a skipped row as absent.
        target = RaidCombatLinkage.room_id == room.id
        linkage = await self.session.scalar(select(RaidCombatLinkage).where(target)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if linkage is None:
            if room.state == RaidCanonicalRoomState.RUNNING or await self.session.scalar(
                    select(RaidCombatLinkage.id).where(target)):
                raise busy()
            return
        if linkage.status in {RaidCombatLinkageStatus.IN_PROGRESS, RaidCombatLinkageStatus.COMPLETED}:
            raise busy()

        # Admission has a deterministic ID even when acknowledgement of the
        # battle UUID was lost. Only a terminal technical cancellation proves
        # that there is no queued work or durable result still to publish.
        job_id = str(uuid5(NAMESPACE_URL, "raid-execution:" + linkage.id))
        match = CombatExecutionJob.job_id == job_id
        if linkage.combat_battle_uuid:
            match = or_(match, CombatExecutionJob.battle_uuid == linkage.combat_battle_uuid)
        jobs = (await self.session.execute(select(CombatExecutionJob.battle_uuid,
                                                 CombatExecutionJob.state).where(match))).all()
        if (len(jobs) > 1 or any(job.state != "TECHNICAL_CANCELLED" for job in jobs)
                or linkage.combat_battle_uuid and (not jobs or jobs[0].battle_uuid != linkage.combat_battle_uuid)):
            raise busy()
        if linkage.status in {RaidCombatLinkageStatus.PENDING, RaidCombatLinkageStatus.FAILED_RETRYABLE}:
            # The worker selects these states FOR UPDATE. Fence the handoff in
            # the same transaction as the release, never by expiring its lease.
            linkage.status = RaidCombatLinkageStatus.FAILED_TERMINAL
            linkage.outcome = RaidOutcome.CANCELLED
            linkage.last_error_code = "RAID_OPERATOR_CANCELLED"
            linkage.completed_at = now_utc()

    async def cancel(self, actor: Any, *, room_id: str, operation_key: str, reason: str, operator: bool = False) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        if operator:
            principal.require_admin()
        user_id = principal.require_user() if not operator else principal.user_id
        room = await self._room(room_id, lock=True)
        if room.state in {RaidCanonicalRoomState.COMPLETED, RaidCanonicalRoomState.CANCELLED, RaidCanonicalRoomState.EXPIRED}:
            return room
        if operator:
            await self._fence_stopped_bridge(room)
        if room.state == RaidCanonicalRoomState.STARTING and not operator:
            raise RaidLifecycleError("RAID_STARTING_CANCELLATION_FORBIDDEN", "Only audited operator recovery can cancel a starting room.")
        if not operator and room.state not in {RaidCanonicalRoomState.PREPARING, RaidCanonicalRoomState.LOCKED, RaidCanonicalRoomState.READY_COUNTDOWN}:
            raise RaidLifecycleError("RAID_CANCELLATION_FORBIDDEN", "A player cannot release an in-flight or disputed raid.", 403)
        if not operator and room.state == RaidCanonicalRoomState.PREPARING and room.creator_user_id != user_id:
            raise RaidLifecycleError("RAID_ROOM_CREATOR_REQUIRED", "Only the creator may cancel before lock.", 403)
        if not operator and room.state in {RaidCanonicalRoomState.LOCKED, RaidCanonicalRoomState.READY_COUNTDOWN}:
            active_users = set((await self.session.scalars(select(RaidRoomParticipant.user_id).where(RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value))).all())
            if user_id not in active_users:
                raise RaidLifecycleError("RAID_PARTICIPANT_REQUIRED", "Only an active room participant may vote to cancel.", 403)
            prior_vote = await self.session.scalar(select(RaidRoomCancellationVote).where(RaidRoomCancellationVote.room_id == room.id, RaidRoomCancellationVote.user_id == user_id, RaidRoomCancellationVote.state_version == room.state_version))
            if prior_vote:
                return room
            vote = RaidRoomCancellationVote(id=_uuid(), room_id=room.id, user_id=user_id or 0, state_version=room.state_version, vote=True, operation_key=operation_key)
            self.session.add(vote)
            await self.session.flush()
            votes = await self.session.scalar(select(func.count()).select_from(RaidRoomCancellationVote).where(RaidRoomCancellationVote.room_id == room.id, RaidRoomCancellationVote.state_version == room.state_version, RaidRoomCancellationVote.vote.is_(True)))
            if int(votes or 0) < len(active_users):
                await _commit(self.session)
                return room
        await self._release_room_reservations(room.id)
        room.queue_status = RaidQueueStatus.CANCELLED
        room.is_active_challenge = False
        room.cancellation_reason = reason[:512]
        await _transition(self.session, room=room, actor=principal, operation="ROOM_CANCEL", operation_key=f"transition:{operation_key}", to_state=RaidCanonicalRoomState.CANCELLED.value, metadata={"reason": reason})
        await _commit(self.session)
        return room

    async def expire_due(self, actor: Any, *, at: datetime | None = None) -> int:
        principal = ActorContext.from_value(actor, actor_type="WORKER" if actor is None else None)
        if principal.actor_type not in {"WORKER", "ADMIN"}:
            principal.require_admin()
        at = at or now_utc()
        query = select(CanonicalRaidRoom).where(or_(and_(CanonicalRaidRoom.state == RaidCanonicalRoomState.PREPARING.value, CanonicalRaidRoom.preparing_last_activity_at < at - timedelta(minutes=30)), and_(CanonicalRaidRoom.state.in_((RaidCanonicalRoomState.LOCKED.value, RaidCanonicalRoomState.READY_COUNTDOWN.value)), CanonicalRaidRoom.ready_deadline < at), and_(CanonicalRaidRoom.state == RaidCanonicalRoomState.READY_COUNTDOWN.value, CanonicalRaidRoom.countdown_deadline < at)))
        if local_raid.selected():
            query = query.where(cast(CanonicalRaidRoom.capacity_snapshot, JSONB)["local_profile"] == local_raid.marker())
        rooms = list((await self.session.scalars(query.with_for_update())).all())
        for room in rooms:
            await self._release_room_reservations(room.id)
            room.queue_status = RaidQueueStatus.EXPIRED
            room.is_active_challenge = False
            await _transition(self.session, room=room, actor=principal, operation="ROOM_EXPIRE", operation_key=f"expire:{room.id}:{room.state_version}", to_state=RaidCanonicalRoomState.EXPIRED.value, metadata={"at": at.isoformat()})
        if rooms:
            await _commit(self.session)
        return len(rooms)


class RaidEligibilityService:
    """Read-only eligibility boundary used by room join/lock."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def hero(self, actor: Any, hero_id: int) -> Hero:
        principal = ActorContext.from_value(actor)
        user_id = principal.require_user()
        hero = await self.session.get(Hero, hero_id)
        if not hero or hero.owner_id != user_id:
            raise RaidLifecycleError("RAID_HERO_OWNERSHIP_FORBIDDEN", "Authenticated actor does not own this hero.", 403)
        return hero


class RaidReservationService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def release_room(self, room_id: str, *, reason: str = "lifecycle") -> None:
        await self.session.execute(RaidHeroReservation.__table__.update().where(RaidHeroReservation.room_id == room_id, RaidHeroReservation.state.in_(ACTIVE_RESERVATION_STATES)).values(state=RaidHeroReservationState.RELEASED.value, released_at=now_utc(), terminal_at=now_utc(), release_reason=reason))
        await self.session.execute(RaidTicketReservation.__table__.update().where(RaidTicketReservation.room_id == room_id, RaidTicketReservation.state == RaidTicketReservationState.RESERVED.value).values(state=RaidTicketReservationState.RELEASED.value, released_at=now_utc(), release_reason=reason))


class RaidChallengeQueueService:
    def __init__(self, session: AsyncSession):
        self.rooms = RaidRoomService(session)

    async def enqueue(self, actor: Any, **kwargs: Any) -> CanonicalRaidRoom:
        return await self.rooms.queue(actor, **kwargs)

    async def claim_next(self, actor: Any, **kwargs: Any) -> CanonicalRaidRoom | None:
        return await self.rooms.claim_next(actor, **kwargs)


class RaidLockSnapshotService:
    def __init__(self, session: AsyncSession):
        self.rooms = RaidRoomService(session)

    async def lock(self, actor: Any, **kwargs: Any) -> RaidRoomLockSnapshot:
        return await self.rooms.lock(actor, **kwargs)


class RaidReadinessService:
    def __init__(self, session: AsyncSession):
        self.rooms = RaidRoomService(session)

    async def set_ready(self, actor: Any, **kwargs: Any) -> CanonicalRaidRoom:
        return await self.rooms.ready(actor, **kwargs)


class RaidAdminService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.rooms = RaidRoomService(session)

    async def cancel_room(self, actor: Any, *, room_id: str, operation_key: str, reason: str) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        principal.require_admin()
        audit = RaidLifecycleTransition(id=_uuid(), room_id=room_id, actor_type=principal.actor_type, actor_id=str(principal.user_id), operation="OPERATOR_CANCEL", from_state=None, to_state="CANCELLED", operation_key=f"operator:{operation_key}", transition_metadata={"reason": reason})
        self.session.add(audit)
        await self.session.flush()
        return await self.rooms.cancel(principal, room_id=room_id, operation_key=operation_key, reason=reason, operator=True)

    async def transfer_leader(self, actor: Any, *, room_id: str, new_user_id: int, operation_key: str, reason: str) -> CanonicalRaidRoom:
        principal = ActorContext.from_value(actor)
        principal.require_admin()
        room = await self.rooms._room(room_id, lock=True)
        if not await self.session.scalar(select(RaidRoomParticipant.id).where(RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.user_id == new_user_id, RaidRoomParticipant.participant_state == RaidParticipantState.ACTIVE.value)):
            raise RaidLifecycleError("RAID_LEADER_TARGET_INVALID", "New leader must be an active room participant.")
        room.raid_leader_user_id = new_user_id
        await _transition(self.session, room=room, actor=principal, operation="LEADER_TRANSFER", operation_key=operation_key, to_state=_value(room.state), metadata={"new_user_id": new_user_id, "reason": reason})
        await _commit(self.session)
        return room


class RaidLifecycleWorkerService:
    def __init__(self, session: AsyncSession, *, worker_id: str | None = None):
        self.session = session
        self.worker_id = worker_id or f"raid-{settings.RAID_WORKER_ID if hasattr(settings, 'RAID_WORKER_ID') else 'lifecycle'}"

    async def claim_lease(self, *, lease_key: str, subject_type: str, subject_id: str, lease_seconds: int = 60) -> RaidLifecycleLease | None:
        now = now_utc()
        existing = await self.session.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == lease_key).with_for_update())
        if existing and existing.status == RaidLifecycleLeaseStatus.CLAIMED and existing.lease_expires_at > now and existing.owner_id != self.worker_id:
            return None
        if existing:
            existing.owner_id = self.worker_id
            existing.status = RaidLifecycleLeaseStatus.CLAIMED
            existing.lease_expires_at = now + timedelta(seconds=lease_seconds)
            existing.heartbeat_at = now
            existing.attempt_count += 1
            await _commit(self.session)
            phase2h_fault_inject("lifecycle_lease_acquired_drain")
            return existing
        lease = RaidLifecycleLease(id=_uuid(), lease_key=lease_key, subject_type=subject_type, subject_id=subject_id, owner_id=self.worker_id, lease_expires_at=now + timedelta(seconds=lease_seconds), heartbeat_at=now)
        self.session.add(lease)
        try:
            await _commit(self.session)
        except IntegrityError:
            await self.session.rollback()
            return None
        phase2h_fault_inject("lifecycle_lease_acquired_drain")
        return lease

    async def recover_expired_leases(self, *, at: datetime | None = None) -> int:
        """Release only expired claims so a later worker can recover them.

        A lease is coordination state, not an economic repair.  Releasing an
        expired claim never changes a room, Combat result, settlement or
        effect; the authoritative worker still re-evaluates the durable row
        under its own lock before doing business work.
        """
        now = at or now_utc()
        query = select(RaidLifecycleLease).where(
            RaidLifecycleLease.status == RaidLifecycleLeaseStatus.CLAIMED.value,
            RaidLifecycleLease.lease_expires_at <= now)
        if local_raid.selected():
            local_linkages = select(RaidCombatLinkage.id).join(RaidRoomLockSnapshot,
                RaidRoomLockSnapshot.room_id == RaidCombatLinkage.room_id).where(
                cast(RaidRoomLockSnapshot.snapshot_json, JSONB)["local_profile"] == local_raid.marker())
            local_incarnations = select(RaidBossIncarnation.id).join(RaidBossIdentity,
                RaidBossIdentity.id == RaidBossIncarnation.boss_identity_id).where(
                cast(RaidBossIdentity.policy_snapshot, JSONB)["local_profile"] == local_raid.marker())
            query = query.where(or_(and_(RaidLifecycleLease.subject_type.in_(("combat_bridge", "settlement")),
                RaidLifecycleLease.subject_id.in_(local_linkages)), and_(RaidLifecycleLease.subject_type == "INCARNATION",
                RaidLifecycleLease.subject_id.in_(local_incarnations))))
        rows = list((await self.session.scalars(query.with_for_update(skip_locked=True)
                                                .execution_options(populate_existing=True))).all())
        skipped = 0
        for lease in rows:
            # A bridge claim is intentionally recoverable only when no battle
            # identity was durably written.  A non-null battle UUID is an
            # acknowledgement ambiguity and must stay visible for an operator
            # rather than risking a second authoritative Combat execution.
            if lease.subject_type == "combat_bridge":
                linkage = await self.session.scalar(
                    select(RaidCombatLinkage)
                    .where(RaidCombatLinkage.id == lease.subject_id)
                    .with_for_update(skip_locked=True).execution_options(populate_existing=True)
                )
                if linkage is None and await self.session.scalar(select(RaidCombatLinkage.id).where(
                        RaidCombatLinkage.id == lease.subject_id)):
                    # The bridge takes linkage before lease. Do not deadlock
                    # recovery or free a lease for a currently locked command.
                    skipped += 1
                    continue
                if linkage is not None and _value(linkage.status) == RaidCombatLinkageStatus.IN_PROGRESS.value:
                    if linkage.combat_battle_uuid:
                        # A completed replay package is a durable recovery
                        # boundary: the bridge can finalize it without running
                        # Combat again.  That makes a worker loss immediately
                        # after commit safely retryable.  A merely prepared or
                        # incoherent package remains quarantined for an
                        # operator because it cannot prove a terminal result.
                        battle = await self.session.scalar(
                            select(CombatV2Battle)
                            .where(CombatV2Battle.battle_uuid == linkage.combat_battle_uuid)
                        )
                        manifest = (
                            await self.session.scalar(
                                select(CombatV2ReplayManifest)
                                .where(CombatV2ReplayManifest.battle_id == battle.id)
                            )
                            if battle is not None
                            else None
                        )
                        summary = getattr(manifest, "manifest_json", {}).get("summary", {}) if manifest is not None else {}
                        if getattr(battle, "status", None) == "completed" and summary.get("status") == "completed":
                            linkage.status = RaidCombatLinkageStatus.FAILED_RETRYABLE.value
                            linkage.last_error_code = "RAID_BRIDGE_LEASE_EXPIRED_AFTER_COMPLETED_PACKAGE"
                        else:
                            lease.status = RaidLifecycleLeaseStatus.QUARANTINED.value
                            lease.last_error_code = "RAID_BRIDGE_LEASE_EXPIRED_WITH_INCOMPLETE_BATTLE"
                            lease.released_at = now
                            continue
                    linkage.status = RaidCombatLinkageStatus.FAILED_RETRYABLE.value
                    if not linkage.combat_battle_uuid:
                        linkage.last_error_code = "RAID_BRIDGE_LEASE_EXPIRED_BEFORE_EXECUTION"
            lease.status = RaidLifecycleLeaseStatus.RELEASED.value
            lease.released_at = now
            lease.lease_expires_at = now
        if rows:
            await _commit(self.session)
        return len(rows) - skipped

    async def run_once(self, *, at: datetime | None = None, batch_size: int = 25) -> dict[str, int]:
        if not settings.RAID_WORKER_ENABLED:
            raise RaidLifecycleError("RAID_WORKER_DISABLED", "Lifecycle worker is disabled.", 503)
        local = local_raid.selected()
        if local:
            await local_raid.require_owned(self.session)
        recovered_leases = await self.recover_expired_leases(at=at)
        rooms = RaidRoomService(self.session)
        expired = await rooms.expire_due(ActorContext(None, "worker", "WORKER"), at=at)
        inc = RaidIncarnationService(self.session)
        if local:
            identity_ids = list((await self.session.scalars(select(RaidBossIdentity.id)
                .join(RaidCatalogVersion, RaidCatalogVersion.id == RaidBossIdentity.catalog_version_id)
                .where(RaidCatalogVersion.is_active.is_(True), RaidCatalogVersion.catalog_key == local_raid.PROFILE,
                    cast(RaidBossIdentity.policy_snapshot, JSONB)["local_profile"] == local_raid.marker())
                .order_by(RaidBossIdentity.id).limit(batch_size))).all())
            for identity_id in identity_ids:
                await inc.schedule_due_local_successor(identity_id=identity_id)
        opened = 0
        due_query = select(RaidBossIncarnation).where(RaidBossIncarnation.state.in_((RaidIncarnationState.SCHEDULED.value, RaidIncarnationState.RESPAWN_PENDING.value)))
        if local_raid.selected():
            due_query = due_query.join(RaidBossIdentity, RaidBossIdentity.id == RaidBossIncarnation.boss_identity_id).where(
                cast(RaidBossIdentity.policy_snapshot, JSONB)["local_profile"] == local_raid.marker())
        due = list((await self.session.scalars(due_query.limit(batch_size).with_for_update(of=RaidBossIncarnation, skip_locked=True))).all())
        for row in due:
            if await self.claim_lease(lease_key=f"incarnation:{row.id}", subject_type="INCARNATION", subject_id=row.id):
                await inc.open_due(ActorContext(None, "worker", "WORKER"), incarnation_id=row.id, operation_key=f"worker-open:{row.id}")
                opened += 1
        claimed = 0
        if local_raid.selected():
            await local_raid.require_owned(self.session)
            candidates = list((await self.session.execute(select(RaidBossIncarnation.id, RaidBossIdentity.policy_snapshot)
                .join(RaidBossIdentity, RaidBossIdentity.id == RaidBossIncarnation.boss_identity_id)
                .where(RaidBossIncarnation.state == RaidIncarnationState.ALIVE.value)
                .order_by(RaidBossIncarnation.id).limit(batch_size))).all())
            for incarnation_id, policy in candidates:
                if local_raid.matches_policy(policy):
                    active = await rooms.claim_next(ActorContext(None, "worker", "WORKER"), incarnation_id=incarnation_id,
                        operation_key=f"worker-challenge:{incarnation_id}")
                    claimed += int(active is not None)
        result = {"opened": opened, "expired": expired, "recovered_leases": recovered_leases}
        if local_raid.selected():
            result["claimed"] = claimed
        return result


class RaidReconciliationService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def collect(self) -> dict[str, int]:
        checks = {
            "duplicate_active_incarnations": select(func.count()).select_from(select(RaidBossIncarnation.boss_identity_id).where(RaidBossIncarnation.state.in_(ACTIVE_INCARNATION_STATES)).group_by(RaidBossIncarnation.boss_identity_id).having(func.count() > 1).subquery()),
            "duplicate_active_challenge_owners": select(func.count()).select_from(select(CanonicalRaidRoom.incarnation_id).where(CanonicalRaidRoom.is_active_challenge.is_(True), CanonicalRaidRoom.state.in_(("LOCKED", "READY_COUNTDOWN", "STARTING", "RUNNING"))).group_by(CanonicalRaidRoom.incarnation_id).having(func.count() > 1).subquery()),
            "duplicate_active_hero_registrations": select(func.count()).select_from(select(RaidHeroReservation.hero_id).where(RaidHeroReservation.state.in_(ACTIVE_RESERVATION_STATES)).group_by(RaidHeroReservation.hero_id).having(func.count() > 1).subquery()),
            "rooms_without_lock_snapshot": select(func.count()).select_from(CanonicalRaidRoom).outerjoin(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == CanonicalRaidRoom.id).where(CanonicalRaidRoom.state.in_(("LOCKED", "READY_COUNTDOWN", "STARTING", "RUNNING", "COMPLETED")), RaidRoomLockSnapshot.id.is_(None)),
            "starting_without_pending_linkage": select(func.count()).select_from(CanonicalRaidRoom).outerjoin(RaidCombatLinkage, RaidCombatLinkage.room_id == CanonicalRaidRoom.id).where(CanonicalRaidRoom.state == "STARTING", RaidCombatLinkage.id.is_(None)),
            "cancelled_with_active_reservations": select(func.count()).select_from(RaidHeroReservation).join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidHeroReservation.room_id).where(CanonicalRaidRoom.state.in_(("CANCELLED", "EXPIRED")), RaidHeroReservation.state.in_(ACTIVE_RESERVATION_STATES)),
            "quarantined_lifecycle_leases": select(func.count()).select_from(RaidLifecycleLease).where(RaidLifecycleLease.status == RaidLifecycleLeaseStatus.QUARANTINED.value),
            "pending_linkages_without_snapshot": select(func.count()).select_from(RaidCombatLinkage).join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidCombatLinkage.room_id).outerjoin(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == CanonicalRaidRoom.id).where(RaidCombatLinkage.status.in_((RaidCombatLinkageStatus.PENDING.value, RaidCombatLinkageStatus.FAILED_RETRYABLE.value)), RaidRoomLockSnapshot.id.is_(None)),
            "completed_linkages_without_battle": select(func.count()).select_from(RaidCombatLinkage).outerjoin(CombatV2Battle, CombatV2Battle.battle_uuid == RaidCombatLinkage.combat_battle_uuid).where(RaidCombatLinkage.status == RaidCombatLinkageStatus.COMPLETED.value, CombatV2Battle.id.is_(None)),
            "completed_battles_without_manifest": select(func.count()).select_from(CombatV2Battle).outerjoin(CombatV2ReplayManifest, CombatV2ReplayManifest.battle_id == CombatV2Battle.id).where(CombatV2Battle.status == "completed", CombatV2ReplayManifest.id.is_(None)),
            "consumed_tickets_without_battle": select(func.count()).select_from(RaidTicketReservation).join(RaidCombatLinkage, RaidCombatLinkage.room_id == RaidTicketReservation.room_id, isouter=True).where(RaidTicketReservation.state == RaidTicketReservationState.CONSUMED.value, RaidCombatLinkage.combat_battle_uuid.is_(None)),
            "stale_bridge_leases": select(func.count()).select_from(RaidLifecycleLease).where(RaidLifecycleLease.subject_type == "combat_bridge", RaidLifecycleLease.status == RaidLifecycleLeaseStatus.CLAIMED.value, RaidLifecycleLease.lease_expires_at < now_utc()),
            "phase2d_contribution_rows": select(func.count()).select_from(RaidContributionSnapshot),
            "phase2d_reward_rows": select(func.count()).select_from(RaidRewardSettlement),
            "phase2d_effect_rows": select(func.count()).select_from(RaidSettlementEffect),
        }
        result: dict[str, int] = {}
        for name, query in checks.items():
            result[name] = int(await self.session.scalar(query) or 0)
        # Phase 2E adds a read-only projection without moving mutation
        # authority into this lifecycle service.  Import lazily to avoid a
        # module cycle during application startup.
        from app.services.raid_reward_reconciliation import RaidRewardReconciliationService
        result.update(await RaidRewardReconciliationService(self.session).collect())
        return result


# Names used by the architecture matrix remain importable as independent
# service boundaries while sharing the transaction-safe implementation above.
RaidLifecycleWorker = RaidLifecycleWorkerService
