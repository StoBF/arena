"""One free, server-authored lesson. All mutations run in the caller's transaction.

The HTTP owner serializes the intent and commits once. A worker holds the fenced
session while applying one verified block. The simulator never receives a DB.
"""
from __future__ import annotations

import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import noload

from app.core.config import settings
from app.database.models.hero import Hero
from app.domain.management_health import health_reference
from app.services import service_delivery as delivery
from app.services.combat_v2.profile_catalog import digest
from app.services.hero_activity import assert_idle, require_owner_epoch
from app.services.item_commands import ItemCommand

RULESET = "pvp_legacy_r1_5"
CAPABILITY = "active_dodge"
ACTIVE = ("QUEUED", "LEASED", "RUNNING")
NO_OPENINGS = "NO_VERIFIED_OPPORTUNITIES"


def reject(code, status=409):
    raise HTTPException(status, detail={"code":code})


async def one(db, sql, **data):
    return (await db.execute(text(sql),data)).mappings().one_or_none()


async def _owned(db, actor, hid):
    hero = await db.scalar(select(Hero).options(noload("*")).where(
        Hero.id==hid, Hero.owner_id==actor, Hero.is_deleted.is_(False)
    ).with_for_update(of=Hero).execution_options(populate_existing=True))
    if not hero:
        reject("HERO_NOT_FOUND",404)
    return hero


async def progress(db, hid):
    data = await one(db,"SELECT * FROM hero_progress WHERE hero_id=:h",h=hid)
    revisions = (await db.scalars(text("""
        SELECT revision FROM hero_policy_versions WHERE hero_id=:h AND approved ORDER BY revision
    """),{"h":hid})).all()
    return dict(battle_xp=data.battle_xp if data else 0, mastery=data.mastery if data else 0,
                samples=data.samples if data else 0, policy_revision=data.policy_revision if data else 0,
                approved_revisions=[0,*revisions])


async def quota(db, actor):
    return await db.scalar(text("""
        SELECT state FROM introductory_claims WHERE account_id=:a AND state <> 'RELEASED'
    """),{"a":actor}) or "AVAILABLE"


def public_report(report):
    if not report:
        return None
    def counts(name):
        group = report[name]
        return dict(opportunities=group["eligible"], successes=group["confirmed"])
    # A new tactic that was never used made nothing worse: it only has no proven gain.
    unused = report["reason"] == "regression" and not report["attempts"]
    return dict(opportunities=report["opportunities"], attempts=report["attempts"],
                successes=report["confirmed"], false_reactions=report["false_reactions"],
                late=report["late"], insufficient_stamina=report["insufficient_stamina"],
                mastery=report["mastery"], promoted=report["promoted"],
                reason="no_benefit" if unused else report["reason"],
                before=counts("before"),after=counts("after"))


def public_session(row):
    return dict(schema="lesson_v1",id=row.id,hero_id=row.hero_id,owner_epoch=row.owner_epoch,
                state=row.state,started_at=row.first_started_at,completed_at=row.finished_at,
                block=row.block_index,blocks=row.input_json["protocol"]["blocks"],
                wait_reason=("worker_capacity" if row.state in ("QUEUED","LEASED") else row.last_error),
                estimated_start=None,report=public_report(row.report))


async def session_status(db, actor, lesson_id):
    row = await one(db,"SELECT * FROM training_sessions WHERE id=:id AND owner_id=:actor",
                    id=lesson_id,actor=actor)
    if row is None:
        reject("LESSON_NOT_FOUND",404)
    return public_session(row)


