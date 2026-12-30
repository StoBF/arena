"""HP kept after PvP and raids, returned by server time or bought back.

HERO_HP_PERSISTENCE_ENABLED is the only switch. While it is off nothing here
reads or writes a hero, so battles, bets, raids and the medical centre keep
their previous behaviour and no hero can be stuck with a partial value.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select, update

from app.core.config import settings
from app.core.game_config import cfg
from app.database.models.hero import Hero
from app.domain import hero_hp
from app.domain.management_health import PRIMARY, ManagementHealthError, health_reference

NOT_FULL = "HERO_HP_NOT_FULL"


def enabled() -> bool:
    return bool(settings.HERO_HP_PERSISTENCE_ENABLED)


def columns() -> tuple:
    """What a flat list query must select besides the ordinary hero columns."""
    return (Hero.battle_hp_ppm, Hero.hp_marked_at, Hero.max_hp_override) if enabled() else ()


def rules() -> hero_hp.HpRules:
    values = cfg.hero_hp
    return hero_hp.HpRules(values.full_recovery_seconds, values.full_restore_gold,
                           round(values.min_after_battle_pct * hero_hp.FULL))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def is_full(hero, now=None) -> bool:
    return hero_hp.current_share(hero, now or utc_now(), rules()) >= hero_hp.FULL


def view(hero, maximum: int, now=None) -> dict | None:
    """What a player sees before a battle and in the medical centre."""
    if not enabled():
        return None
    ppm = hero_hp.current_share(hero, now or utc_now(), rules())
    if ppm <= 0:
        return dict(current_hp=0, max_hp=maximum, percent=0, full=False,
                    seconds_to_full=None, restore_gold=None)
    return dict(current_hp=hero_hp.points(ppm, maximum), max_hp=maximum,
                percent=ppm * 100 // hero_hp.FULL, full=ppm >= hero_hp.FULL,
                seconds_to_full=hero_hp.seconds_to_full(ppm, rules()),
                restore_gold=hero_hp.restore_price(ppm, rules()))


def hero_view(hero, now=None) -> dict | None:
    if not enabled():
        return None
    try:
        maximum = health_reference(hero).max_hp
    except ManagementHealthError:
        return None
    return view(hero, maximum, now)


def row_view(row, now=None) -> dict | None:
    """hero_view for a flat row that also carries the innate stats."""
    if not enabled():
        return None
    return hero_view(SimpleNamespace(**{**{key: None for key in PRIMARY}, **row}, stats=row), now)


def frozen_view(combatant: dict) -> dict | None:
    """HP already fixed for a battle; later recovery does not change it."""
    if not enabled():
        return None
    maximum = int(combatant["max_hp"])
    start = int(combatant["starting_hp"])
    return dict(current_hp=start, max_hp=maximum, percent=start * 100 // maximum, full=start >= maximum,
                seconds_to_full=None, restore_gold=None)


# ── Battle start ─────────────────────────────────────────────────────────

def starting_points(hero, maximum: int, now=None) -> int:
    return hero_hp.points(hero_hp.current_share(hero, now or utc_now(), rules()), maximum)


def at_battle_start(snapshot, hero, now=None):
    """The same frozen snapshot, entering with the hero's present HP share."""
    if not enabled():
        return snapshot
    return snapshot.model_copy(update={"starting_hp": starting_points(hero, int(snapshot.max_hp), now)})


async def admit_to_raid(session, hero) -> None:
    """Move an unhealed current_hp into the recovering share before reservation.

    The raid keeps its strict current_hp == maximum contract, and a reserved
    hero may not change current_hp, so the only place for this is the join
    itself. The caller holds the hero lock and has checked that it is idle.
    """
    if not enabled() or hero.is_dead or hero.is_permadead:
        return
    try:
        health = health_reference(hero)
    except ManagementHealthError:
        return
    if health.full:
        return
    now = utc_now()
    hero.battle_hp_ppm = hero_hp.current_share(hero, now, rules())
    hero.hp_marked_at = now
    hero.current_hp = health.max_hp
    await session.flush()


def frozen_unhealed(payload) -> bool:
    """Did any hero of this frozen battle enter it without full HP?"""
    return any(int(p["starting_hp"]) < int(p["max_hp"])
               for p in payload["initial_state"].get("participants", [])
               if (p.get("snapshot_diagnostics") or {}).get("actor_type") != "raid_boss")


# ── Battle end ───────────────────────────────────────────────────────────

