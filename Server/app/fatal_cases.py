"""Authority for the isolated lethal-raid contract. No public admission or live writer.

An admission freezes the participant. Only the server-side result producer may
confirm a fatal outcome. Delivery takes the natural result key, never a caller's
replacement owner, timestamp, equipment or boss. The caller owns the transaction.
"""
from datetime import timedelta, timezone
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload, noload

from app.core.config import settings
from app.database.models.hero import Hero, HeroCondition, HeroStats, HeroBodyPart, BodyPartStatus
from app.database.models.models import Item
from app.database.models.raid_canonical import RaidBossIdentity
from app.domain.hero_life import HeroLifeAuthority, LifeSnapshot, LifeState
from app.domain.legacy_hero_health import legacy_condition
from app.domain.management_health import PRIMARY, health_reference
from app.services.equipment import EquipmentService
from app.services.hero_activity import acquire_claim, assert_idle, release_claim
from app.services.item_ownership import ItemOwnershipService
from app.services.physical_loadout import capture_sources, verify_sources
from app.services.service_delivery import key, notify, reject
from app.services.wallet import digest

KIND = "lethal_raid_test"
WINDOW = timedelta(hours=168)


async def _isolated(db):
    if (settings.APP_ENV not in ("test", "testing")
            or db.get_bind().dialect.name != "postgresql"):
        reject("LETHAL_MODE_DISABLED")
    name = await db.scalar(text("select current_database()"))
    if not name.endswith("_test") or name == "arena_test" or name != db.get_bind().url.database:
        reject("LETHAL_MODE_DISABLED")


async def _decision_time(db):
    """Always called AFTER the case lock, never supplied by a client or job."""
    return await db.scalar(text("SELECT clock_timestamp()"))


async def _hero(db, hero_id):
    hero = await db.scalar(select(Hero).options(noload("*"), joinedload(Hero.stats))
                           .where(Hero.id == hero_id).with_for_update(of=Hero)
                           .execution_options(populate_existing=True))
    if not hero or hero.is_deleted or hero.is_permadead or hero.is_on_auction:
        reject("STALE_FATAL_AUTHORITY")
    return hero


async def _roster(db, battle, hero_id):
    return (await db.execute(text("""
        SELECT * FROM fatal_rosters WHERE battle_id=:battle AND hero_id=:hero FOR UPDATE
    """), dict(battle=battle, hero=hero_id))).mappings().one_or_none()


async def release_participant(db, battle, hero_id, attempt, reason):
    """Nonfatal outcome or verified abandonment. Cannot displace a confirmed result."""
    await _isolated(db)
    if reason not in ("nonfatal", "cancelled", "technical_failure"):
        reject("INVALID_RELEASE_REASON")
    roster = await _roster(db, battle, hero_id)
    if not roster:
        reject("FATAL_ROSTER_MISSING")
    event_key = digest("release", battle, hero_id)[:36]
    prior = await db.scalar(text("""
        SELECT payload FROM service_outbox WHERE operation_id=:op AND event_type='PARTICIPANT_RELEASED'
    """), dict(op=event_key))
    result = dict(battle_id=battle, hero_id=hero_id, attempt=attempt, reason=reason)
    if prior is not None:
        if prior != result:
            reject("PARTICIPANT_RELEASE_CONFLICT")
        return prior
    if await db.scalar(text("""
        SELECT true FROM confirmed_fatal_results WHERE battle_id=:battle AND hero_id=:hero
    """), dict(battle=battle, hero=hero_id)):
        reject("FATAL_RESULT_PENDING")
    if not await release_claim(db, hero_id=hero_id, owner_epoch=roster.owner_epoch,
                               operation_id=battle, attempt=attempt, kind=KIND):
        reject("STALE_FATAL_AUTHORITY")
    await notify(db, event_key, "PARTICIPANT_RELEASED", result)
    return result


async def pending_participants(db, limit=50):
    """Return work to inspect, not authority to assume a missing result was nonfatal."""
    await _isolated(db)
    return (await db.execute(text("""
        SELECT c.operation_id,c.hero_id,c.attempt,c.acquired_at,
               (r.hero_id IS NOT NULL) AS has_confirmed_result
        FROM hero_activity_claims c
        LEFT JOIN confirmed_fatal_results r ON r.battle_id=c.operation_id AND r.hero_id=c.hero_id
        WHERE c.kind='lethal_raid_test'
        ORDER BY c.acquired_at,c.hero_id LIMIT :lim
    """), dict(lim=max(1,min(100,limit))))).mappings().all()


