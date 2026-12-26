"""Revision 0061: resolve missing execution authority, never reconstruct a loadout.

Run only on the migration owner's PostgreSQL transaction. Classification is
separate from mutation. No worker credentials, simulation, reward replay,
independent connection or commit. Keep the final SQL invariant in 0061.
"""
import asyncio
from collections import Counter
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from migrations.legacy_pool_finality import reconcile_pool
from migrations.legacy_raid_finality import reconcile_raids

ACTIVE = {"LEASED", "RUNNING", "RESULT_READY"}
TERMINAL = {"COMPLETED", "TECHNICAL_CANCELLED"}
REASON = "LEGACY_EXECUTION_AUTHORITY_MISSING"
# Same scope as 0061's SQL guard, not every historical battle or search.
LEGACY = """j.state NOT IN ('COMPLETED','TECHNICAL_CANCELLED')
    AND (j.room_id IS NOT NULL OR j.payload->>'reservation' IS NOT NULL
         OR j.payload->'initial_state'->>'mode'='raid')
    AND (jsonb_typeof(j.payload->'physical_sources') IS DISTINCT FROM 'array'
         OR j.payload->'physical_sources'='[]'::jsonb)"""


def _require(ok, row, detail):
    if not ok:
        raise RuntimeError(f"LEGACY_EXECUTION_UNVERIFIABLE job={row['job_id']} room={row['room_id']} "
                           f"state={row['state']}: {detail}")


def inspect_history(conn):
    """Read only, also valid before 0054 has added scheduling fields."""
    if conn.scalar(text("SELECT to_regclass('public.combat_execution_jobs')")) is None:
        return {}
    # Use transaction time, not time after a potentially lengthy pg_dump.
    # An owner live on entry cannot be treated as abandoned during backup.
    live = conn.execute(text("""
        SELECT job_id,room_id,state,lease_expires_at FROM public.combat_execution_jobs
        WHERE state IN ('LEASED','RUNNING','RESULT_READY')
          AND (lease_expires_at IS NULL OR lease_expires_at > transaction_timestamp())
        ORDER BY job_id LIMIT 1
    """)).mappings().first()
    if live:
        raise RuntimeError(f"LEGACY_WORKER_ACTIVE job={live['job_id']} room={live['room_id']} "
                           f"state={live['state']} lease={live['lease_expires_at']}: "
                           "перевірте виконавця, дочекайтеся завершення оренди та повторіть START.")
    return dict(conn.execute(text(f"""
        SELECT count(*) FILTER (WHERE state='COMPLETED') AS completed,
               count(*) FILTER (WHERE incompatible AND state='QUEUED') AS queued,
               count(*) FILTER (WHERE incompatible AND state<>'QUEUED') AS interrupted,
               count(*) FILTER (WHERE state='TECHNICAL_CANCELLED') AS cancelled
          FROM (SELECT state, ({LEGACY}) AS incompatible FROM public.combat_execution_jobs j) jobs
    """)).mappings().one())


def _attempt(conn, job):
    if job["state"] in ACTIVE:
        _require(job["expired"] and job["owner"] and job["attempt_id"], job,
                 "не підтверджено завершення оренди виконавця")
    attempts = conn.execute(text("""
        SELECT * FROM public.combat_execution_attempts
        WHERE job_id=:job AND (attempt_id=:attempt OR finished_at IS NULL) FOR UPDATE
    """), dict(job=job["job_id"], attempt=job["attempt_id"])).mappings().all()
    if job["attempt_id"] is None:
        _require(not attempts and not job["owner"] and job["generation"] == job["attempt_count"] == 0,
                 job, "немає підтвердження власника спроби")
        return
    _require(len(attempts) == 1 and all(attempts[0][k] == job[k] for k in
             ("generation","owner","attempt_id","state")) and
             (attempts[0]["finished_at"] is None) == (job["state"] in ACTIVE),
             job, "звірте власника, покоління і стан останньої спроби")