async def _capture(db, hero):
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from app.services.combat_v2.hero_profile import preview_snapshot, make_profile
    from app.services.combat_v2.profile_binding import source_terms, attach
    from app.services.physical_loadout import capture_sources
    from app.services.combat_v2.dodge_learning import lesson_protocol
    sources = await capture_sources(db,[hero.id])
    current = (await CombatSnapshotBuilder(db)._load_roster_heroes([hero.id]))[hero.id]
    healthy = health_reference(current).full
    from app.services import hero_hp
    if hero_hp.enabled():
        healthy = hero_hp.is_full(current)
    if not healthy or current.is_dead or current.is_permadead:
        reject("HERO_NOT_HEALTHY")
    snapshot = preview_snapshot(current,RULESET)
    proof = attach(sources[0],await source_terms(db,sources))
    card = make_profile(current,snapshot,sources[0],"one_v_one",RULESET,advisory=True,valid_sources=proof)
    dodge = next(a for a in card["actions"] if a["key"]==CAPABILITY)
    if not dodge["assessable"] or dodge["status"]!="executable":
        reject("DODGE_NOT_ELIGIBLE")
    # Bind this particular generated hero's practice schedule to the offer.
    # Already accepted lessons keep their exact frozen protocol, including v1.
    projection = snapshot.model_dump(mode="json")
    retry = await db.scalar(text("""SELECT count(*) FROM training_sessions
        WHERE hero_id=:h AND state='FAILED' AND last_error=:reason"""),{"h":hero.id,"reason":NO_OPENINGS})
    rules = lesson_protocol(projection,retry)
    if type(rules.get("blocks")) is not int or not 1<=rules["blocks"]<=128:
        reject("EXERCISE_CONFIGURATION_INVALID",503)
    current_policy = await progress(db,hero.id)
    data = dict(exercise=rules["exercise"],capability=CAPABILITY,semantic_major=1,mode="one_v_one",
                actor=current.owner_id,hero_id=current.id,epoch=current.owner_epoch,
                version=current.state_version,life=current.life_version,
                sources=proof,offer_profile=card["fingerprint"],content=card["content_revision"],
                ruleset=RULESET,policy_revision=current_policy["policy_revision"],
                mastery_cap=max(0,min(100,settings.TRAINING_MASTERY_CAP)),
                snapshot=projection,protocol=rules)
    return data,digest(data)


async def availability(db, actor, hid):
    hero=await _owned(db,actor,hid)
    enabled = settings.ARENA_TRAINING_ENABLED and settings.AUTOMATIC_DUEL_EXECUTION_ENABLED
    answer=dict(schema="training_v1",enabled=enabled,eligible=False,reason="disabled",hero_id=hid,
                owner_epoch=hero.owner_epoch,mode="one_v_one",capability=CAPABILITY,quota="AVAILABLE",
                sources=[],session=None,progress=None,offer=None)
    if not enabled and not settings.ARENA_LEARNED_DODGE_ENABLED:
        return answer
    answer["progress"]=await progress(db,hid)
    state=await quota(db,actor)
    answer["quota"]=state
    latest=await one(db,"""SELECT * FROM training_sessions WHERE owner_id=:a AND hero_id=:h
        AND owner_epoch=:epoch ORDER BY created_at DESC LIMIT 1""",a=actor,h=hid,epoch=hero.owner_epoch)
    if latest:
        answer["session"]=public_session(latest)
    from app.services.physical_loadout import capture_sources
    from app.services.combat_v2.profile_binding import source_terms, attach
    sources=await capture_sources(db,[hid])
    from app.services.item_ownership import ItemOwnershipError
    try:
        answer["sources"]=attach(sources[0],await source_terms(db,sources))
    except ItemOwnershipError as error:
        if error.code not in ("ITEM_SOURCE_EXPIRED","ITEM_WINDOW_INVALID"):
            raise
        # A now-ineligible item must not hide an already earned private report.
        answer["sources"]=[dict(item,valid_from=None,valid_until=None) for item in sources[0]["items"]]
        answer["reason"]="source_invalid"
        return answer
    if not enabled:
        return answer
    if state!="AVAILABLE":
        answer["reason"]=state.lower()
        return answer
    if (hero.is_on_auction or hero.is_dead or hero.is_permadead or
            await db.scalar(text("SELECT 1 FROM hero_activity_claims WHERE hero_id=:h"),{"h":hid})):
        answer["reason"]="busy"
        return answer
    try:
        frozen, fp=await _capture(db,hero)
    except HTTPException as error:
        if error.status_code!=409:
            raise
        answer["reason"]="not_healthy"
        return answer
    answer["sources"]=frozen["sources"]
    if await _full(db):
        answer["reason"]="queue_full"
        return answer
    # The opaque reference has no authority without the actor, epoch and
    # a matching fresh projection. Re-read never prolongs an existing offer.
    offer=await one(db,"""SELECT id,expires_at FROM training_offers WHERE owner_id=:a AND hero_id=:h
        AND fingerprint=:fp AND expires_at>clock_timestamp() AND NOT EXISTS
        (SELECT FROM training_sessions WHERE offer_id=training_offers.id)
        ORDER BY expires_at DESC LIMIT 1""",a=actor,h=hid,fp=fp)
    if not offer:
        offer=await one(db,"""INSERT INTO training_offers(id,owner_id,hero_id,owner_epoch,fingerprint,expires_at)
            VALUES(:id,:a,:h,:e,:fp,clock_timestamp()+interval '5 minutes') RETURNING id,expires_at""",
            id=str(uuid4()),a=actor,h=hid,e=hero.owner_epoch,fp=fp)
    answer.update(eligible=True,reason="available",offer=dict(id=offer.id,expires_at=offer.expires_at,
                  blocks=frozen["protocol"]["blocks"]))
    return answer