async def _claim(db, roster, attempt):
    if type(attempt) is not int or attempt < 1:
        reject("STALE_FATAL_AUTHORITY")
    current = await db.scalar(text("""
        SELECT true FROM hero_activity_claims WHERE hero_id=:hero AND owner_id=:owner
          AND owner_epoch=:epoch AND kind=:kind AND operation_id=:battle AND attempt=:attempt
        FOR UPDATE
    """), dict(hero=roster.hero_id, owner=roster.owner_id, epoch=roster.owner_epoch,
               battle=roster.battle_id, kind=KIND, attempt=attempt))
    if not current:
        reject("STALE_FATAL_AUTHORITY")


async def freeze_participant(db, battle, hero_id, owner_id, epoch, boss_id, revival_template_id):
    """Trusted admission only. A missing attribution can only lead to review."""
    await _isolated(db)
    if len(key(battle)) > 128:
        reject("INVALID_BATTLE_ID")
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                     {"k":digest("fatal", battle, hero_id)})
    prior = await _roster(db, battle, hero_id)
    if prior:
        if (owner_id, epoch, boss_id, revival_template_id) != (
                prior.owner_id, prior.owner_epoch, prior.boss_id, prior.revival_template_id):
            reject("FATAL_ROSTER_CONFLICT")
        return
    await acquire_claim(db, hero_id=hero_id, owner_id=owner_id, owner_epoch=epoch,
                        kind=KIND, operation_id=battle)
    hero = await _hero(db, hero_id)
    health = health_reference(hero)
    HeroLifeAuthority.require_combat_admission(LifeSnapshot(
        str(hero_id), epoch, hero.life_version, LifeState.ALIVE, health.current_hp, health.max_hp))
    stats = await db.scalar(select(HeroStats).where(HeroStats.hero_id==hero_id)
                            .with_for_update().execution_options(populate_existing=True))
    if stats is None or any(type(getattr(stats, k)) is not int or getattr(stats, k)<0 for k in PRIMARY):
        reject("INVALID_PERMANENT_VECTOR")
    vector = {k: getattr(stats, k) for k in PRIMARY}
    sources = await capture_sources(db, [hero_id])
    template = await db.scalar(select(Item).where(Item.id == revival_template_id)
                               .with_for_update(read=True).execution_options(populate_existing=True))
    if not template or getattr(template.type, "value", template.type) not in ("consumable","artifact"):
        reject("REVIVAL_TEMPLATE_REQUIRED")
    if boss_id is not None and not await db.get(RaidBossIdentity, boss_id):
        reject("BOSS_IDENTITY_UNKNOWN")
    await db.execute(text("""
        INSERT INTO fatal_rosters(battle_id,hero_id,owner_id,owner_epoch,life_version,boss_id,
            revival_template_id,template_revision,sources,permanent_stats,mode)
        VALUES(:battle,:hero,:owner,:epoch,:life,:boss,:template,:revision,
               CAST(:sources AS jsonb),CAST(:vector AS jsonb),'LETHAL_RAID')
    """),dict(battle=battle,hero=hero_id,owner=owner_id,epoch=epoch,life=hero.life_version,
              boss=boss_id,template=template.id,revision=template.property_revision,
              sources=json.dumps(sources),vector=json.dumps(vector)))


async def confirm_result(db, battle, hero_id, attempt, boss_id, event_time, *, mode, outcome):
    """Internal final-result writer. event_time is the trusted combat event time."""
    await _isolated(db)
    roster = await _roster(db, battle, hero_id)
    if not roster or mode != roster.mode or outcome != "DEATH" or event_time.tzinfo is None:
        reject("FATAL_RESULT_NOT_AUTHORIZED")
    if boss_id is not None and roster.boss_id != boss_id:
        reject("FATAL_ATTRIBUTION_MISMATCH")
    params = dict(battle=battle, hero=hero_id, attempt=attempt, ts=event_time, boss=boss_id)
    prior = (await db.execute(text("""
        SELECT attempt,event_time,boss_id FROM confirmed_fatal_results
        WHERE battle_id=:battle AND hero_id=:hero
    """), params)).first()
    if prior:
        if tuple(prior) != (attempt, event_time, boss_id):
            reject("FATAL_RESULT_CONFLICT")
        return
    await _hero(db, hero_id)
    await _claim(db, roster, attempt)
    if event_time > await db.scalar(text("SELECT clock_timestamp()")):
        reject("FUTURE_FATAL_EVENT")
    await db.execute(text("""
        INSERT INTO confirmed_fatal_results(battle_id,hero_id,attempt,event_time,boss_id)
        VALUES(:battle,:hero,:attempt,:ts,:boss)
    """), params)


