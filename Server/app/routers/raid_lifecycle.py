"""Guarded HTTP boundary for the canonical Raid lifecycle control plane.

This router intentionally exposes only lifecycle state.  Combat execution,
contribution, rewards, item effects and ticket consumption are not present in
this module.  Mutation endpoints remain fail-closed behind the raid gates.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_info
from app.database.models.raid_canonical import (
    RaidBossIdentity, RaidBossIncarnation, RaidCanonicalRoom,
    RaidCatalogVersion, RaidRoomParticipant, RaidCombatLinkage,
    RaidContributionSnapshot, RaidRewardSettlement, RaidSettlementEffect,
    RaidHeroReservation, RaidRoomLockSnapshot,
)
from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent, CombatV2BattleCheckpoint, CombatV2ReplayManifest
from app.database.session import get_session
from app.services.raid_gate import (
    require_admin_operation_enabled, require_v2_write_enabled,
)
from app.services.raid_lifecycle import (
    ACTIVE_RESERVATION_STATES, ActorContext, RaidAdminService, RaidCatalogService, RaidEligibilityService,
    RaidIncarnationService, RaidLifecycleError, RaidReconciliationService,
    RaidRoomService,
)
from app.services.raid_room_access import canonical_room_principal
from app.services.raid_lifecycle_metrics import raid_lifecycle_metrics
from app.services.raid_combat_bridge_metrics import raid_combat_bridge_metrics
from app.services.raid_reward_policy import RaidRewardPolicyResolver, RaidRewardPolicyError
from app.core.config import settings
from app.core.mvp_raid_profile import PROFILE, selected, matches_policy, require_owned


router = APIRouter(prefix="/raid-v2", tags=["Raid V2 Lifecycle"])
_optional_bearer = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)


def _operation_key(header: str | None, body: dict[str, Any] | None = None) -> str:
    key = (header or (body or {}).get("operation_key") or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail={"code": "RAID_OPERATION_KEY_REQUIRED", "message": "Idempotency-Key header or operation_key is required."})
    return key


def _handle(exc: RaidLifecycleError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _value(value: Any) -> Any:
    return getattr(value, "value", value)


def _serialize(obj: Any, *, viewer_id: int | None = None) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    fields = None
    if isinstance(obj, RaidRoomParticipant):
        fields = {"id", "room_id", "user_id", "hero_id", "clan_id", "role",
                  "participant_state", "is_ready", "readiness_state_version", "joined_at"}
    elif isinstance(obj, RaidRoomLockSnapshot):
        # A lock receipt is not a copy of every participant's custody evidence.
        fields = {"id", "room_id", "snapshot_version", "snapshot_checksum", "created_at"}
    data: dict[str, Any] = {}
    for column in getattr(obj, "__table__", ()).columns if getattr(obj, "__table__", None) is not None else ():
        if fields is not None and column.name not in fields:
            continue
        if isinstance(obj, RaidCanonicalRoom):
            if column.name.endswith("_operation_key"):
                continue
            if column.name == "room_idempotency_key" and viewer_id != obj.creator_user_id:
                continue
        value = getattr(obj, column.name, None)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        value = _value(value)
        data[column.name] = value
    return data


async def _local_context(db: AsyncSession) -> bool:
    if not selected():
        return False
    await require_owned(db)
    return True


async def _boss_with_current(db: AsyncSession, identity: RaidBossIdentity) -> dict[str, Any]:
    current = await RaidIncarnationService(db).current(identity.id)
    data = _serialize(identity)
    data.update(current_incarnation_id=current.id if current else None,
        current_incarnation_state=_value(current.state) if current else None,
        current_respawn_at=current.respawn_at.isoformat() if current and current.respawn_at else None)
    return data


async def _zero_reward_reason(db: AsyncSession, room_id: str) -> str | None:
    linkage = await db.scalar(select(RaidCombatLinkage).where(RaidCombatLinkage.room_id == room_id))
    if linkage is not None:
        if _value(linkage.outcome) == "BOSS_VICTORY":
            return "DEFEAT"
        if _value(linkage.outcome) == "TECHNICAL_FAILURE" or _value(linkage.status) == "FAILED_TERMINAL":
            return "TECHNICAL_FAILURE"
    room = await db.get(RaidCanonicalRoom, room_id)
    return {"CANCELLED": "CANCELLED", "EXPIRED": "EXPIRED"}.get(_value(room.state)) if room else None


@router.get("/metrics", include_in_schema=False)
async def lifecycle_metrics() -> Response:
    """Read-only low-cardinality metrics; never advances lifecycle state."""
    return Response(raid_lifecycle_metrics.prometheus_text(), media_type="text/plain; version=0.0.4")


@router.get("/bridge-metrics", include_in_schema=False)
async def bridge_metrics() -> Response:
    return Response(raid_combat_bridge_metrics.prometheus_text(), media_type="text/plain; version=0.0.4")


@router.get("/catalog")
async def active_catalog(db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    local = await _local_context(db)
    catalog = await RaidCatalogService(db).active()
    metadata = {"feature_enabled": bool(settings.RAID_V2_ENABLED), "local_profile": PROFILE if local else None}
    if catalog is None:
        return {"catalog": None, "bosses": [], **metadata}
    bosses = list((await db.scalars(select(RaidBossIdentity).where(RaidBossIdentity.catalog_version_id == catalog.id).order_by(RaidBossIdentity.canonical_code))).all())
    if local:
        bosses = [boss for boss in bosses if matches_policy(boss.policy_snapshot)]
    return {"catalog": _serialize(catalog), "bosses": [await _boss_with_current(db, boss) for boss in bosses], **metadata}


@router.get("/calendar")
async def canonical_calendar(db: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    """Persisted canonical availability; never derives availability locally."""
    rows = list((await db.execute(
        select(RaidBossIncarnation, RaidBossIdentity)
        .join(RaidBossIdentity, RaidBossIdentity.id == RaidBossIncarnation.boss_identity_id)
        .join(RaidCatalogVersion, RaidCatalogVersion.id == RaidBossIdentity.catalog_version_id)
        .where(RaidCatalogVersion.is_active.is_(True))
        .order_by(RaidBossIncarnation.created_at.desc(), RaidBossIdentity.canonical_code)
    )).all())
    local = await _local_context(db)
    result: list[dict[str, Any]] = []
    current_ids: dict[str, str | None] = {}
    for incarnation, identity in rows:
        if local and not matches_policy(identity.policy_snapshot):
            continue
        if identity.id not in current_ids:
            current = await RaidIncarnationService(db).current(identity.id)
            current_ids[identity.id] = current.id if current else None
        is_current = current_ids[identity.id] == incarnation.id
        item = _serialize(incarnation)
        item.update({
            "boss_identity_id": identity.id,
            "canonical_code": identity.canonical_code,
            "display_name": identity.display_name,
            "category": _value(identity.category),
            "max_clans": identity.max_clans,
            "max_heroes": identity.max_heroes,
            "current_level": identity.current_level,
            "is_current": is_current,
            "current_incarnation_id": current_ids[identity.id],
            "availability": "OPEN" if is_current and _value(incarnation.state) == "ALIVE" else "CLOSED",
        })
        result.append(item)
    return result


@router.get("/bosses/{identity_id}")
async def canonical_boss_details(identity_id: str, db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    identity = await db.get(RaidBossIdentity, identity_id)
    local = await _local_context(db)
    if identity is None or (local and not matches_policy(identity.policy_snapshot)):
        raise HTTPException(404, detail={"code": "RAID_BOSS_NOT_FOUND", "message": "Canonical boss identity not found."})
    incarnations = list((await db.scalars(
        select(RaidBossIncarnation).where(RaidBossIncarnation.boss_identity_id == identity.id).order_by(RaidBossIncarnation.incarnation_sequence.desc())
    )).all())
    return {
        "boss": await _boss_with_current(db, identity),
        "current_incarnation": _serialize(incarnations[0]) if incarnations else None,
        "incarnations": [_serialize(row) for row in incarnations],
        "loot_preview": (dict((identity.policy_snapshot or {}).get("reward_policy") or {}).get("entries") or []),
        "reward_authority": "server_settlement_only",
        **({"local_profile": PROFILE, "loot_eligibility": {
            "minimum_share": str(dict((identity.policy_snapshot or {}).get("contribution_policy") or {}).get("minimum_share", "0.01")),
            "meaningful_action_required": True, "allocation": "one_per_distinct_eligible_committed_account",
            "victory_only": True, "currency": 0, "xp": 0}} if local else {}),
    }


@router.get("/incarnations")
async def list_incarnations(
    state: str | None = Query(default=None),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    stmt = select(RaidBossIncarnation).order_by(RaidBossIncarnation.created_at.desc())
    if state:
        stmt = stmt.where(RaidBossIncarnation.state == state)
    return [_serialize(row) for row in (await db.scalars(stmt)).all()]


@router.get("/incarnations/{incarnation_id}")
async def get_incarnation(incarnation_id: str, db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    row = await db.get(RaidBossIncarnation, incarnation_id)
    if row is None:
        raise HTTPException(404, detail={"code": "RAID_INCARNATION_NOT_FOUND", "message": "Canonical incarnation not found."})
    return _serialize(row)


@router.get("/rooms")
async def list_rooms(
    state: str | None = Query(default=None),
    incarnation_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_session),
    token: str | None = Depends(_optional_bearer),
) -> list[dict[str, Any]]:
    # The creating client reconciles a lost POST using its own durable key.
    viewer_id = (await get_current_user_info(token, db))["user_id"] if token else None
    stmt = select(RaidCanonicalRoom).order_by(RaidCanonicalRoom.created_at.desc())
    if state:
        stmt = stmt.where(RaidCanonicalRoom.state == state)
    if incarnation_id:
        stmt = stmt.where(RaidCanonicalRoom.incarnation_id == incarnation_id)
    return [_serialize(row, viewer_id=viewer_id) for row in (await db.scalars(stmt)).all()]


@router.get("/rooms/{room_id}")
async def get_room(room_id: str, db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    row = await db.get(RaidCanonicalRoom, room_id)
    if row is None:
        raise HTTPException(404, detail={"code": "RAID_ROOM_NOT_FOUND", "message": "Canonical raid room not found."})
    participants = list((await db.scalars(select(RaidRoomParticipant).where(RaidRoomParticipant.room_id == room_id))).all())
    result = _serialize(row)
    result["participants"] = [_serialize(participant) for participant in participants]
    from app.database.models.hero import Hero
    from app.routers.battle_room import _hero_preview_for_planning
    # A historical membership grants no access to the hero's current owner,
    # HP or gear. Pin only the matching active reservations through preview.
    if _value(row.state) in ACTIVE_RESERVATION_STATES:
        active = (await db.execute(
            select(RaidRoomParticipant.id, Hero)
            .select_from(RaidRoomParticipant)
            .join(RaidHeroReservation, RaidHeroReservation.id == RaidRoomParticipant.reservation_id)
            .join(Hero, Hero.id == RaidRoomParticipant.hero_id)
            .where(RaidRoomParticipant.room_id == room_id,
                   RaidRoomParticipant.participant_state.in_(("ACTIVE", "DISCONNECTED")),
                   RaidHeroReservation.room_id == room_id, RaidHeroReservation.state.in_(ACTIVE_RESERVATION_STATES),
                   RaidHeroReservation.hero_id == Hero.id, RaidHeroReservation.user_id == Hero.owner_id,
                   RaidRoomParticipant.user_id == Hero.owner_id,
                   RaidRoomParticipant.expected_hero_ownership_version == Hero.owner_epoch,
                   RaidHeroReservation.expected_hero_ownership_version == Hero.owner_epoch)
            .order_by(Hero.id).with_for_update(read=True, of=Hero)
        )).unique().all()
        by_member = dict(active)
        for entry in result["participants"]:
            hero = by_member.get(entry["id"])
            if hero is not None:
                entry["hero"] = await _hero_preview_for_planning(db, hero)
                entry["hero_name"] = hero.name
    incarnation=await db.get(RaidBossIncarnation,row.incarnation_id)
    identity=await db.get(RaidBossIdentity,incarnation.boss_identity_id) if incarnation else None
    lock=await db.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id==room_id))
    if lock is not None and _value(row.state) in ("LOCKED", "READY_COUNTDOWN"):
        result["lock_id"] = lock.id
        from app.services import hero_hp
        if hero_hp.enabled():
            # The locked roster fights with the HP it had at that moment.
            frozen = {int(c["hero_id"]): c for c in (lock.snapshot_json or {}).get("combatants", [])}
            for entry in result["participants"]:
                if "hero" in entry and entry["hero_id"] in frozen:
                    recovery = hero_hp.frozen_view(frozen[entry["hero_id"]])
                    entry["hero"].update(current_hp=recovery["current_hp"], hp_recovery=recovery)
    definition=dict((lock.snapshot_json or {}).get("boss_definition") or {}) if lock else {}
    policy=dict(definition.get("policy_snapshot") or (identity.policy_snapshot if identity else {}) or {})
    result["boss"]={"name":definition.get("display_name") or (identity.display_name if identity else "Raid boss"),
        "stats":dict((policy.get("boss_combatant") or {}).get("stats") or {})}
    from app.database.models.combat_execution import CombatExecutionJob
    from app.services.battle_execution.store import ExecutionStore
    from app.services.battle_execution.contract import ExecutionPolicy
    linkage = await db.scalar(select(RaidCombatLinkage).where(RaidCombatLinkage.room_id == room_id))
    if linkage is not None and linkage.last_error_code=="EXECUTION_QUEUE_FULL":
        result["execution_admission_error"]="EXECUTION_QUEUE_FULL"
    if linkage is not None and linkage.combat_battle_uuid:
        job = await db.scalar(select(CombatExecutionJob).where(CombatExecutionJob.battle_uuid == linkage.combat_battle_uuid))
        if job is not None:
            result["execution"] = await ExecutionStore(db, ExecutionPolicy())._status(job)
    return result


async def _replay_context(room_id: str, db: AsyncSession):
    row = (await db.execute(
        select(RaidCanonicalRoom, RaidCombatLinkage, CombatV2Battle, CombatV2ReplayManifest)
        .outerjoin(RaidCombatLinkage, RaidCombatLinkage.room_id == RaidCanonicalRoom.id)
        .outerjoin(CombatV2Battle, CombatV2Battle.battle_uuid == RaidCombatLinkage.combat_battle_uuid)
        .outerjoin(CombatV2ReplayManifest, CombatV2ReplayManifest.battle_id == CombatV2Battle.id)
        .where(RaidCanonicalRoom.id == room_id)
    )).first()
    if row is None:
        raise HTTPException(404, detail={"code": "RAID_ROOM_NOT_FOUND", "message": "Canonical raid room not found."})
    return row


async def _require_replay_access(room: Any, linkage: Any, user: dict[str, Any] | None, *, participant: bool = False, clan_member: bool = False) -> None:
    if linkage is None or linkage.combat_battle_uuid is None:
        raise HTTPException(404, detail={"code": "RAID_RESULT_NOT_FOUND", "message": "No authoritative raid result exists."})
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    role = str((user or {}).get("role", "user"))
    if role in {"admin", "moderator", "read_only_moderator"}:
        return
    uid = (user or {}).get("user_id", (user or {}).get("id"))
    if participant:
        return
    if clan_member and linkage.replay_visible_to_clans_at and now >= linkage.replay_visible_to_clans_at:
        return
    if linkage.replay_public_at and now >= linkage.replay_public_at:
        return
    raise HTTPException(403, detail={"code": "RAID_REPLAY_NOT_VISIBLE", "message": "Replay is not visible to this principal yet."})


@router.get("/rooms/{room_id}/combat-status")
async def combat_status(room_id: str, db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Read-only bridge status; never starts or retries a battle."""
    room, linkage, battle, manifest = await _replay_context(room_id, db)
    return {"room_id": room_id, "room_state": _value(room.state), "linkage": _serialize(linkage) if linkage else None, "battle": _serialize(battle) if battle else None, "replay_ready": bool(manifest and battle and battle.status == "completed")}