async def _full(db):
    n = await db.scalar(text("SELECT count(*) FROM training_sessions WHERE finished_at IS NULL"))
    return n >= max(1,min(64,settings.TRAINING_QUEUE_LIMIT))


async def find_intent(db, actor, hero_id, offer_id, intent):
    row=await one(db,"SELECT * FROM training_sessions WHERE owner_id=:a AND intent_id=:i",a=actor,i=intent)
    if not row:
        return None
    if row.hero_id!=hero_id or row.offer_id!=offer_id:
        reject("LESSON_INTENT_CONFLICT")
    return public_session(row)


async def accept(db, actor, hid, offer_id, intent):
    if not await db.scalar(text("SELECT id FROM combat_execution_budget WHERE id=1 FOR UPDATE")):
        reject("TRAINING_BUDGET_MISSING",503)
    prior=await find_intent(db,actor,hid,offer_id,intent)
    if prior:
        return prior
    if not settings.ARENA_TRAINING_ENABLED or not settings.AUTOMATIC_DUEL_EXECUTION_ENABLED:
        reject("LESSONS_DISABLED",403)
    if await _full(db):
        reject("TRAINING_QUEUE_FULL",429)
    offer=await one(db,"SELECT * FROM training_offers WHERE id=:id AND owner_id=:a AND hero_id=:h FOR UPDATE",
                    id=offer_id,a=actor,h=hid)
    if not offer:
        reject("LESSON_OFFER_INVALID")
    hero=await _owned(db,actor,hid)
    require_owner_epoch(hero,offer.owner_epoch)
    await assert_idle(db,hid)
    if await quota(db,actor)!="AVAILABLE":
        reject("INTRO_ALREADY_CLAIMED")
    frozen,fp=await _capture(db,hero)
    if fp!=offer.fingerprint or offer.expires_at<=await db.scalar(text("SELECT clock_timestamp()")):
        reject("LESSON_OFFER_STALE")
    if await db.scalar(text("SELECT 1 FROM training_sessions WHERE offer_id=:id"),{"id":offer_id}):
        reject("LESSON_OFFER_USED")
    receipt=await delivery.reserve_intro(db,actor,"lesson:"+intent,hid,offer.owner_epoch)
    row=await one(db,"""INSERT INTO training_sessions
        (id,operation_id,offer_id,owner_id,hero_id,owner_epoch,intent_id,fingerprint,input_json)
        VALUES(:id,:op,:offer,:a,:h,:e,:i,:fp,CAST(:payload AS jsonb)) RETURNING *""",
        id=str(uuid4()),op=receipt["operation_id"],offer=offer_id,a=actor,h=hid,e=offer.owner_epoch,
        i=intent,fp=fp,payload=json.dumps(frozen,allow_nan=False))
    return public_session(row)