def prepare_arena_slots(conn):
    """0053 allowed overlapping active attempts per arena. Before 0054's
    unique index, reap only expired duplicates using the normal retry state.
    No publication/lease extension; 0061 handles incompatible queued work.
    """
    conn.exec_driver_sql("LOCK TABLE public.combat_execution_jobs, public.combat_execution_attempts IN EXCLUSIVE MODE NOWAIT")
    inspect_history(conn)
    rows = conn.execute(text("""
        SELECT j.*, lease_expires_at <= transaction_timestamp() AS expired
        FROM public.combat_execution_jobs j
        WHERE state IN ('LEASED','RUNNING','RESULT_READY')
          AND payload->'initial_state'->>'arena_id' IN (
              SELECT payload->'initial_state'->>'arena_id' FROM public.combat_execution_jobs
              WHERE state IN ('LEASED','RUNNING','RESULT_READY') GROUP BY 1 HAVING count(*)>1)
        ORDER BY job_id FOR UPDATE NOWAIT
    """)).mappings().all()
    for row in rows:
        _attempt(conn, row)
        _require(row["state"] != "RESULT_READY" and not row["artifact_checksum"] and not conn.scalar(
                 text("SELECT EXISTS(SELECT FROM public.combat_execution_artifacts WHERE job_id=:job_id)"),row), row,
                 "виявлено непідтверджений результат; перевірте артефакт виконавця")
        conn.execute(text("""UPDATE public.combat_execution_attempts
            SET state='RETRY_PENDING',finished_at=clock_timestamp(),error_code='EXECUTION_LEASE_EXPIRED'
            WHERE attempt_id=:attempt_id"""), row)
        conn.execute(text("""UPDATE public.combat_execution_jobs SET state='RETRY_PENDING',
            last_error='EXECUTION_LEASE_EXPIRED',queued_at=clock_timestamp(),status_version=status_version+1
            WHERE job_id=:job_id"""), row)
    if rows:
        # Drain the deferred commit fence before 0054 alters the same table.
        conn.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")


def _identity(conn, job):
    from app.services.battle_execution.contract import checksum
    payload = job["payload"]
    initial = payload.get("initial_state") or {}
    _require(isinstance(initial, dict) and payload.get("contract") == "arena.battle_execution.v1"
             and checksum(payload) == job["input_checksum"] and checksum(job["policy_json"]) == job["policy_checksum"]
             and (payload.get("source_identity") or {}).get("sha256") == job["source_sha256"]
             and initial.get("battle_uuid") == payload.get("battle_uuid") == job["battle_uuid"],
             job, "змінився зафіксований вхід, версія або UUID бою")
    battle = conn.execute(text("""
        SELECT b.*, m.initial_state_json, m.manifest_json
        FROM public.combat_v2_battles b JOIN public.combat_v2_replay_manifests m
          ON m.battle_id=b.id AND m.battle_uuid=b.battle_uuid
        WHERE b.id=:battle_id AND b.battle_uuid=:battle_uuid
    """), job).mappings().one_or_none()
    _require(battle and battle["initial_state_json"] == initial
             and battle["snapshot_checksum"] == initial.get("snapshot_checksum")
             and battle["arena_id"] == initial.get("arena_id") == job["arena_key"]
             and (job["room_id"] is None or battle["room_id"] == job["room_id"] == initial.get("room_id")),
             job, "звірте зв’язок завдання, бою і початкового стану повтору")
    if job["state"] not in TERMINAL:
        _attempt(conn, job)
        _require(payload.get("physical_sources") in (None, []) and
                 not (job["last_error"] or "").startswith("EXECUTION_RECOVERY_INTEGRITY:"),
                 job, "суперечливий склад або карантин цілісності")
        _require(battle["status"] == "prepared" and battle["winner_team"] is None
                 and battle["manifest_json"] == payload.get("manifest")
                 and (battle["manifest_json"].get("summary") or {}).get("status") == "prepared"
                 and not job["finished_at"] and not job["artifact_checksum"] and job["state"] != "RESULT_READY"
                 and not battle["finished_at"] and not battle["total_events"] and not battle["total_ticks"]
                 and not conn.scalar(text("""
                 SELECT EXISTS (SELECT FROM public.combat_execution_artifacts WHERE job_id=:job_id)
                     OR EXISTS (SELECT FROM public.combat_execution_outbox WHERE job_id=:job_id)
                     OR EXISTS (SELECT FROM public.combat_v2_battle_events WHERE battle_id=:battle_id)
                     OR EXISTS (SELECT FROM public.combat_v2_battle_checkpoints WHERE battle_id=:battle_id)
                 """), job), job, "наявний результат, артефакт або події; потрібна звірка публікації")
    return battle