async def apply_fatal_result(db, battle, hero_id, attempt):
    """Idempotent by authoritative battle+participant, not delivery UUID."""
    await _isolated(db)
    roster = await _roster(db, battle, hero_id)
    params = dict(battle=battle, hero=hero_id)
    event = (await db.execute(text("""
        SELECT * FROM confirmed_fatal_results WHERE battle_id=:battle AND hero_id=:hero
    """),params)).mappings().one_or_none()
    if not roster or not event or event.attempt != attempt:
        reject("FATAL_RESULT_NOT_AUTHORIZED")
    prior = (await db.execute(text("""
        SELECT id,state FROM fatal_cases WHERE battle_id=:battle AND hero_id=:hero FOR UPDATE
    """),params)).first()
    if prior:
        return {"case_id":prior.id, "state":prior.state}
    hero = await _hero(db, hero_id)
    if (hero.owner_id,hero.owner_epoch,hero.life_version,hero.is_dead) != (
            roster.owner_id,roster.owner_epoch,roster.life_version,False):
        reject("STALE_FATAL_AUTHORITY")
    await _claim(db, roster, attempt)
    await verify_sources(db, roster.sources)
    if not await release_claim(db, hero_id=hero.id, owner_epoch=roster.owner_epoch,
                               kind=KIND, operation_id=battle, attempt=attempt):
        reject("STALE_FATAL_AUTHORITY")
    await EquipmentService(db).strip_entire_loadout_to_owner(hero_id, roster.owner_id)
    hero.is_dead = True
    hero.dead_at = event.event_time.astimezone(timezone.utc).replace(tzinfo=None)
    hero.condition = HeroCondition.DEAD
    hero.current_hp = 0
    hero.death_cause = "confirmed_lethal_raid"
    hero.total_deaths = (hero.total_deaths or 0) + 1
    await db.flush()
    await db.refresh(hero, ["life_version"])
    case_id = str(uuid4())
    state = "OPEN" if event.boss_id else "REVIEW"
    await db.execute(text("""
        INSERT INTO fatal_cases(id,battle_id,hero_id,state,deadline,death_version)
        VALUES(:cid,:battle,:hero,:state,:deadline,:life)
    """),dict(**params,cid=case_id,state=state,deadline=event.event_time+WINDOW,life=hero.life_version))
    result = {"case_id":case_id,"state":state}
    await notify(db, case_id, "FATAL_CASE", result)
    return result


async def _locked_case(db, case_id):
    case = (await db.execute(text("""
        SELECT c.*,r.owner_id,r.owner_epoch,r.revival_template_id,r.template_revision,
               r.permanent_stats,f.boss_id,f.event_time
        FROM fatal_cases c JOIN fatal_rosters r USING(battle_id,hero_id)
        JOIN confirmed_fatal_results f USING(battle_id,hero_id)
        WHERE c.id=:cid FOR UPDATE OF c
    """), {"cid":case_id})).mappings().one_or_none()
    if not case:
        reject("FATAL_CASE_NOT_FOUND")
    return case


async def _current_dead(db, case):
    hero = await _hero(db, case.hero_id)
    if (hero.owner_id,hero.owner_epoch,hero.life_version,hero.is_dead,hero.current_hp) != (
            case.owner_id,case.owner_epoch,case.death_version,True,0):
        reject("STALE_FATAL_AUTHORITY")
    await assert_idle(db, hero.id)
    return hero


async def _close(db, case, result):
    await db.execute(text("""
        UPDATE fatal_cases SET state=:state,result=CAST(:receipt AS jsonb) WHERE id=:cid
    """), dict(state=result["state"],receipt=json.dumps(result),cid=case.id))
    await notify(db, case.id, result["state"], result)
    return result