async def _attempt(db,row):
    op=await one(db,"SELECT * FROM service_deliveries WHERE id=:op FOR UPDATE",op=row.operation_id)
    if not op or op.account_id!=row.owner_id or op.owner_epoch!=row.owner_epoch or op.hero_id!=row.hero_id:
        reject("LESSON_DELIVERY_CONFLICT")
    return op


async def _terminal(db,row,state,report=None,reason=None):
    updated=await one(db,"""UPDATE training_sessions SET state=:state,finished_at=clock_timestamp(),
        block_index=(SELECT count(*) FROM training_blocks WHERE session_id=:id), last_error=:reason,
        report=CAST(:report AS jsonb), continuation=NULL,worker_id=NULL, attempt_id=NULL,heartbeat_at=NULL,
        process_pid=NULL,process_host=NULL,process_created_at=NULL,lease_expires_at=NULL
        WHERE id=:id AND finished_at IS NULL AND generation=:g RETURNING *""",id=row.id,g=row.generation,
        state=state,reason=reason,report=json.dumps(report,allow_nan=False) if report else None)
    if not updated:
        reject("STALE_TRAINING_FENCE")
    return public_session(updated)


async def cancel(db,actor,lesson_id):
    row=await one(db,"SELECT * FROM training_sessions WHERE id=:id AND owner_id=:a FOR UPDATE",id=lesson_id,a=actor)
    if not row:
        reject("LESSON_NOT_FOUND",404)
    if row.state=="CANCELLED":
        return public_session(row)
    if row.state not in ("QUEUED","LEASED") or row.first_started_at is not None:
        reject("LESSON_CANCELLATION_CLOSED")
    if row.state=="LEASED":
        # A LEASED worker has not committed the process handoff. Supersede
        # only that exact attempt; the worker re-locks before sending inputs.
        from app.services.battle_execution.training_worker import lock_prestart_cancel, LostClaim
        try:
            await lock_prestart_cancel(db,row)
        except LostClaim as error:
            raise HTTPException(409,detail={"code":"LESSON_RECONCILING"}) from error
        await db.execute(text("UPDATE training_sessions SET state='QUEUED' WHERE id=:id"),{"id":row.id})
    op=await _attempt(db,row)
    await delivery.finalize_delivery(db,op.id,op.attempt,"cancel",actor_id=actor)
    return await _terminal(db,row,"CANCELLED")


async def fail_lesson(db,row,reason):
    op=await _attempt(db,row)
    await delivery.finalize_delivery(db,op.id,op.attempt,"technical",reason=reason)
    await _terminal(db,row,"FAILED",reason=reason)


async def _verify_held(db,row,op):
    from app.services.physical_loadout import verify_sources
    from app.services.combat_v2.profile_binding import attach,source_terms
    if (digest(row.input_json)!=row.fingerprint or row.input_json["epoch"]!=row.owner_epoch
            or row.input_json["actor"]!=row.owner_id or row.input_json["hero_id"]!=row.hero_id):
        reject("LESSON_INPUT_INVALID")
    await verify_sources(db,op.sources)
    # Revalidate the original absolute window at each handoff and delivery.
    # Pinning the first-start clock here would renew expired gear on retries.
    proof=attach(op.sources[0],await source_terms(db,op.sources))
    if proof!=row.input_json["sources"]:
        reject("LESSON_SOURCE_CHANGED")
    hero=await _owned(db,row.owner_id,row.hero_id)
    if (hero.owner_epoch!=row.owner_epoch or hero.life_version!=row.input_json["life"]
            or hero.is_dead or hero.is_permadead or hero.is_on_auction):
        reject("HERO_UNAVAILABLE")


async def start_block(db,row):
    op=await _attempt(db,row)
    if row.block_index:
        from app.services.battle_execution.training_compute import digest as wire_digest
        prior=await one(db,"""SELECT result,output_digest FROM training_blocks
            WHERE session_id=:id AND block_index=:index""",id=row.id,index=row.block_index-1)
        if (not prior or row.continuation!=prior.result or wire_digest(row.continuation)!=prior.output_digest):
            await fail_lesson(db,row,"CONTINUATION_MISMATCH")
            return False
    elif row.continuation is not None:
        await fail_lesson(db,row,"CONTINUATION_MISMATCH")
        return False
    try:
        await _verify_held(db,row,op)
    except HTTPException:
        await fail_lesson(db,row,"SOURCE_INVALID")
        return False
    if op.state=="HELD":
        await delivery.start_delivery(db,op.id,op.attempt)
    else:
        await delivery.retry_delivery(db,op.id,op.attempt)
    return True


