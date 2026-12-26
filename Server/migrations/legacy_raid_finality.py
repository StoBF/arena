"""One-time, PostgreSQL 0060 -> 0061 reconciliation of unexecutable Raid locks.

Called under the migration writer lock, in the caller's transaction. No ORM,
current loadout, synthetic result, settlement or commit. Keep completed
packages (including pending reward delivery) out of cancellation entirely.
"""
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text


def _identity(key):
    return str(uuid5(NAMESPACE_URL, key))


def reconcile_raids(connection, *, inspect_only=False, cancel_job=None):
    """Cancel only frozen, still-reserved challenges without physical authority."""
    counts = dict(cancelled=0, job_ids=[], heroes_released=0, tickets_released=0,
                  precombat=0, interrupted=0)
    candidates = connection.execute(text("""
        SELECT s.room_id,s.snapshot_json,s.snapshot_checksum,s.snapshot_version,
               r.state,r.state_version,r.room_category,r.incarnation_id,r.queue_status,
               r.is_active_challenge,i.state AS boss_state,i.current_challenge_room_id,
               i.scheduler_lease_expires_at > clock_timestamp() AS scheduled
        FROM public.raid_room_lock_snapshots s JOIN public.raid_canonical_rooms r ON r.id=s.room_id
        JOIN public.raid_boss_incarnations i ON i.id=r.incarnation_id
        WHERE (s.physical_sources IS NULL OR s.physical_sources IN ('null'::jsonb,'[]'::jsonb))
          AND EXISTS (SELECT FROM public.hero_activity_claims c
                      WHERE c.kind='raid' AND c.operation_id=s.room_id)
        ORDER BY s.room_id
    """)).mappings().all()
    for room in candidates:
        _reconcile_room(connection, room, counts, inspect_only, cancel_job)
    return counts


