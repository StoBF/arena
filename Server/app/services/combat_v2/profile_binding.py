"""Bind private content independently of Combat V2 public replay/seed identity."""
from datetime import datetime, timezone

from sqlalchemy import select, func
from sqlalchemy.orm import noload

from app.database.models.hero import Hero
from app.database.models.models import ItemOwnership
from app.services.combat_v2.hero_profile import (
    SCHEMA, OBSERVATION, RULES, PVP_LEGACY, RAID_LEGACY, RAID_FULL,
    _identity_fields, make_profile, preview_snapshot,
)
from app.services.combat_v2.profile_catalog import digest
from app.services.item_eligibility import item_error


def invalid(reason="PROFILE_BINDING_INVALID"):
    raise item_error(reason, "Refresh the hero profile and confirm the current roster.", 409)


def _instant(value):
    if not isinstance(value, str):
        invalid("ITEM_WINDOW_INVALID")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        invalid("ITEM_WINDOW_INVALID")
    if result.utcoffset() is None:
        invalid("ITEM_WINDOW_INVALID")
    return result.astimezone(timezone.utc)


def interval(provenance, instant):
    """Only explicit absolute server time bounds; no renewal on a retry."""
    window = (provenance or {}).get("source_window_v1")
    if window is None:
        return {"valid_from": None, "valid_until": None}
    if not isinstance(window, dict) or set(window) != {"valid_from", "valid_until"}:
        invalid("ITEM_WINDOW_INVALID")
    start, end = _instant(window["valid_from"]), _instant(window["valid_until"])
    if start >= end:
        invalid("ITEM_WINDOW_INVALID")
    if not start <= instant < end:
        invalid("ITEM_SOURCE_EXPIRED")
    return {"valid_from": start.isoformat(), "valid_until": end.isoformat()}


async def source_terms(db, sources, instant=None):
    ids = [row["item_instance_id"] for source in sources for row in source["items"]]
    if not ids:
        return {}
    values = (await db.execute(select(ItemOwnership.item_instance_id, ItemOwnership.provenance_snapshot)
        .where(ItemOwnership.item_instance_id.in_(ids)).order_by(ItemOwnership.item_instance_id)
        .with_for_update(read=True))).all()
    if len(values) != len(ids):
        invalid()
    now = instant or await db.scalar(select(func.clock_timestamp()))
    return {iid:interval(data, now) for iid, data in values}


def attach(source, terms):
    return [{**item, **terms[item["item_instance_id"]]} for item in source["items"]]


async def pin(db, sources, heroes, snapshots, mode, ruleset, *, binding, boss=None):
    """The caller already owns hero and loadout locks. Never reproject a saved fight."""
    by_id = {snap.hero_id:snap for snap in snapshots}
    now = await db.scalar(select(func.clock_timestamp()))
    terms = await source_terms(db, sources, now)
    for index, source in enumerate(sources):
        hid = source["hero_id"]
        profile = make_profile(heroes[hid], by_id[hid], source, mode, ruleset,
                               advisory=False, valid_sources=attach(source, terms))
        frozen = dict(profile=profile, binding=binding, locked_at=now.isoformat())
        if index == 0 and boss is not None:
            frozen["boss"] = boss
        source["profile_pin"] = {**frozen, "checksum":digest([source, frozen])}


def physical_only(sources):
    return [{k:v for k,v in row.items() if k != "profile_pin"} for row in sources]


def verify_pin(source, *, snapshot=None, binding=None):
    frozen = dict(source["profile_pin"])
    receipt = frozen.pop("checksum")
    card = frozen["profile"]
    if (digest([physical_only([source])[0], frozen]) != receipt
            or card["fingerprint"] != digest({k:v for k,v in card.items() if k != "fingerprint"})
            or card["schema"] != SCHEMA or card["observation_schema"] != OBSERVATION
            or any(card[k] != source[k] for k in ("hero_id","owner_epoch","life_version"))
            or card["advisory"] is not False
            or (binding is not None and frozen["binding"] != binding)
            or (snapshot is not None and card["projection"] != digest(_identity_fields(snapshot)))):
        raise ValueError("PROFILE_BINDING_INVALID")
    return card


async def check_start(db, sources, *, instant=None):
    """Called under Stage 1 locks at admission/start, not after a finished fight."""
    if not sources or not any("profile_pin" in s for s in sources):
        return
    terms = await source_terms(db, sources, instant)
    for source in sources:
        if "profile_pin" not in source or verify_pin(source)["sources"] != attach(source, terms):
            invalid()