async def _progress_row(db,hid):
    await db.execute(text("INSERT INTO hero_progress(hero_id) VALUES(:h) ON CONFLICT DO NOTHING"),{"h":hid})
    return await one(db,"SELECT * FROM hero_progress WHERE hero_id=:h FOR UPDATE",h=hid)


async def _register(db, state, *, actor, epoch, kind, effect, evidence, revision,
                    xp=0, mastery=0, samples=0, opponent=None):
    """No asynchronous backlog: event, applied cursor and outcome commit together."""
    seq=state.last_applied+1
    await db.execute(text("""INSERT INTO hero_progress_events
        (hero_id,seq,kind,effect_id,owner_id,owner_epoch,opponent_id,battle_xp,mastery,samples,revision,evidence)
        VALUES(:h,:seq,:kind,:effect,:a,:e,:opp,:xp,:m,:n,:rev,CAST(:proof AS jsonb))"""),
        dict(h=state.hero_id,seq=seq,kind=kind,effect=effect,a=actor,e=epoch,opp=opponent,xp=xp,
             m=mastery,n=samples,rev=revision,proof=json.dumps(evidence,allow_nan=False)))
    applied=await db.scalar(text("""UPDATE hero_progress
        SET last_applied=:seq,battle_xp=battle_xp+:xp,mastery=mastery+:m,samples=samples+:n,
            policy_revision=:rev WHERE hero_id=:h AND last_applied=:previous RETURNING last_applied"""),
        dict(h=state.hero_id,previous=state.last_applied,seq=seq,xp=xp,m=mastery,n=samples,rev=revision))
    if applied!=seq:
        reject("HERO_PROGRESS_RETRY")


async def finish_block(db,row,result):
    if not result["complete"]:
        return False
    from app.services.combat_v2.dodge_learning import validate_policy, _report
    report=dict(result["report"])
    protocol=row.input_json["protocol"]
    if (row.block_index+1!=protocol["blocks"] or result["next_block"]!=protocol["blocks"]
            or not report.get("delivered")
            or report["opportunities"]<protocol["min_opportunities"]
            or report["training_opportunities"]<protocol["min_training"]
            or report["controls"]<protocol["min_controls"]):
        await fail_lesson(db,row,NO_OPENINGS)
        return True
    op=await _attempt(db,row)
    try:
        await _verify_held(db,row,op)
    except HTTPException:
        await fail_lesson(db,row,"SOURCE_INVALID")
        return True
    state=await _progress_row(db,row.hero_id)
    if state.policy_revision!=row.input_json["policy_revision"]:
        reject("POLICY_CHANGED_DURING_LESSON")
    candidate=result.get("candidate")
    rows=result.get("rows",[])
    if (not validate_policy(candidate,row.hero_id) or result.get("seal")!=candidate["checksum"]
            or candidate["protocol_digest"]!=digest(protocol)
            or result["binding"]!=digest([row.input_json["snapshot"],row.hero_id,digest(protocol)])
            or len(rows)!=len(protocol["episodes"])
            or candidate["training_digest"]!=digest(rows[:protocol["train"]])
            or report!=_report(rows,candidate,protocol)):
        await fail_lesson(db,row,"CANDIDATE_INVALID")
        return True
    selected=state.policy_revision
    # The first exercise measures improvement against baseline, not a buyer's
    # previous trained artifact. Never replace an untested parent.
    if selected and report["promoted"]:
        report.update(promoted=False,reason="no_benefit")
    if candidate and validate_policy(candidate,row.hero_id):
        revision=await db.scalar(text("""
            SELECT COALESCE(max(revision),0)+1 FROM hero_policy_versions WHERE hero_id=:h
        """),{"h":row.hero_id})
        await db.execute(text("""INSERT INTO hero_policy_versions
            (hero_id,revision,parent_revision,owner_epoch,session_id,capability,semantic_major,
             feature_schema,method,inputs_digest,compatibility,artifact,measurements,approved,checksum)
            VALUES(:h,:r,:parent,:e,:sid,'active_dodge',1,:features,:method,:inputs,:rules,
                   CAST(:artifact AS jsonb),CAST(:metrics AS jsonb),:approved,:sum)"""),
            dict(h=row.hero_id,r=revision,parent=candidate["parent_revision"],e=row.owner_epoch,sid=row.id,
                 features=candidate["features"],method=candidate["method"],inputs=candidate["training_digest"],
                 rules=RULESET,artifact=json.dumps(candidate,allow_nan=False),metrics=json.dumps(report,allow_nan=False),
                 approved=report["promoted"],sum=digest(candidate)))
        if report["promoted"]:
            selected=revision
    gain=min(max(0,int(report["mastery"])),row.input_json["mastery_cap"],10000-state.mastery)
    report.update(mastery=gain,policy_revision=selected)
    await _register(db,state,actor=row.owner_id,epoch=row.owner_epoch,kind="lesson",effect=row.id,
        evidence={"digest":report["evidence_digest"],"protocol":digest(protocol),"source":row.fingerprint},
        revision=selected,mastery=gain,samples=report["opportunities"])
    await delivery.finalize_delivery(db,op.id,op.attempt,"delivered",result_id="visible-dodge:"+row.id,
                                     policy_accepted=report["promoted"])
    await _terminal(db,row,"COMPLETED",report=report)
    return True