@router.get("/rooms/{room_id}/result")
async def combat_result(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    room, linkage, battle, manifest = await _replay_context(room_id, db)
    uid = (user or {}).get("user_id", (user or {}).get("id"))
    principal = await canonical_room_principal(db, room, user)
    await _require_replay_access(room, linkage, dict(user, role=principal["role"]), participant=principal["participant"])
    if not battle or battle.status != "completed" or not manifest:
        raise HTTPException(404, detail={"code": "RAID_RESULT_NOT_FOUND", "message": "Authoritative result is not complete."})
    return {"room_id": room_id, "battle_uuid": battle.battle_uuid, "outcome": _value(linkage.outcome) if linkage else None, "summary": battle.summary_json, "manifest_id": manifest.id}


@router.get("/rooms/{room_id}/replay")
async def combat_replay(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    room, linkage, battle, manifest = await _replay_context(room_id, db)
    uid = (user or {}).get("user_id", (user or {}).get("id"))
    principal = await canonical_room_principal(db, room, user)
    participant = principal["participant"]
    clan_member = False
    if uid is not None and not participant:
        from app.database.models.raid_canonical import RaidRoomClan
        clan_member = await db.scalar(select(RaidRoomClan.id).where(RaidRoomClan.room_id == room_id, RaidRoomClan.clan_id.in_(select(RaidRoomParticipant.clan_id).where(RaidRoomParticipant.room_id == room_id, RaidRoomParticipant.user_id == int(uid))))) is not None
    await _require_replay_access(room, linkage, dict(user, role=principal["role"]), participant=participant, clan_member=clan_member)
    if not battle or battle.status != "completed" or not manifest:
        raise HTTPException(404, detail={"code": "RAID_REPLAY_NOT_FOUND", "message": "Authoritative replay is not complete."})
    events = list((await db.scalars(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id).order_by(CombatV2BattleEvent.seq))).all())
    checkpoints = list((await db.scalars(select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id).order_by(CombatV2BattleCheckpoint.tick))).all())
    return {"room_id": room_id, "battle_uuid": battle.battle_uuid, "manifest": manifest.manifest_json, "events": [_serialize(item) for item in events], "checkpoints": [_serialize(item) for item in checkpoints]}


