
import math

from fastapi import APIRouter, Depends, HTTPException, status, Request, Path
from pydantic import BaseModel, Field, condecimal
from sqlalchemy import func, select
from sqlalchemy.orm import noload
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional

from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoomMode
from app.services.arena_approach import ArenaApproach, STANCE, require_supported, save_ticket_order
from app.core.time import utcnow_naive
from app.database.models.game_systems import HealStatus, HeroHealOrder
from app.database.models.hero import Hero, HeroActivityClaim, HeroCondition, HeroSkill, HeroStats
from app.services.combat import CombatService, reject_unverified_battle
from app.database.session import get_session
from app.auth import get_current_user_info
from app.services.hero import HeroService
from app.services.hero_operational_state import validate_hero_for_combat_engagement
from app.services.hero_activity import require_owner_epoch
from app.services.battle_queue_matchmaking import try_match_battle_queue
from app.services.tactical_room_realtime import emit_planning_session_started
from app.services.raid_gate import require_legacy_write_enabled

router = APIRouter(prefix="/battle", tags=["Battle"])

@router.post("/duel", summary="Retired: use a confirmed tactical room (410)")
async def duel(
    hero_id: int,
    enemy_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    reject_unverified_battle()

@router.post("/team", summary="Retired: use a confirmed team roster (410)")
async def team_battle(
    hero_ids: List[int],
    enemy_ids: List[int],
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    reject_unverified_battle()

@router.post("/raid", summary="Start a raid battle")
async def raid(
    hero_ids: List[int],
    boss_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    require_legacy_write_enabled()
    heroes = [await HeroService(db).get_hero(hid) for hid in hero_ids]
    boss = await HeroService(db).get_hero(boss_id)
    for h in heroes:
        if not h or h.owner_id != current_user["user_id"]:
            raise HTTPException(404, "Your hero not found")
        await validate_hero_for_combat_engagement(db, h)
    if not boss:
        raise HTTPException(404, "Boss not found")
    if boss.is_dead:
        raise HTTPException(400, f"Boss is dead since {boss.dead_at}")
    result = await CombatService(db).simulate_raid(heroes, boss)
    return {
        "winner": result.winner,
        "log": result.log,
        "rewards": result.rewards,
        "team_a_remaining": result.team_a_remaining,
        "team_b_remaining": result.team_b_remaining
    } 
class SubmitIn(BaseModel):
    hero_id: int
    arena_approach: ArenaApproach | None = None
    expected_owner_epoch: int | None = Field(None, strict=True, ge=1)
    operation_key: str | None = Field(None, min_length=1, max_length=128)


class CancelQueueIn(BaseModel):
    queue_id: int | None = Field(None, strict=True, ge=1)

class BetIn(BaseModel):
    hero_id: int
    amount: condecimal(gt=0, max_digits=12, decimal_places=2)

async def _arena_roster(db: AsyncSession, user_id: int) -> list[dict]:
    """Two projections, no ORM graph or biography per hero.

    The exclusive activity projection is maintained transactionally by the
    queue, room, raid and other domain writers. This is a read hint only:
    every admission still locks and revalidates the hero and ownership epoch.
    """
    from app.services import hero_hp
    hp_columns = hero_hp.columns()
    # The last treatment decides: the hero stays busy until every part is done.
    healed_at = select(func.max(HeroHealOrder.completes_at)).where(
        HeroHealOrder.hero_id == Hero.id, HeroHealOrder.status == HealStatus.in_progress).scalar_subquery()
    now = utcnow_naive()
    rows = (await db.execute(select(
        Hero.id, Hero.owner_id, Hero.owner_epoch, Hero.name, Hero.primary_role,
        Hero.hero_generation_level, Hero.current_hp, Hero.condition, Hero.is_dead,
        Hero.is_permadead, Hero.is_on_auction, Hero.is_deleted, *hp_columns,
        HeroActivityClaim.kind.label("activity"), HeroActivityClaim.operation_id,
        HeroStats.health, HeroStats.stamina, HeroStats.defense, HeroStats.vision,
        HeroStats.speed, HeroStats.agility, HeroStats.willpower, HeroStats.luck,
        healed_at.label("healed_at"),
    ).select_from(Hero).outerjoin(HeroStats, HeroStats.hero_id == Hero.id)
      .outerjoin(HeroActivityClaim, HeroActivityClaim.hero_id == Hero.id)
      .where(Hero.owner_id == user_id, Hero.is_deleted.is_(False)).order_by(Hero.id))).mappings()
    roster = {}
    for row in rows:
        hero = dict(row)
        recovery = hero_hp.row_view(hero)
        for column in hp_columns:
            del hero[column.key]
        if recovery is not None:
            hero.update(current_hp=recovery["current_hp"], hp_recovery=recovery)
        operation = hero.pop("operation_id")
        hero["activity_room_id"] = (int(operation) if hero["activity"] == "room"
                                    and operation and operation.isdecimal() else None)
        healed = hero.pop("healed_at")
        hero["healing_remaining_sec"] = (None if healed is None
                                         else max(0, math.ceil((healed - now).total_seconds())))
        hero["available_for_gameplay"] = not (
            hero["is_dead"] or hero["is_permadead"] or hero["is_on_auction"]
            or hero["condition"] == HeroCondition.DEAD or hero["activity"] is not None)
        hero["stats"] = {name: hero.pop(name) for name in (
            "health", "stamina", "defense", "vision", "speed", "agility", "willpower", "luck")}
        hero["skills"] = []
        roster[hero["id"]] = hero
    if roster:
        skills = await db.execute(select(
            HeroSkill.hero_id, HeroSkill.skill_code, HeroSkill.power_value,
            HeroSkill.cooldown_value, HeroSkill.stamina_cost_value,
        ).join(Hero, Hero.id == HeroSkill.hero_id)
          .where(Hero.owner_id == user_id, Hero.id.in_(roster.keys()))
          .order_by(HeroSkill.hero_id, HeroSkill.slot_index))
        for skill in skills.mappings():
            roster[skill["hero_id"]]["skills"].append(dict(skill))
    return list(roster.values())


@router.get("/arena-options")
async def arena_options(request: Request, _user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    from app.services.arena_policy import is_selected
    from app.services.battle_execution.planning import policy_from_request
    enabled = is_selected() and policy_from_request(request, BattleRoomMode.one_v_one).enabled
    return {"enabled": enabled, "approaches": list(STANCE) if enabled else [], "default": "pressure",
            "queue_mode": BattleRoomMode.one_v_one.value, "queue_operation_supported": True,
            "roster": await _arena_roster(db, int(_user["user_id"]))}


@router.get("/queue/operation/{operation_key}", summary="Recover this actor's queue ticket after a lost response")
async def get_queue_operation(operation_key: str = Path(min_length=1, max_length=128),
                              db: AsyncSession = Depends(get_session),
                              current_user=Depends(get_current_user_info)):
    from app.services.battle_queue_matchmaking import queue_operation
    return await queue_operation(db, int(current_user["user_id"]), operation_key)


@router.post("/queue/submit")
async def submit_queue(
    data: SubmitIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    request: Request = None,
):
    user_id = current_user["user_id"]
    from app.services.battle_execution.planning import policy_from_request, wakeup_after_commit
    execution_policy = policy_from_request(request, BattleRoomMode.one_v_one)

    tx = db.begin_nested() if db.in_transaction() else db.begin()
    matched_room_id: Optional[int] = None
    try:
        async with tx:
            receipt = None
            if data.operation_key is not None:
                from app.services.wallet import Wallet
                journal = Wallet(db)
                await journal.serialize_command(user_id, "queue:submit", data.operation_key)
                # Preserve the exact old command fingerprint for old clients.
                terms = (data.hero_id, data.expected_owner_epoch)
                if data.arena_approach is not None:
                    terms += (data.arena_approach,)
                prior, receipt = await journal.receipt(
                    user_id, "hero_activity", "queue_submit", data.operation_key,
                    *terms)
                if prior is not None:
                    return prior
            require_supported(data.arena_approach, execution_policy.enabled)
            if execution_policy.enabled:
                # Queue admission and cancellation must not invert the old
                # per-queue lock and per-hero lock during matchmaking.
                from app.services.battle_queue_matchmaking import lock_battle_queue
                await lock_battle_queue(db)
            hero_result = await db.execute(
                select(Hero)
                .where(Hero.id == data.hero_id, Hero.owner_id == user_id)
                .options(noload(Hero.stats))
                .with_for_update(of=Hero).execution_options(populate_existing=True)
            )
            hero = hero_result.scalars().first()
            if not hero:
                raise HTTPException(status_code=404, detail="Hero not found")
            require_owner_epoch(hero, data.expected_owner_epoch)
            await validate_hero_for_combat_engagement(db, hero)

            queue_entry = BattleQueueEntry(hero_id=data.hero_id, player_id=user_id)
            db.add(queue_entry)
            await db.flush()
            await save_ticket_order(db, queue_entry, data.arena_approach)

            payload = {
                "status": "ok",
                "queue_id": queue_entry.id,
                "hero_id": queue_entry.hero_id,
                "player_id": queue_entry.player_id,
            }
            if data.arena_approach is not None:
                payload["arena_approach"] = data.arena_approach
            matched_room_id = await try_match_battle_queue(db, execution_policy=execution_policy) if execution_policy.enabled else await try_match_battle_queue(db)
            if matched_room_id is not None:
                # If an older pair was ahead of us, this ticket remains
                # waiting; never attach the other pair's room to our receipt.
                if await db.scalar(select(BattleQueueEntry.id).where(BattleQueueEntry.id == payload["queue_id"])) is None:
                    payload["matched_room_id"] = matched_room_id
                # Defer importing router helper to avoid circular imports at module load.
                from app.routers.battle_room import schedule_planning_deadline

                if not execution_policy.enabled:
                    schedule_planning_deadline(matched_room_id)
            if receipt is not None:
                await journal.save(receipt, payload)
        if execution_policy.enabled:
            # Authentication may already have begun the outer transaction.
            # A nested savepoint alone does not publish a durable queue/room.
            await db.commit()
            wakeup_after_commit(request)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Hero already queued or player already has queued hero"
        )
    # After transaction commits, WS subscribers and a fresh session can see the room row.
    if matched_room_id is not None:
        await emit_planning_session_started(matched_room_id)
    return payload

@router.get("/queue")
async def get_queue(
    db: AsyncSession = Depends(get_session),
    _current_user=Depends(get_current_user_info),
):
    queue_result = await db.execute(
        select(BattleQueueEntry).order_by(BattleQueueEntry.created_at.asc(), BattleQueueEntry.id.asc())
    )
    queue_entries = queue_result.scalars().all()
    return [
        {
            "id": entry.id,
            "hero_id": entry.hero_id,
            "player_id": entry.player_id,
            "created_at": entry.created_at,
        }
        for entry in queue_entries
    ]

@router.post("/queue/cancel")
async def cancel_queue(
    request: Request,
    data: CancelQueueIn | None = None,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    from app.services.battle_execution.planning import policy_from_request
    from app.services.battle_queue_matchmaking import cancel_owned_queue

    if not policy_from_request(request).enabled:
        raise HTTPException(503, detail={"code": "EXECUTION_DISABLED"})
    if data is None or data.queue_id is None:
        raise HTTPException(409, detail={"code": "QUEUE_ID_REQUIRED"})
    # A queue ID is immutable. A delayed cancellation can never release a
    # later entry for this account, even after an A -> B -> A transfer.
    from app.services.wallet import Wallet
    actor = int(current_user["user_id"])
    journal = Wallet(db)
    key = str(data.queue_id)
    await journal.serialize_command(actor, "queue:cancel", key)
    prior, receipt = await journal.receipt(actor, "hero_activity", "queue_cancel", key, data.queue_id)
    if prior is not None:
        return prior
    count = await cancel_owned_queue(db, actor, data.queue_id)
    result = {"status": "cancelled" if count else "not_queued", "cancelled_count": count}
    if count:
        await journal.save(receipt, result)
    await db.commit()
    # A match that committed first remains a room; callers reconcile their
    # supported pending-for-me view rather than interpreting this as a leave.
    return result


@router.get("/hero/{hero_id}")
async def get_hero_stats(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    hero_result = await db.execute(select(Hero).where(Hero.id == hero_id, Hero.owner_id == current_user["user_id"]))
    hero = hero_result.scalars().first()
    if not hero:
        raise HTTPException(404, "Hero not found")
    stats = hero.stats
    return {
        "hero_id": hero.id,
        "attack": stats.stamina if stats else 0,
        "defense": stats.defense if stats else 0,
        "health": stats.health if stats else 0,
    }

@router.post("/bet")
async def post_bet(
    data: BetIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    # Legacy queue-hero betting. Canonical betting is now /betting/markets/* with match_type=tactical_room.
    # Keep the route path for backward compatibility but disable it to avoid split-brain economy handling.
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Legacy battle queue betting removed. Use /betting/markets/* (tactical_room) instead.",
    )

@router.get("/predict")
async def predict(
    db: AsyncSession = Depends(get_session),
    _current_user=Depends(get_current_user_info),
):
    # Legacy queue-based prediction. Canonical prediction is implied odds from /betting/markets/by-match/tactical_room/{room_id}.
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Legacy queue prediction removed. Use /betting/markets/by-match/tactical_room/{room_id} instead.",
    )
    queue_result = await db.execute(
        select(BattleQueueEntry).order_by(BattleQueueEntry.created_at.asc(), BattleQueueEntry.id.asc()).limit(2)
    )
    queue = queue_result.scalars().all()
    if len(queue) < 2:
        raise HTTPException(400, "not enough heroes")
    heroes_result = await db.execute(select(Hero).where(Hero.id.in_([queue[0].hero_id, queue[1].hero_id])))
    heroes = {hero.id: hero for hero in heroes_result.scalars().all()}
    h1 = heroes.get(queue[0].hero_id)
    h2 = heroes.get(queue[1].hero_id)
    if not h1 or not h2:
        raise HTTPException(400, "hero stats unavailable")
    s1 = h1.stats
    s2 = h2.stats
    score1 = (s1.stamina + s1.defense + s1.health) if s1 else 100
    score2 = (s2.stamina + s2.defense + s2.health) if s2 else 100
    winner = queue[0].hero_id if score1 >= score2 else queue[1].hero_id
    chance = score1/float(score1+score2)
    return {"winner_id": winner, "chance": chance}