async def selection(db,actor,hid,epoch,revision,intent,*,lookup=False):
    if not (settings.ARENA_TRAINING_ENABLED or settings.ARENA_LEARNED_DODGE_ENABLED):
        reject("LESSONS_DISABLED",403)
    receipt=ItemCommand(db,actor,"dodge_policy",intent,[hid,epoch,revision])
    cached=await receipt.prior()
    hero=await _owned(db,actor,hid)
    require_owner_epoch(hero,epoch)
    if cached or lookup:
        return cached
    await assert_idle(db,hid)
    state=await _progress_row(db,hid)
    if revision and not await policy_artifact(db,hid,revision):
        reject("POLICY_NOT_APPROVED")
    if state.policy_revision!=revision:
        await _register(db,state,actor=actor,epoch=epoch,kind="selection",effect=str(uuid4()),
                        evidence={"previous":state.policy_revision},revision=revision)
    return await receipt.save(await progress(db,hid),effect=None,notify=False)


async def policy_artifact(db,hid,revision):
    if not revision:
        return None
    from app.services.combat_v2.dodge_learning import validate_policy
    row=await one(db,"""SELECT artifact,checksum FROM hero_policy_versions WHERE hero_id=:h
                       AND revision=:r AND approved AND compatibility=:rule""",h=hid,r=revision,rule=RULESET)
    if row and row.checksum==digest(row.artifact) and validate_policy(row.artifact,hid):
        return row.artifact
    return None