async def _require_reward_reader(room_id: str, user: dict[str, Any], db: AsyncSession) -> int:
    uid = int((user or {}).get("user_id", (user or {}).get("id")))
    role = str((user or {}).get("role", "user"))
    if role in {"admin", "moderator", "read_only_moderator"}:
        return uid
    participant = await db.scalar(select(RaidRoomParticipant.id).where(RaidRoomParticipant.room_id == room_id, RaidRoomParticipant.user_id == uid))
    if participant is None:
        raise HTTPException(403, detail={"code": "RAID_REWARD_PRIVATE", "message": "Reward details are private to room participants."})
    return uid


@router.get("/rooms/{room_id}/contribution")
async def raid_contribution_read(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    uid = await _require_reward_reader(room_id, user, db)
    rows = list((await db.scalars(select(RaidContributionSnapshot).where(RaidContributionSnapshot.room_id == room_id).order_by(RaidContributionSnapshot.scope_type, RaidContributionSnapshot.contribution_key))).all())
    role = str((user or {}).get("role", "user"))
    visible = rows if role in {"admin", "moderator", "read_only_moderator"} else [row for row in rows if row.user_id in {None, uid}]
    return {"room_id": room_id, "rows": [_serialize(row) for row in visible], "status": "FINALIZED" if rows else "PENDING"}


@router.get("/rooms/{room_id}/settlement-status")
async def raid_settlement_status_read(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _require_reward_reader(room_id, user, db)
    settlement = await db.scalar(select(RaidRewardSettlement).where(RaidRewardSettlement.room_id == room_id))
    return {"room_id": room_id, "settlement": _serialize(settlement) if settlement else None, "effects_applied": int(await db.scalar(select(func.count()).select_from(RaidSettlementEffect).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidSettlementEffect.settlement_id).where(RaidRewardSettlement.room_id == room_id, RaidSettlementEffect.state == "APPLIED")) or 0)}


@router.get("/rooms/{room_id}/rewards")
async def raid_rewards_read(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    uid = await _require_reward_reader(room_id, user, db)
    settlement = await db.scalar(select(RaidRewardSettlement).where(RaidRewardSettlement.room_id == room_id))
    if settlement is None:
        reason = await _zero_reward_reason(db, room_id)
        return {"room_id": room_id, "settlement": None, "effects": [],
                "status": "ZERO" if reason else "PENDING", "zero_reason": reason}
    role = str((user or {}).get("role", "user"))
    query = select(RaidSettlementEffect).where(RaidSettlementEffect.settlement_id == settlement.id).order_by(RaidSettlementEffect.effect_key)
    rows = list((await db.scalars(query)).all())
    if role not in {"admin", "moderator", "read_only_moderator"}:
        rows = [row for row in rows if row.user_id in {None, uid}]
    saved = {str(item.get("effect_key")): item for item in dict(settlement.result_snapshot or {}).get("effects", []) if isinstance(item, dict)}
    effects = [dict(_serialize(row), result=saved.get(str(row.effect_key))) for row in rows]
    complete = _value(settlement.state) == "COMPLETED"
    return {"room_id": room_id, "settlement": _serialize(settlement), "effects": effects,
            "status": ("SETTLED" if effects else "ZERO") if complete else "PENDING",
            "zero_reason": "INELIGIBLE_PARTICIPATION" if complete and not effects else None}


@router.get("/rooms/{room_id}/loot-preview")
async def raid_loot_preview(room_id: str, user: dict[str, Any] = Depends(get_current_user_info), db: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _require_reward_reader(room_id, user, db)
    lock = await db.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == room_id))
    if lock is None:
        raise HTTPException(404, detail={"code": "RAID_LOCK_NOT_FOUND", "message": "Immutable raid lock snapshot was not found."})
    try:
        preview = RaidRewardPolicyResolver().resolve(lock).preview()
    except RaidRewardPolicyError as exc:
        raise HTTPException(exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    return {"room_id": room_id, "policy_version": lock.reward_policy_version, "entries": preview}


@router.post("/catalog/publish")
async def publish_catalog(
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    try:
        row = await RaidCatalogService(db).publish(ActorContext.from_value(user), operation_key=_operation_key(idempotency_key, payload), catalog_key=str(payload.get("catalog_key", "raid")), bosses=payload.get("bosses") or [], policy_snapshot=payload.get("policy_snapshot"))
        return _serialize(row)
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/incarnations/{identity_id}/schedule")
async def schedule_incarnation(
    identity_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    try:
        row = await RaidIncarnationService(db).schedule(user, identity_id=identity_id, operation_key=_operation_key(idempotency_key, payload))
        return _serialize(row)
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/incarnations/{incarnation_id}/open")
async def open_incarnation(
    incarnation_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    try:
        row = await RaidIncarnationService(db).open_due(user, incarnation_id=incarnation_id, operation_key=_operation_key(idempotency_key, payload))
        return _serialize(row)
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/rooms")
async def create_room(
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        row = await RaidRoomService(db).create(user, incarnation_id=str(payload.get("incarnation_id")), category=str(payload.get("category")), idempotency_key=_operation_key(idempotency_key, payload), clan_id=payload.get("clan_id"))
        return _serialize(row)
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/rooms/{room_id}/join")
async def join_room(
    room_id: str,
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        row = await RaidRoomService(db).join(user, room_id=room_id, hero_id=int(payload["hero_id"]),
            operation_key=_operation_key(idempotency_key, payload), clan_id=payload.get("clan_id"),
            expected_owner_epoch=payload.get("expected_owner_epoch"))
        return _serialize(row)
    except (RaidLifecycleError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RaidLifecycleError):
            _handle(exc)
        raise HTTPException(422, detail={"code": "RAID_INVALID_PAYLOAD", "message": "hero_id is required."}) from exc


@router.post("/rooms/{room_id}/leave")
async def leave_room(
    room_id: str,
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        await RaidRoomService(db).leave(user, room_id=room_id, hero_id=int(payload["hero_id"]), operation_key=_operation_key(idempotency_key, payload))
        return {"ok": True}
    except (RaidLifecycleError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RaidLifecycleError):
            _handle(exc)
        raise HTTPException(422, detail={"code": "RAID_INVALID_PAYLOAD", "message": "hero_id is required."}) from exc


@router.post("/rooms/{room_id}/queue")
async def queue_room(
    room_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        return _serialize(await RaidRoomService(db).queue(user, room_id=room_id, operation_key=_operation_key(idempotency_key, payload)))
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/rooms/{room_id}/lock")
async def lock_room(
    room_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        return _serialize(await RaidRoomService(db).lock(user, room_id=room_id, operation_key=_operation_key(idempotency_key, payload)))
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/rooms/{room_id}/ready")
async def set_ready(
    room_id: str,
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        return _serialize(await RaidRoomService(db).ready(user, room_id=room_id, hero_id=int(payload["hero_id"]),
            ready=payload.get("ready", True), operation_key=_operation_key(idempotency_key, payload),
            expected_readiness_version=payload.get("expected_readiness_version"),
            expected_lock_id=payload.get("expected_lock_id")))
    except (RaidLifecycleError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RaidLifecycleError) and exc.code == "READINESS_STALE":
            raise HTTPException(409, detail={"code": exc.code, "message": exc.message,
                                            "room": await get_room(room_id, db)}) from exc
        if isinstance(exc, RaidLifecycleError):
            _handle(exc)
        raise HTTPException(422, detail={"code": "RAID_INVALID_PAYLOAD", "message": "hero_id is required."}) from exc


@router.post("/rooms/{room_id}/start")
async def start_room(
    room_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        return _serialize(await RaidRoomService(db).start(user, room_id=room_id, operation_key=_operation_key(idempotency_key, payload), early=bool(payload.get("early", False))))
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/rooms/{room_id}/cancel")
async def cancel_room(
    room_id: str,
    payload: dict[str, Any] = Body(default={}),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_v2_write_enabled()
    await _local_context(db)
    try:
        return _serialize(await RaidRoomService(db).cancel(user, room_id=room_id, operation_key=_operation_key(idempotency_key, payload), reason=str(payload.get("reason", "player_cancel"))))
    except RaidLifecycleError as exc:
        _handle(exc)


@router.post("/operator/cancel")
async def operator_cancel(
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    try:
        return _serialize(await RaidAdminService(db).cancel_room(ActorContext.from_value(user), room_id=str(payload["room_id"]), operation_key=_operation_key(idempotency_key, payload), reason=str(payload.get("reason", "operator_recovery"))))
    except (RaidLifecycleError, KeyError) as exc:
        if isinstance(exc, RaidLifecycleError):
            _handle(exc)
        raise HTTPException(422, detail={"code": "RAID_INVALID_PAYLOAD", "message": "room_id is required."}) from exc


@router.post("/operator/leader-transfer")
async def operator_leader_transfer(
    payload: dict[str, Any] = Body(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    try:
        return _serialize(await RaidAdminService(db).transfer_leader(ActorContext.from_value(user), room_id=str(payload["room_id"]), new_user_id=int(payload["new_user_id"]), operation_key=_operation_key(idempotency_key, payload), reason=str(payload.get("reason", "operator_recovery"))))
    except (RaidLifecycleError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RaidLifecycleError):
            _handle(exc)
        raise HTTPException(422, detail={"code": "RAID_INVALID_PAYLOAD", "message": "room_id and new_user_id are required."}) from exc


@router.post("/operator/reconcile")
async def reconcile(
    user: dict[str, Any] = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    require_admin_operation_enabled(user)
    return await RaidReconciliationService(db).collect()