def _room(conn, job, battle):
    reservation = job["payload"].get("reservation") or {}
    initial = job["payload"]["initial_state"]
    room = conn.execute(text("""
        SELECT r.*, b.epoch, b.policy_checksum, b.job_id FROM public.battle_rooms r
        JOIN public.combat_execution_room_bindings b ON b.room_id=r.id
        WHERE r.id=:room_id AND b.job_id=:job_id AND b.epoch=:room_epoch
    """), job).mappings().one_or_none()
    _require(room and isinstance(reservation, dict) and reservation.get("room_id")==job["room_id"]
             and reservation.get("epoch")==job["room_epoch"] and room["policy_checksum"]==job["policy_checksum"]
             and room["mode"]==initial.get("mode"), job, "перевірте кімнату, прив’язку та епоху резерву")
    results = conn.execute(text("SELECT * FROM public.battle_results WHERE room_id=:room_id"),job).mappings().all()
    actors = initial.get("participants")
    _require(isinstance(actors, list) and actors and all(isinstance(p, dict) and p.get("team_id") in ("a","b")
             and type(p.get("hero_id")) is int and type(p.get("user_id")) is int for p in actors),
             job, "неповні дані власників у складі")
    roster = {a["hero_id"]:a["user_id"] for a in actors}
    _require(len(actors)==len(roster) and isinstance(reservation.get("hero_ids"), list)
             and sorted(roster)==sorted(reservation["hero_ids"]), job, "склад не відповідає резерву")
    for team in ("a","b"):
        team_users = set(room[f"team_{team}_ids"] or [])
        members = [p for p in actors if p["team_id"]==team]
        _require(members and team_users==set(initial.get(f"team_{team}_user_ids") or [])
                 and {p["user_id"] for p in members} == team_users, job, "невідповідність власників команд")
        if job["state"] not in TERMINAL:
            _require(sorted(room[f"team_{team}_hero_ids"] or [])==sorted(p["hero_id"] for p in members),
                     job, "склад команди змінився після резервування")
    if job["state"] in TERMINAL:
        completed = job["state"]=="COMPLETED"
        _require(len(results)==1 and room["status"]==("completed" if completed else "cancelled")
                 and battle["status"]==room["status"] and battle["winner_team"]==results[0]["winner_team"]
                 and isinstance(results[0]["rewards"],dict) and job["finished_at"] is not None,
                 job, "звірте завершений бій і квитанцію нагород; повторне нарахування заборонене")
        if completed:
            manifest=battle["manifest_json"]
            _require(manifest.get("summary")==battle["summary_json"]
                     and battle["summary_json"].get("status")=="completed"
                     and battle["summary_json"].get("winner_team")==battle["winner_team"]
                     and battle["winner_team"] in (None,"a","b","draw")
                     and manifest.get("event_count")==battle["total_events"]==battle["summary_json"].get("total_events")
                     and conn.scalar(text("""SELECT count(*)=:total_events AND count(*)=count(DISTINCT seq)
                            AND min(seq) IN (0,1) AND max(seq)-min(seq)+1=count(*)
                            FROM public.combat_v2_battle_events WHERE battle_id=:battle_id"""),
                            dict(battle_id=job["battle_id"],total_events=battle["total_events"])),
                     job, "невідповідність результату або подій повтору")
        else:
            _require(battle["winner_team"] is None,job,"технічне скасування має переможця")
    else:
        _require(not results and room["status"]=="simulating" and not room["finished_at"],
                 job, "кімната не в симуляції або вже є результат")
        claims=conn.execute(text("""
            SELECT c.hero_id,c.owner_id FROM public.hero_activity_claims c
            JOIN public.heroes h ON (h.id,h.owner_id,h.owner_epoch)=(c.hero_id,c.owner_id,c.owner_epoch)
            WHERE c.kind='room' AND c.operation_id=CAST(:room_id AS text)
        """),job).all()
        _require(dict(claims)==roster,job,"звірте резерви героїв і власників; чужі блокування збережено")
    return set(roster.values())