async def revive(db, actor_id, intent_id, case_id, epoch, item_id, version):
    await _isolated(db)
    fp = digest(case_id,epoch,item_id,version)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                     {"k":digest("revive",actor_id,key(intent_id))})
    receipt = (await db.execute(text("""
        SELECT fingerprint,result FROM revival_receipts WHERE actor_id=:actor AND intent_id=:intent
    """), dict(actor=actor_id,intent=intent_id))).first()
    if receipt:
        if receipt.fingerprint != fp:
            reject("REVIVAL_INTENT_CONFLICT")
        return receipt.result
    case = await _locked_case(db, case_id)
    if (actor_id,epoch)!=(case.owner_id,case.owner_epoch):
        raise HTTPException(403, detail={"code":"NOT_CASE_OWNER"})
    if case.result is not None:
        reject("FATAL_CASE_ALREADY_DECIDED")
    hero = await _current_dead(db, case)
    if type(item_id) is not int or type(version) is not int or version < 1:
        reject("INVALID_REVIVAL_ITEM")
    # Clock time, not transaction start time. A waiter may have crossed the deadline.
    if await _decision_time(db) >= case.deadline:
        reject("REVIVAL_WINDOW_CLOSED")
    await ItemOwnershipService(db).consume_revival_item(
        actor_id, item_id, expected_version=version, template_item_id=case.revival_template_id)
    parts = (await db.scalars(select(HeroBodyPart).where(HeroBodyPart.hero_id==hero.id)
                              .order_by(HeroBodyPart.id).with_for_update()
                              .execution_options(populate_existing=True))).all()
    revision = await db.scalar(select(Item.property_revision).where(
        Item.id==case.revival_template_id).with_for_update(read=True))
    if revision != case.template_revision:
        reject("REVIVAL_TEMPLATE_CHANGED")
    # Item and anatomy locks may also have blocked since the initial clock read.
    if await _decision_time(db) >= case.deadline:
        reject("REVIVAL_WINDOW_CLOSED")
    from app.core.game_config import cfg
    hero.current_hp = max(1, int(health_reference(hero).max_hp * cfg.resurrection.post_revival_hp_pct))
    hero.is_dead = False
    hero.dead_at = None
    hero.death_cause = None
    hero.resurrection_count += 1
    for part in parts:
        if part.status == BodyPartStatus.HEALTHY:
            part.status = BodyPartStatus.INJURED
    hero.condition = legacy_condition(hero, [p.status for p in parts])
    await db.flush()
    result = {"case_id":case.id,"state":"REVIVED","consumed_item_id":item_id}
    await db.execute(text("""
        INSERT INTO revival_receipts(actor_id,intent_id,fingerprint,case_id,item_instance_id,result)
        VALUES(:actor,:intent,:fp,:cid,:iid,CAST(:receipt AS jsonb))
    """),dict(actor=actor_id,intent=intent_id,fp=fp,cid=case.id,iid=item_id,receipt=json.dumps(result)))
    return await _close(db,case,result)


async def finalize_expired(db, case_id):
    await _isolated(db)
    case = await _locked_case(db, case_id)
    if case.result is not None:
        return case.result
    if not case.boss_id or case.state == "REVIEW":
        reject("FATAL_ATTRIBUTION_REVIEW")
    hero = await _current_dead(db,case)
    if await _decision_time(db) < case.deadline:
        reject("REVIVAL_WINDOW_OPEN")
    boss = await db.scalar(select(RaidBossIdentity).where(RaidBossIdentity.id==case.boss_id)
                            .with_for_update().execution_options(populate_existing=True))
    if not boss:
        reject("FATAL_ATTRIBUTION_REVIEW")
    previous = await db.scalar(text("""
        SELECT vector FROM boss_permanent_totals WHERE boss_id=:boss FOR UPDATE
    """),{"boss":boss.id})
    if previous is None:
        previous = dict.fromkeys(PRIMARY,0)
    # Exact Python integers -> PostgreSQL jsonb numeric. No float, gear or timed effects.
    totals = {k:previous[k]+case.permanent_stats[k] for k in PRIMARY}
    await db.execute(text("""
        INSERT INTO fatal_absorptions(case_id,boss_id,vector) VALUES(:cid,:boss,CAST(:v AS jsonb))
    """),dict(cid=case.id,boss=boss.id,v=json.dumps(case.permanent_stats)))
    await db.execute(text("""
        INSERT INTO boss_permanent_totals(boss_id,revision,vector) VALUES(:boss,1,CAST(:v AS jsonb))
        ON CONFLICT(boss_id) DO UPDATE SET revision=boss_permanent_totals.revision+1,
            vector=excluded.vector
    """),dict(boss=boss.id,v=json.dumps(totals)))
    boss.state_version += 1
    hero.is_permadead = True
    await db.flush()
    return await _close(db, case, {"case_id":case.id,"state":"ABSORBED","boss_id":boss.id})