def final_hp(events) -> dict[str, int]:
    """Authoritative HP by combatant from the last BATTLE_ENDED event."""
    for event in reversed(list(events or ())):
        kind = getattr(event, "event_type", None)
        if str(getattr(kind, "value", kind)) != "BATTLE_ENDED":
            continue
        payload = getattr(event, "payload_json", None)
        if payload is None:
            payload = getattr(event, "payload", None)
        return {str(k): int(v) for k, v in dict((payload or {}).get("final_hp_by_combatant") or {}).items()}
    return {}


async def record(session, results: dict[int, tuple[int, int]], now=None) -> None:
    """results: hero id -> (final HP, maximum HP) of one completed battle."""
    if not enabled():
        return
    now, current = now or utc_now(), rules()
    for hero_id in sorted(results):
        hp, maximum = results[hero_id]
        await session.execute(update(Hero).where(
            Hero.id == hero_id, Hero.is_dead.is_not(True), Hero.is_permadead.is_not(True),
        ).values(battle_hp_ppm=hero_hp.after_battle(hp, maximum, current), hp_marked_at=now)
         .execution_options(synchronize_session=False))


async def record_combat(session, initial, events, now=None, *, team=None) -> None:
    """Keep the HP of the real heroes of a completed Combat V2 battle."""
    if not enabled():
        return
    left = final_hp(events)
    results = {}
    for actor in initial.participants:
        if (team is not None and actor.team_id != team) or actor.combatant_id not in left:
            continue
        if (actor.snapshot_diagnostics or {}).get("actor_type") == "raid_boss":
            continue
        results[int(actor.hero_id)] = (left[actor.combatant_id], int(actor.max_hp))
    await record(session, results, now)


# ── Medical centre ───────────────────────────────────────────────────────

RESTORE_ACTION = "hero_hp_restore"


def restore_identity(hero_id, expected_owner_epoch, max_gold):
    return [hero_id, expected_owner_epoch, max_gold]


def _refuse(status, code, **extra):
    raise HTTPException(status, detail={"code": code, **extra})


def require_free_heal_allowed() -> None:
    """The free button and the paid one are never available together."""
    if enabled():
        _refuse(409, "HERO_HP_RESTORE_PAID")


async def restore(session, hero_id: int, user_id: int, *, operation_id: str,
                  expected_owner_epoch: int | None, max_gold: int) -> dict:
    """Buy back the missing HP once. Lock order: receipt key, hero, payer.

    The price is computed from the HP at this moment under the hero lock. The
    client only states the highest price that the player has confirmed.
    """
    from app.services.accounting import AccountingService
    from app.services.hero_healing_service import HeroHealingService
    from app.services.hero_activity import require_owner_epoch
    from app.services.item_commands import ItemCommand
    command = ItemCommand(session, user_id, RESTORE_ACTION, operation_id,
                          restore_identity(hero_id, expected_owner_epoch, max_gold))
    prior = await command.prior()
    if prior is not None:
        return prior
    if not enabled():
        _refuse(409, "HERO_HP_RESTORE_DISABLED")
    healing = HeroHealingService(session)
    hero = await healing.authorize(hero_id, user_id, lock=True, mutate=True)
    require_owner_epoch(hero, expected_owner_epoch)
    try:
        maximum = health_reference(hero).max_hp
    except ManagementHealthError as exc:
        raise HTTPException(409, detail={"code": "HERO_HP_UNKNOWN"}) from exc
    now = utc_now()
    ppm = hero_hp.current_share(hero, now, rules())
    if ppm >= hero_hp.FULL:
        _refuse(409, "HERO_HP_ALREADY_FULL")
    price = hero_hp.restore_price(ppm, rules())
    if price > max_gold:
        _refuse(409, "HERO_HP_PRICE_CHANGED", restore_gold=price)
    payer = await healing._payer(user_id)
    if payer.balance - payer.reserved < price:
        _refuse(400, "INSUFFICIENT_AVAILABLE_COINS", restore_gold=price)
    await AccountingService(session).adjust_balance(
        user_id, -price, RESTORE_ACTION, reference_id=hero_id,
        business_id=[hero_id, operation_id])
    hero.current_hp, hero.battle_hp_ppm, hero.hp_marked_at = maximum, None, now
    await _refresh_condition(session, hero)
    await session.flush()
    return await command.save(dict(hero_id=hero_id, charged_gold=price, operation_id=operation_id,
                                   hp=view(hero, maximum, now)), [hero_id, operation_id], notify=False)


async def _refresh_condition(session, hero) -> None:
    """Same presentation rule as the free restoration; body parts stay as they are."""
    from app.database.models.hero import HeroBodyPart
    from app.domain.legacy_hero_health import legacy_condition
    parts = (await session.scalars(select(HeroBodyPart).where(HeroBodyPart.hero_id == hero.id))).all()
    hero.condition = legacy_condition(hero, [part.status for part in parts])