def _fixed(conn, job, participants, *, cancel):
    """Prove every open stake and its exclusive reservation before settlement."""
    from app.services.battle_execution.contract import checksum
    from app.services.fixed_betting import potential_return
    from app.services.wallet import digest
    count=0
    offers=conn.execute(text("""
        SELECT * FROM public.fixed_bet_offers WHERE job_id=:job_id ORDER BY id FOR UPDATE
    """),job).mappings().all()
    for offer in offers:
        market=offer["id"]
        pending=offer["state"] in ("OPEN","CLOSED")
        tickets=conn.execute(text("""
            SELECT t.*, r.balance_delta, r.reserved_delta, x.id AS terminal_id,
                   EXISTS(SELECT FROM public.wallet_reconciliation WHERE user_id=t.account_id) AS bad_wallet
            FROM public.fixed_bet_tickets t
            LEFT JOIN public.fixed_bet_receipts r ON r.ticket_id=t.id AND r.effect='RESERVE'
            LEFT JOIN public.fixed_bet_receipts x ON x.ticket_id=t.id AND x.effect='TERMINAL'
            WHERE t.offer_id=:market ORDER BY t.account_id,t.id FOR UPDATE OF t
        """),dict(market=market)).mappings().all()
        if not pending:
            _require(all(t["state"]!="RESERVED" and t["terminal_id"] is not None for t in tickets)
                     and (not cancel or (offer["state"]=="VOID" and all(t["state"]=="REFUNDED" for t in tickets))),
                     job,f"ринок {market}: суперечливі кінцеві квитанції")
            continue
        mode = job["payload"]["initial_state"]["mode"]
        allowed = {"raid_outcome"} if mode == "raid" else {"pvp_outcome","first_knockdown"}
        version = checksum({"odds":offer["odds"],"limits":offer["limits"]})[:16]
        _require(offer["input_checksum"]==job["input_checksum"] and offer["settled_at"] is None
                 and offer["outcome"] is None and offer["market_type"] in allowed
                 and offer["odds_version"].endswith(":"+version) and offer["deadline"]==job["eligible_at"],
                 job,f"ринок {market}: невідома або змінена ставка")
        if not cancel and tickets and offer["market_type"]=="first_knockdown":
            teams = {p["combatant_id"]: p["team_id"] for p in job["payload"]["initial_state"]["participants"]}
            knockdown = conn.execute(text("""SELECT target_ids_json,primary_target_combatant_id
                FROM public.combat_v2_battle_events WHERE battle_id=:battle_id AND event_type='KNOCKDOWN'
                ORDER BY tick,seq LIMIT 1"""),job).first()
            if knockdown:
                targets = knockdown[0] or [knockdown[1]]
                _require(len(targets)==1 and teams.get(targets[0]) in ("a","b"),job,
                         f"ринок {market}: невідома ціль першого нокдауну")
        for t in tickets:
            uid,tid=t["account_id"],t["id"]
            reason=f"ринок {market}, квиток {tid}, рахунок {uid}: перевірте ставку, резерв і проводки"
            _require(t["state"]=="RESERVED" and uid not in participants and not t["bad_wallet"]
                     and t["terminal_id"] is None and t["settled_at"] is None and t["payout"] is None
                     and t["balance_delta"]==0 and t["reserved_delta"]==t["stake"]
                     and t["currency"]=="coins" and t["rounding_version"]=="floor_total_v1"
                     and t["odds_version"]==offer["odds_version"] and t["outcome"] in offer["odds"]
                     and Decimal(offer["odds"][t["outcome"]])==t["locked_odds"]
                     and potential_return(t["stake"],t["locked_odds"])==t["total_return"]
                     and t["request_fingerprint"]==checksum(dict(offer=market,outcome=t["outcome"],stake=t["stake"],
                             odds=str(t["locked_odds"].normalize()),version=t["odds_version"])),job,reason)
            _require(not conn.scalar(text("""
                SELECT (SELECT count(*)<>1 OR NOT coalesce(bool_and(user_id=:uid AND amount=:stake),false)
                        FROM public.currency_transactions WHERE type='bet_reserve' AND reference_id=:id)
                    OR EXISTS(SELECT FROM public.wallet_postings WHERE effect IN (:debit,:credit))
                    OR EXISTS(SELECT FROM public.currency_transactions WHERE reference_id=:id
                              AND type IN ('bet_refund','bet_settle'))
            """), dict(uid=uid,stake=t["stake"],debit=digest('posting',uid,'fixed_stake',tid),
                       credit=digest('posting',uid,'fixed_payout',tid),id=tid)),job,reason)
            count+=1
    return count


