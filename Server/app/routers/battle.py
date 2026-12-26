from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, condecimal
from sqlalchemy import select, update
from sqlalchemy.orm import noload
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional

from app.database.models.battle import BattleBet, BattleQueueEntry
from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.hero import Hero
from app.database.models.user import User
from app.services.combat import CombatService
from app.database.session import get_session
from app.auth import get_current_user_info
from app.services.hero import HeroService
from app.services.hero_operational_state import validate_hero_for_combat_engagement
from app.services.battle_queue_matchmaking import try_match_battle_queue
from app.services.tactical_room_realtime import emit_planning_session_started

router = APIRouter(prefix="/battle", tags=["Battle"])

@router.post("/duel", summary="Start a duel between two heroes")
async def duel(
    hero_id: int,
    enemy_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    hero = await HeroService(db).get_hero(hero_id)
    enemy = await HeroService(db).get_hero(enemy_id)
    if not hero or hero.owner_id != current_user["user_id"]:
        raise HTTPException(404, "Your hero not found")
    await validate_hero_for_combat_engagement(db, hero)
    if not enemy:
        raise HTTPException(404, "Enemy hero not found")
    await validate_hero_for_combat_engagement(db, enemy)
    result = await CombatService(db).simulate_duel(hero, enemy)
    return {
        "winner": result.winner,
        "log": result.log,
        "rewards": result.rewards,
        "team_a_remaining": result.team_a_remaining,
        "team_b_remaining": result.team_b_remaining
    }

@router.post("/team", summary="Start a team battle")
async def team_battle(
    hero_ids: List[int],
    enemy_ids: List[int],
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    heroes = [await HeroService(db).get_hero(hid) for hid in hero_ids]
    enemies = [await HeroService(db).get_hero(eid) for eid in enemy_ids]
    for h in heroes:
        if not h or h.owner_id != current_user["user_id"]:
            raise HTTPException(404, "Your hero not found")
        await validate_hero_for_combat_engagement(db, h)
    for e in enemies:
        if not e:
            raise HTTPException(404, "Enemy hero not found")
        await validate_hero_for_combat_engagement(db, e)
    result = await CombatService(db).simulate_team_battle(heroes, enemies)
    return {
        "winner": result.winner,
        "log": result.log,
        "rewards": result.rewards,
        "team_a_remaining": result.team_a_remaining,
        "team_b_remaining": result.team_b_remaining
    }

@router.post("/raid", summary="Start a raid battle")
async def raid(
    hero_ids: List[int],
    boss_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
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

class BetIn(BaseModel):
    hero_id: int
    amount: condecimal(gt=0, max_digits=12, decimal_places=2)

@router.post("/queue/submit")
async def submit_queue(
    data: SubmitIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    user_id = current_user["user_id"]

    tx = db.begin_nested() if db.in_transaction() else db.begin()
    matched_room_id: Optional[int] = None
    try:
        async with tx:
            hero_result = await db.execute(
                select(Hero)
                .where(Hero.id == data.hero_id, Hero.owner_id == user_id)
                .options(noload(Hero.stats))
                .with_for_update()
            )
            hero = hero_result.scalars().first()
            if not hero:
                raise HTTPException(status_code=404, detail="Hero not found")
            await validate_hero_for_combat_engagement(db, hero)

            queue_entry = BattleQueueEntry(hero_id=data.hero_id, player_id=user_id)
            db.add(queue_entry)
            await db.flush()

            payload = {
                "status": "ok",
                "queue_id": queue_entry.id,
                "hero_id": queue_entry.hero_id,
                "player_id": queue_entry.player_id,
            }
            matched_room_id = await try_match_battle_queue(db)
            if matched_room_id is not None:
                payload["matched_room_id"] = matched_room_id
                # Defer importing router helper to avoid circular imports at module load.
                from app.routers.battle_room import schedule_planning_deadline

                schedule_planning_deadline(matched_room_id)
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
    bettor_id = current_user["user_id"]
    amount = Decimal(data.amount)

    tx = db.begin_nested() if db.in_transaction() else db.begin()
    try:
        async with tx:
            queued_result = await db.execute(
                select(BattleQueueEntry).where(BattleQueueEntry.hero_id == data.hero_id)
            )
            queued_hero = queued_result.scalars().first()
            if not queued_hero:
                raise HTTPException(status_code=400, detail="Hero is not in battle queue")

            lock_user_result = await db.execute(
                select(User).where(User.id == bettor_id).with_for_update()
            )
            if not lock_user_result.scalars().first():
                raise HTTPException(status_code=404, detail="User not found")

            reserve_update = await db.execute(
                update(User)
                .where(
                    User.id == bettor_id,
                    (User.balance - User.reserved) >= amount,
                )
                .values(reserved=User.reserved + amount)
            )
            if reserve_update.rowcount != 1:
                raise HTTPException(status_code=400, detail="Insufficient funds")

            db.add(
                BattleBet(
                    bettor_id=bettor_id,
                    hero_id=data.hero_id,
                    amount=amount,
                )
            )
            db.add(
                CurrencyTransaction(
                    user_id=bettor_id,
                    amount=amount,
                    type="battle_bet_reserved",
                    reference_id=data.hero_id,
                )
            )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bet already placed")

    return {
        "status": "ok",
        "hero_id": data.hero_id,
        "amount": str(amount),
    }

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