async def duel_inputs(db,sources):
    """Private companion to a canonical PvP job. Never included in replay/roll identity."""
    from app.services.combat_v2.dodge_policy import SCHEMA
    actors={}
    legacy_cells={}
    for source in sources:
        hid=source["hero_id"]
        revision=await db.scalar(text("SELECT policy_revision FROM hero_progress WHERE hero_id=:h"),{"h":hid})
        artifact=await policy_artifact(db,hid,revision)
        if artifact and artifact["schema"]==SCHEMA:
            from app.services.combat_v2.dodge_learning import BLOCK, TRAIN
            from app.services.combat_v2.dodge_curriculum import legacy_support
            # One immutable training prefix, not the full continuation history.
            rows=await db.scalar(text("""
                SELECT b.result->'rows' FROM hero_policy_versions v
                JOIN training_sessions t ON t.id=v.session_id AND t.hero_id=v.hero_id
                JOIN training_blocks b ON b.session_id=t.id AND b.block_index=:last
                WHERE v.hero_id=:h AND v.revision=:revision AND v.approved
                    AND t.state='COMPLETED' AND t.report->>'policy_checksum'=:checksum
            """),dict(h=hid,revision=revision,last=TRAIN//BLOCK-1,checksum=artifact["checksum"]))
            legacy_cells[str(hid)]=legacy_support(artifact,rows)
        actors[str(hid)]=dict(epoch=source["owner_epoch"],owner=source["owner_id"],
            revision=revision if artifact else 0,artifact=artifact)
    return dict(schema="duel_learning_v2",ruleset=RULESET,actors=actors,legacy_cells=legacy_cells,
                xp=max(0,min(100,settings.TRAINING_DUEL_XP)),cooldown_hours=24,daily_cap=5)


async def settle_duel(db, job, counters):
    """Only invoked after the signed result of a pinned ordinary duel, before claim release."""
    locked=job.payload["duel_learning"]
    seats=locked["actors"]
    for key in sorted(seats,key=int):
        source=seats[key]
        hid=int(key)
        hero=await _owned(db,source["owner"],hid)
        require_owner_epoch(hero,source["epoch"])
        opponent=next(x for k,x in seats.items() if k!=key)
        if source["owner"]==opponent["owner"]:
            reject("DUEL_SELF_PROGRESS_FORBIDDEN")
        state=await _progress_row(db,hid)
        old=await one(db,"""SELECT seq,owner_epoch FROM hero_progress_events
              WHERE hero_id=:h AND kind='duel' AND effect_id=:battle""",h=hid,battle=job.battle_uuid)
        if old:
            if old.owner_epoch!=source["epoch"]:
                reject("STALE_PROGRESS")
            continue
        farming=await one(db,"""SELECT count(*) n, count(*) FILTER (WHERE opponent_id=:op) repeats
            FROM hero_progress_events WHERE hero_id=:h AND kind='duel' AND battle_xp>0
                AND created_at>clock_timestamp()-make_interval(hours=>:hours)""",
            h=hid,op=opponent["owner"],hours=locked["cooldown_hours"])
        amount=locked["xp"] if farming.n<locked["daily_cap"] and not farming.repeats else 0
        # Ordinary contacts alone have no paired counterfactual. Record the
        # measured decision but never auto-promote a policy from a replay.
        await _register(db,state,actor=hero.owner_id,epoch=hero.owner_epoch,kind="duel",
            effect=job.battle_uuid,opponent=opponent["owner"],xp=amount,revision=state.policy_revision,
            evidence={"room_id":job.room_id,"battle":job.battle_uuid,"input_hash":job.input_checksum,
                "generation":job.generation,"revision_used":source["revision"],"observed":counters.get(key,{}),
                "decision":"retain_no_paired_control","repeat_limited":amount==0,
                "total":state.battle_xp+amount})


async def listing_boundary(db,hid):
    # All progress is computed before publication. Nothing CPU-bound is
    # allowed to run beneath an auction lock. Pending/corrupt rows fail closed.
    if not (settings.ARENA_TRAINING_ENABLED or settings.ARENA_LEARNED_DODGE_ENABLED):
        return None
    if await db.scalar(text("SELECT 1 FROM hero_progress_reconciliation WHERE hero_id=:h"),{"h":hid}):
        reject("HERO_PROGRESS_PENDING")
    return await db.scalar(text("SELECT last_applied FROM hero_progress WHERE hero_id=:h"),{"h":hid}) or 0


async def public_summaries(db,ids):
    if not ids or not (settings.ARENA_TRAINING_ENABLED or settings.ARENA_LEARNED_DODGE_ENABLED):
        return {}
    rows=await db.execute(text("""SELECT hero_id,battle_xp,mastery,samples FROM hero_progress
        WHERE hero_id=ANY(:ids)"""),{"ids":list(ids)})
    return {r.hero_id:dict(battle_xp=r.battle_xp,mastery=r.mastery,samples=r.samples) for r in rows}