async def _write(conn, row, raid_outcome=None):
    """Use Arena's no-commit cancellation/settlement writer on Alembic's bind.

    AsyncSession delegates to a sync Session. Supplying its factory explicitly
    keeps every SQL call on this thread, on the one already locked connection.
    No independent async engine, session commit or bridge to an old process.
    """
    from app.database.models.combat_execution import CombatExecutionJob
    from app.services.battle_execution.store import ExecutionStore
    from app.services.fixed_betting import FixedBettingService

    def joined(**kw):
        kw.update(bind=conn, join_transaction_mode="rollback_only")
        return Session(**kw)

    transaction = conn.get_transaction()
    async with AsyncSession(sync_session_class=joined, expire_on_commit=False) as session:
        if transaction is None or session.sync_session.connection() is not conn:
            raise RuntimeError("LEGACY_TRANSACTION_MISMATCH")
        job = await session.get(CombatExecutionJob,row["job_id"],with_for_update=True,populate_existing=True)
        _require(job and job.state==row["state"],row,"стан бою змінився під час підготовки")
        if job.state in TERMINAL:
            await FixedBettingService(session).settle(job,
                refund_reason=REASON if job.state=="TECHNICAL_CANCELLED" else None,
                raid_outcome=raid_outcome)
        else:
            store=ExecutionStore(session,None)
            await store._cancel(job,await store._now(),REASON)
        await session.flush()
    if conn.get_transaction() is not transaction:
        raise RuntimeError("LEGACY_TRANSACTION_MISMATCH")


def _terminal_raid(conn, job, battle):
    """Only the bridge's committed outcome, never the current boss state."""
    links = conn.execute(text("""
        SELECT l.id, l.status, l.outcome, l.completed_at,
               EXISTS (SELECT FROM public.raid_lifecycle_transitions t
                 WHERE t.room_id=l.room_id AND t.operation='RAID_COMBAT_FINALIZED'
                   AND t.metadata->>'battle_uuid'=l.combat_battle_uuid) AS published
        FROM public.raid_combat_linkages l WHERE l.combat_battle_uuid=:battle_uuid
    """), job).mappings().all()
    from uuid import NAMESPACE_URL, uuid5
    _require(len(links)==1 and str(uuid5(NAMESPACE_URL,'raid-execution:'+links[0]['id']))==job['job_id'],
             job, "немає єдиного підтвердженого зв’язку Raid")
    link=links[0]
    if job["state"]=="TECHNICAL_CANCELLED":
        _require(battle["status"]=="cancelled" and not battle["winner_team"],job,"неузгоджене скасування Raid")
        return None
    _require(link["published"] and link["status"]=="COMPLETED" and link["completed_at"]
             and battle["status"]=="completed" and battle["winner_team"] in ("a","b")
             and link["outcome"]==("RAIDERS_VICTORY" if battle["winner_team"]=="a" else "BOSS_VICTORY"),
             job, "не підтверджено остаточний результат Raid; перевірте передачу бою")
    return "victory" if link["outcome"]=="RAIDERS_VICTORY" else "defeat"