async def preview(db, actor, hero_id, mode):
    from fastapi import HTTPException
    from app.core import mvp_raid_profile
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from app.services.physical_loadout import capture_sources
    hero = await db.scalar(select(Hero).where(Hero.id == hero_id, Hero.owner_id == actor,
        Hero.is_deleted.is_(False)).options(noload("*")).with_for_update(of=Hero)
        .execution_options(populate_existing=True))
    if not hero:
        raise HTTPException(404, detail={"code":"HERO_NOT_FOUND"})
    ruleset = RULES[mode]
    if mode == "raid" and mvp_raid_profile.selected():
        await mvp_raid_profile.require_owned(db)
        ruleset = RAID_FULL
    sources = await capture_sources(db, [hero_id])
    hero = (await CombatSnapshotBuilder(db)._load_roster_heroes([hero_id]))[hero_id]
    try:
        snapshot = preview_snapshot(hero, ruleset)
        info = make_profile(hero, snapshot, sources[0], mode, ruleset, advisory=True,
                            valid_sources=attach(sources[0], await source_terms(db, sources)))
    except (ValueError, ArithmeticError) as error:
        raise HTTPException(409, detail={"code":getattr(error, "code", "HERO_PROFILE_UNAVAILABLE")}) from error
    from app.services import hero_hp
    if hero_hp.enabled():
        # The card shows what the next battle would really start with.
        info["resources"]["hp"]["starting"] = hero_hp.starting_points(hero, int(snapshot.max_hp))
    return info


async def historical(db, actor, hero_id, battle_uuid):
    """Only the account that supplied the hero can read its historic evidence.

    Never joins today's inventory, current hero or skill catalog. A buyer does not
    acquire old private inputs. The public manifest and status DTO are unchanged.
    """
    from fastapi import HTTPException
    from app.database.models.combat_execution import CombatExecutionJob
    from app.services.battle_execution.contract import checksum, validate_contract
    from app.services.battle_execution.contract import ExecutionError
    job = await db.scalar(select(CombatExecutionJob).where(
        CombatExecutionJob.battle_uuid==battle_uuid,
        CombatExecutionJob.state.in_(("COMPLETED","TECHNICAL_CANCELLED"))))
    unavailable = HTTPException(404, detail={"code":"HISTORICAL_PROFILE_UNAVAILABLE"})
    if not job:
        return await _direct_history(db, actor, hero_id, battle_uuid, unavailable)
    source = next((s for s in job.payload.get("physical_sources", [])
                   if s["hero_id"] == hero_id and s["owner_id"] == actor), None)
    if not source or "profile_pin" not in source:
        raise unavailable
    try:
        if checksum(job.payload) != job.input_checksum or job.payload["battle_uuid"] != battle_uuid:
            raise ValueError("mismatch")
        validate_contract(job.payload, require_current_source=False)
        return {**verify_pin(source), "battle_uuid":battle_uuid}
    except (ExecutionError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(409, detail={"code":"HISTORICAL_BINDING_INVALID"}) from error


async def _direct_history(db, actor, hero_id, battle_uuid, unavailable):
    """Direct Arena and synchronous Raid have no execution-job row."""
    from fastapi import HTTPException
    from sqlalchemy import text
    from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
    from app.database.models.raid_canonical import RaidCombatLinkage, RaidRoomLockSnapshot
    from app.schemas.combat_v2_replay import ReplayManifest
    from app.services.physical_loadout import raid_battle_identity
    stored = await db.scalar(select(CombatV2ReplayManifest.manifest_json)
        .join(CombatV2Battle, CombatV2Battle.id == CombatV2ReplayManifest.battle_id)
        .where(CombatV2Battle.battle_uuid == battle_uuid, CombatV2Battle.status == "completed"))
    if not stored:
        raise unavailable
    source = await db.scalar(text("""
        SELECT response FROM item_operation_receipts
        WHERE actor_id=:actor AND action='locked_profile_v1' AND intent_id=:intent
    """), dict(actor=actor,intent=f"{battle_uuid}:{hero_id}"))
    binding = battle_uuid
    if not source:
        row = (await db.execute(select(RaidRoomLockSnapshot.physical_sources,
              RaidRoomLockSnapshot.snapshot_checksum, RaidCombatLinkage.id)
            .join(RaidCombatLinkage, RaidCombatLinkage.room_id == RaidRoomLockSnapshot.room_id)
            .where(RaidCombatLinkage.combat_battle_uuid == battle_uuid,
                   RaidCombatLinkage.status == "COMPLETED"))).one_or_none()
        if not row or raid_battle_identity(row.id,row.snapshot_checksum) != battle_uuid:
            raise unavailable
        binding = row.snapshot_checksum
        source = next((s for s in row.physical_sources or []
                       if s["hero_id"] == hero_id and s["owner_id"] == actor), None)
    if not source or "profile_pin" not in source:
        raise unavailable
    try:
        manifest = ReplayManifest.model_validate(stored)
        participant = next(p for p in manifest.initial_state.participants
                           if p.hero_id == hero_id and p.user_id == actor)
        if manifest.battle_uuid != battle_uuid:
            raise ValueError("mismatch")
        return {**verify_pin(source, snapshot=participant, binding=binding), "battle_uuid":battle_uuid}
    except (ValueError, KeyError, TypeError, StopIteration) as error:
        raise HTTPException(409, detail={"code":"HISTORICAL_BINDING_INVALID"}) from error