def _reconcile_room(conn, room, counts, inspect_only, cancel_job):
    rid = room["room_id"]
    params = dict(room=rid, boss=room["incarnation_id"], version=room["state_version"],
                  state=room["state"], reason="LEGACY_RAID_AUTHORITY_MISSING")

    def query(statement):
        return conn.execute(text(statement), params)

    def require(ok, reason):
        if not ok:
            raise RuntimeError(f"LEGACY_RAID_UNVERIFIED room={rid} linkage={params.get('link') or '-'} "
                               f"job={params.get('job') or '-'}: {reason}")

    require(room["state"] in ("LOCKED", "READY_COUNTDOWN", "STARTING") and
            room["is_active_challenge"] and room["queue_status"] == "ACTIVE_CHALLENGER" and
            room["boss_state"] == "CHALLENGED" and room["current_challenge_room_id"] in (None, rid),
            "перевірте стан кімнати, активний виклик і власника боса: " + room["state"])
    frozen = room["snapshot_json"]
    require(isinstance(frozen, dict) and room["snapshot_version"] == 1 and
            frozen.get("room_id") == rid and frozen.get("incarnation_id") == params["boss"] and
            frozen.get("snapshot_version", 1) == 1 and isinstance(frozen.get("participants"), list),
            "невідомий формат зафіксованого складу")
    payload = dict(frozen)
    embedded = payload.pop("snapshot_checksum", room["snapshot_checksum"])
    checksum = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    require(checksum == embedded == room["snapshot_checksum"], "контрольна сума складу не збігається")

    # The 0059 claim was reconstructed from a reservation. Independently
    # corroborate it against the immutable lock and recorded participant.
    roster = query("""
        SELECT r.id,r.hero_id,r.user_id,p.id AS member,h.owner_epoch,
               r.expected_hero_ownership_version AS reservation_epoch,
               p.expected_hero_ownership_version AS participant_epoch
        FROM public.raid_hero_reservations r
        JOIN public.raid_room_participants p ON (p.room_id,p.reservation_id,p.user_id,p.hero_id) =
                                         (r.room_id,r.id,r.user_id,r.hero_id)
        JOIN public.heroes h ON h.id=r.hero_id AND h.owner_id=r.user_id
        JOIN public.hero_activity_claims c ON (c.hero_id,c.owner_id,c.owner_epoch,c.operation_id) =
                                       (r.hero_id,r.user_id,h.owner_epoch,r.room_id) AND c.kind='raid'
        WHERE r.room_id=:room AND r.state IN ('LOCKED','READY_COUNTDOWN','STARTING','RUNNING')
          AND r.released_at IS NULL AND r.consumed_at IS NULL AND r.terminal_at IS NULL
          AND p.participant_state IN ('ACTIVE','DISCONNECTED')
    """).mappings().all()
    count = len(roster)
    require(1 <= count <= 5 and count == len(frozen["participants"]) ==
            query("SELECT count(*) FROM public.raid_hero_reservations WHERE room_id=:room AND state<>'RELEASED'").scalar_one()
            == query("SELECT count(*) FROM public.hero_activity_claims WHERE kind='raid' AND operation_id=:room").scalar_one()
            == query("SELECT count(*) FROM public.raid_room_participants WHERE room_id=:room AND participant_state NOT IN ('LEFT','REMOVED')").scalar_one(),
            "склад, власники або резерви героїв не узгоджені")
    for actor in roster:
        matches = [p for p in frozen["participants"] if isinstance(p, dict) and
                   (p.get("id"), p.get("hero_id"), p.get("user_id")) ==
                   (actor["member"], actor["hero_id"], actor["user_id"])]
        require(len(matches) == 1 and all(epoch in (None, actor["owner_epoch"]) for epoch in
                (matches[0].get("owner_epoch"), actor["reservation_epoch"], actor["participant_epoch"])),
                f"не підтверджено власника героя {actor['hero_id']}")

    link = query("SELECT * FROM public.raid_combat_linkages WHERE room_id=:room").mappings().one_or_none()
    params["link"] = link["id"] if link else None
    require(bool(link) == (room["state"] == "STARTING"), "відсутній або суперечливий запис передачі бою")
    require(not room["scheduled"] and not query("""
        SELECT EXISTS(SELECT FROM public.raid_lifecycle_leases
          WHERE (subject_id IN (:room,:link,:boss) OR lease_key='raid-combat-bridge:' || :link)
            AND (status='QUARANTINED' OR (status='CLAIMED' AND lease_expires_at>clock_timestamp())))
    """).scalar_one(), "перевірте активну або ізольовану оренду працівника Raid")
    require(not query("""
        SELECT EXISTS(SELECT FROM public.raid_reward_settlements WHERE room_id=:room OR combat_linkage_id=:link)
            OR EXISTS(SELECT FROM public.raid_contribution_snapshots WHERE room_id=:room OR combat_linkage_id=:link)
            OR EXISTS(SELECT FROM public.raid_lifecycle_transitions WHERE room_id=:room AND operation='RAID_COMBAT_FINALIZED')
    """).scalar_one(), "виявлено результат або розрахунок винагород; перевірте журнал Raid")

    job = None
    if link:
        require(link["status"] in ("PENDING", "FAILED_RETRYABLE", "IN_PROGRESS") and
                not any(link[k] is not None for k in ("outcome", "completed_at", "replay_manifest_id")),
                "конфлікт стану або результату передачі бою")
        # Either deterministic identity may survive a lost acknowledgement.
        params.update(job=_identity("raid-execution:" + link["id"]),
                      battle=_identity(f"raid-combat-v2:{link['id']}:{checksum}"))
        require(link["combat_battle_uuid"] in (None, params["battle"]), "чужий ідентифікатор бою")
        jobs = query("""SELECT job_id,state,room_id,battle_uuid,battle_id,payload->'initial_state'->'participants' AS actors
            FROM public.combat_execution_jobs WHERE job_id=:job OR battle_uuid=:battle""").mappings().all()
        require(len(jobs) <= 1, "кілька завдань для одного бою")
        if jobs:
            job = jobs[0]
            actors = job["actors"]
            require(job["job_id"] == params["job"] and job["battle_uuid"] == params["battle"]
                    and job["room_id"] is None and job["state"] not in ("COMPLETED","RESULT_READY")
                    and isinstance(actors, list) and all(isinstance(a, dict) for a in actors)
                    and sorted((str(a.get("hero_id")), str(a.get("user_id"))) for a in actors if a.get("team_id") == "a")
                    == sorted((str(a["hero_id"]), str(a["user_id"])) for a in roster),
                    "звірте завдання, зафіксований склад і наявність результату")
            if job["state"] == "TECHNICAL_CANCELLED":
                params["battle_id"] = job["battle_id"]
                require(query("""SELECT EXISTS(SELECT FROM public.combat_v2_battles
                    WHERE id=:battle_id AND battle_uuid=:battle AND status='cancelled' AND winner_team IS NULL)""").scalar_one(),
                    "не підтверджено технічне скасування бою")
        else:
            # The lifecycle sweeper permits an expired claim to recover only
            # before any battle identity was made durable.
            if link["status"] == "IN_PROGRESS":
                require(query("""SELECT EXISTS(SELECT FROM public.raid_lifecycle_leases
                    WHERE lease_key='raid-combat-bridge:' || :link AND subject_type='combat_bridge'
                    AND subject_id=:link AND status='CLAIMED' AND lease_expires_at<=clock_timestamp())""").scalar_one(),
                    "немає підтвердження завершення оренди виконавця Raid")
            require(not link["combat_battle_uuid"] and not
                    query("SELECT EXISTS(SELECT FROM public.combat_v2_battles WHERE battle_uuid=:battle)").scalar_one(),
                    "передача бою незавершена; перевірте виконавця і збережені події")

    tickets = query("""
        SELECT t.user_id,t.state,t.reservation_id,h.owner_user_id,t.consumed_at,t.released_at
        FROM public.raid_ticket_reservations t LEFT JOIN public.raid_tickets h ON h.id=t.ticket_id
        WHERE t.room_id=:room AND t.state<>'RELEASED'
    """).mappings().all()
    required = {a["user_id"] for a in roster} if room["room_category"] in ("THREE_CLAN","APEX") else set()
    require(len(tickets) == len(required) and {t["user_id"] for t in tickets} == required and
            all(t["user_id"] == t["owner_user_id"] and t["released_at"] is None
                and any(t["reservation_id"] == a["id"] and t["user_id"] == a["user_id"] for a in roster)
                and ((t["state"] == "RESERVED" and t["consumed_at"] is None)
                     or (job and t["state"] == "CONSUMED" and t["consumed_at"] is not None))
                for t in tickets), "не підтверджено право на повернення квитків")

    if job and job["state"] != "TECHNICAL_CANCELLED":
        require(cancel_job is not None, "немає механізму технічного скасування")
        cancel_job(job["job_id"], inspect_only=inspect_only)
        counts["job_ids"].append(job["job_id"])
    counts["cancelled"] += 1
    counts["interrupted" if job else "precombat"] += 1
    counts["heroes_released"] += count
    counts["tickets_released"] += len(tickets)
    if inspect_only:
        return

    # Operator cancellation before combat; the bridge's terminal technical
    # failure policy after handoff (including release of consumed ticket holds).
    terminal = "FAILED_TERMINAL" if job else "CANCELLED"
    params.update(terminal=terminal, queue="NONE" if job else "CANCELLED",
                  outcome="TECHNICAL_FAILURE" if job else "CANCELLED",
                  key="migration:0061:raid:" + rid)
    if link:
        query("""UPDATE public.raid_lifecycle_leases SET status='FAILED', released_at=clock_timestamp(),
            last_error_code=:reason WHERE lease_key='raid-combat-bridge:' || :link
            AND subject_type='combat_bridge' AND subject_id=:link
            AND status='CLAIMED' AND lease_expires_at<=clock_timestamp()""")
        query("""UPDATE public.raid_combat_linkages SET status='FAILED_TERMINAL', outcome=:outcome,
            last_error_code=:reason, completed_at=clock_timestamp() WHERE id=:link""")
    released = query("""UPDATE public.raid_hero_reservations SET state='RELEASED', released_at=clock_timestamp(),
        terminal_at=clock_timestamp(),release_reason=:reason WHERE room_id=:room
        AND state IN ('LOCKED','READY_COUNTDOWN','STARTING','RUNNING')""")
    require(released.rowcount == count and not query("SELECT EXISTS(SELECT FROM public.hero_activity_claims "
            "WHERE kind='raid' AND operation_id=:room)").scalar_one(), "не знято точні блокування героїв")
    returned = query("""UPDATE public.raid_ticket_reservations SET state='RELEASED',released_at=clock_timestamp(),
        release_reason=:reason WHERE room_id=:room AND state IN ('RESERVED','CONSUMED')""")
    require(returned.rowcount == len(tickets), "змінилися резерви квитків")
    changed = query("""UPDATE public.raid_canonical_rooms SET state=:terminal,queue_status=:queue,is_active_challenge=false,
        state_version=state_version+1,updated_at=clock_timestamp(),cancellation_reason=:reason
        WHERE id=:room AND state_version=:version""")
    reset = query("""UPDATE public.raid_boss_incarnations SET current_challenge_room_id=NULL,state='ALIVE',
        state_version=state_version+1 WHERE id=:boss AND state='CHALLENGED'""")
    require(changed.rowcount == reset.rowcount == 1, "змінився власник активного виклику")
    params["id"] = _identity(params["key"])
    query("""INSERT INTO public.raid_lifecycle_transitions
        (id,room_id,actor_type,operation,from_state,to_state,expected_state_version,new_state_version,operation_key,metadata)
        VALUES (:id,:room,'MIGRATION','ROOM_CANCEL',:state,:terminal,:version,:version+1,:key,
                jsonb_build_object('reason',CAST(:reason AS text)))""")