def _remaining_pools(conn, counts):
    """Old tactical-room result and pool commits were separate, even before
    durable jobs. No match by hero, display name or generic PvP match type.
    """
    markets=conn.execute(text("""
        SELECT m.id, m.match_id, m.status AS market_state, r.id AS rid, r.status, r.team_a_ids, r.team_b_ids,
               b.job_id, s.id AS result_id, s.winner_team, s.rewards
          FROM public.betting_markets m
          LEFT JOIN public.battle_rooms r ON r.id::text=m.match_id
          LEFT JOIN public.combat_execution_room_bindings b ON b.room_id=r.id
          LEFT JOIN public.battle_results s ON s.room_id=r.id
         WHERE m.match_type='tactical_room' AND (m.status IN ('open','locked')
           OR EXISTS(SELECT FROM public.match_bets t WHERE t.market_id=m.id AND t.settled_at IS NULL))
         ORDER BY m.id
    """)).mappings().all()
    for row in markets:
        rid=row["rid"]
        def problem(detail):
            raise RuntimeError(f"LEGACY_POOL_UNVERIFIABLE market={row['id']} room={rid}: {detail}")
        if not rid or row["market_state"] not in ("open","locked"):
            problem("звірте зв’язок ринку та незакриті ставки")
        if row["status"] not in ("completed","cancelled"):
            # Ordinary waiting/planning rooms are not abandoned executions.
            if row["result_id"] is not None:
                problem("незавершена кімната вже має результат")
            continue
        if row["job_id"] is not None or conn.scalar(text(
                "SELECT EXISTS(SELECT FROM public.combat_execution_jobs WHERE room_id=:id)"), {"id":rid}):
            problem("стан ринку суперечить завданню бою")
        if row["status"]=="completed":
            if not row["result_id"] or not isinstance(row["rewards"],dict) or row["winner_team"] not in ("a","b","draw",None):
                problem("не підтверджено результат або квитанцію нагород")
            winner=row["winner_team"] or "draw"
        else:
            if row["winner_team"] is not None or row["rewards"]:
                problem("скасована кімната має переможця або виплати")
            winner=None
        members=set(row["team_a_ids"] or []) | set(row["team_b_ids"] or [])
        counts.update(reconcile_pool(conn,rid,winner=winner,participants=members))
        counts["pending_settlement"]+=1


def reconcile(conn, emit):
    """At 0060, before the original 0061 invariant. Fail atomically on doubt."""
    from app.services.control_center_prepare import ensure_quiescent
    ensure_quiescent(conn)
    inspect_history(conn)
    # 0054 temporarily sets *all* constraints immediate. A wallet transfer,
    # receipt and ticket are intentionally a single deferred transition.
    conn.exec_driver_sql("SET CONSTRAINTS ALL DEFERRED")
    counts=Counter()
    def process(job_id, *, inspect_only=False, raid=True):
        job=conn.execute(text("""
            SELECT j.*,lease_expires_at<=transaction_timestamp() AS expired
            FROM public.combat_execution_jobs j WHERE j.job_id=:id FOR UPDATE NOWAIT
        """),{"id":job_id}).mappings().one()
        try:
            battle=_identity(conn,job)
            _require((job["room_id"] is None)==raid,job,"не підтверджено тип резерву")
            users=({p.get("user_id") for p in job["payload"]["initial_state"]["participants"]} if raid
                   else _room(conn,job,battle))
            outcome=_terminal_raid(conn,job,battle) if raid and job["state"] in TERMINAL else None
            cancel=job["state"]!="COMPLETED"
            tickets=_fixed(conn,job,users,cancel=cancel)
            if inspect_only:return
            if not raid:
                pool=reconcile_pool(conn,job["room_id"],winner=None if cancel else battle["winner_team"] or "draw",
                                    participants=users)
                counts.update(pool)
            asyncio.run(_write(conn,job,outcome))
            counts["refunds" if cancel else "settled"]+=tickets
            if job["state"] in TERMINAL:
                counts["pending_settlement"]+=1
            else:
                counts["queued" if job["state"]=="QUEUED" else "interrupted"]+=1
                counts["cancelled"]+=1
                _require(conn.scalar(text("""
                    SELECT j.state='TECHNICAL_CANCELLED' AND b.status='cancelled'
                       AND b.winner_team IS NULL AND o.payload->>'state'=j.state
                       AND NOT EXISTS(SELECT FROM public.hero_activity_claims c
                           WHERE c.kind='room' AND c.operation_id=j.room_id::text)
                    FROM public.combat_execution_jobs j JOIN public.combat_v2_battles b ON b.id=j.battle_id
                    JOIN public.combat_execution_outbox o ON o.job_id=j.job_id WHERE j.job_id=:job_id
                """),job),job,"не підтверджено скасування або зняття резервів")
            _require(not conn.scalar(text("""
                SELECT EXISTS(SELECT FROM public.fixed_bet_offers o LEFT JOIN public.fixed_bet_tickets t
                  ON t.offer_id=o.id WHERE o.job_id=:job_id AND (o.state IN ('OPEN','CLOSED') OR t.state='RESERVED'))
            """),job),job,"залишилися відкриті ставки")
        except Exception as exc:
            if isinstance(exc,RuntimeError) and str(exc).startswith("LEGACY_"):
                raise
            code = getattr(getattr(exc, "orig", None), "pgcode", None) or getattr(exc, "code", None)
            raise RuntimeError(f"LEGACY_EXECUTION_FAILED job={job_id} room={job['room_id']}: "
                               f"{type(exc).__name__} {code or ''}; перевірте резерви, склад і квитанції") from exc

    raids=reconcile_raids(conn,cancel_job=process)
    counts["raids"]=raids["cancelled"]
    # Include previously *terminal* rooms only for unresolved financial records.
    # Completed rewards, event bytes and already closed markets are never replayed.
    pending=conn.execute(text(f"""
        SELECT j.job_id,j.room_id,j.state FROM public.combat_execution_jobs j
        WHERE ({LEGACY}) OR (j.state IN ('COMPLETED','TECHNICAL_CANCELLED') AND (
           EXISTS(SELECT FROM public.fixed_bet_offers o LEFT JOIN public.fixed_bet_tickets t ON t.offer_id=o.id
                  WHERE o.job_id=j.job_id AND (o.state IN ('OPEN','CLOSED') OR t.state='RESERVED'))
           OR EXISTS(SELECT FROM public.betting_markets m WHERE m.match_type='tactical_room'
                     AND m.match_id=j.room_id::text AND m.status IN ('open','locked'))))
        ORDER BY j.job_id FOR UPDATE OF j NOWAIT
    """)).mappings().all()
    for job in pending:
        _require(job["room_id"] is not None or job["state"] in TERMINAL, job,
                 "немає підтвердженого зв’язку з кімнатою або Raid")
        process(job["job_id"],raid=job["room_id"] is None)
    _remaining_pools(conn,counts)
    # Flush deferred checks now, while errors can still abort the entire upgrade.
    conn.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    conn.exec_driver_sql("SET CONSTRAINTS ALL DEFERRED")
    for view,field in (("wallet_reconciliation","user_id"),("hero_activity_reconciliation","hero_id")):
        bad=conn.scalar(text(f"SELECT {field} FROM public.{view} LIMIT 1"))
        if bad is not None:
            raise RuntimeError(f"LEGACY_RECONCILIATION_FAILED {view} {field}={bad}")
    emit(dict(counts))
