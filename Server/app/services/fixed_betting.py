"""Pre-match single coin bets. Every mutation uses the caller's transaction.

Lock order: job -> offers ordered by id -> accounts ordered by id -> tickets.
The existing wallet's balance is total funds and reserved is shared with bids.
Offers are immutable; pricing changes apply only to newly scheduled matches.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_FLOOR
import os
from sqlalchemy import select, func
from app.database.models.fixed_betting import FixedBetOffer, FixedBetTicket, FixedBetReceipt
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent
from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.user import User
from app.services.battle_execution.contract import checksum
from app.services.wallet import Wallet, adjust_reserved, cents


class BetError(ValueError):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


@dataclass(frozen=True)
class BettingPolicy:
    enabled: bool = True
    window_seconds: int = 20
    min_stake: int = 1
    max_stake: int = 1000
    account_liability: int = 10000
    market_payout: int = 50000
    version: str = "closed_equal_v1"
    side_odds: str = "1.80"
    draw_odds: str = "3.00"
    none_odds: str = "2.00"

    def __post_init__(self):
        if (not 1 <= self.window_seconds <= 300 or not 0 < self.min_stake <= self.max_stake
                or not self.max_stake <= self.account_liability <= 100000000
                or not self.max_stake <= self.market_payout <= 100000000):
            raise ValueError("Invalid closed-test betting limits")
        for odds in (self.side_odds, self.draw_odds, self.none_odds):
            value = Decimal(odds)
            if not value.is_finite() or not Decimal(1) <= value <= Decimal(100) or value.as_tuple().exponent < -4:
                raise ValueError("Invalid fixed decimal odds")

    @classmethod
    def configured(cls):
        return cls(enabled=os.getenv("FIXED_BETTING_ENABLED", "true").lower() in {"true", "1"},
            window_seconds=int(os.getenv("FIXED_BETTING_WINDOW_SECONDS", "20")),
            min_stake=int(os.getenv("FIXED_BETTING_MIN_STAKE", "1")),
            max_stake=int(os.getenv("FIXED_BETTING_MAX_STAKE", "1000")),
            account_liability=int(os.getenv("FIXED_BETTING_ACCOUNT_LIABILITY", "10000")),
            market_payout=int(os.getenv("FIXED_BETTING_MARKET_PAYOUT", "50000")),
            version=os.getenv("FIXED_BETTING_ODDS_VERSION", "closed_equal_v1"),
            side_odds=os.getenv("FIXED_BETTING_SIDE_ODDS", "1.80"),
            draw_odds=os.getenv("FIXED_BETTING_DRAW_ODDS", "3.00"),
            none_odds=os.getenv("FIXED_BETTING_NONE_ODDS", "2.00"))


def potential_return(stake, odds):
    return int((Decimal(stake) * Decimal(odds)).to_integral_value(rounding=ROUND_FLOOR))


def ticket_dict(ticket):
    return {key: getattr(ticket, key) for key in ("id", "offer_id", "account_id", "outcome", "stake", "total_return",
        "currency", "odds_version", "rounding_version", "state", "payout")} | {
        "locked_odds": str(ticket.locked_odds), "accepted_at": ticket.accepted_at.isoformat(),
        "settled_at": ticket.settled_at.isoformat() if ticket.settled_at else None}


class FixedBettingService:
    def __init__(self, session):
        self.db = session

    async def now(self):
        return await self.db.scalar(select(func.clock_timestamp()))

    async def issue(self, job, policy=None):
        """Called during admission, before first flush of immutable eligible_at."""
        policy = policy or BettingPolicy.configured()
        if not policy.enabled:
            return
        initial = job.payload["initial_state"]
        mode = initial.get("mode")
        if mode not in {"one_v_one", "five_v_five", "raid"}:
            return
        now = await self.now()
        job.eligible_at = now + timedelta(seconds=policy.window_seconds)
        markets = {"raid_outcome": {"victory": policy.side_odds, "defeat": policy.side_odds}} if mode == "raid" else {
            "pvp_outcome": {"a": policy.side_odds, "b": policy.side_odds, "draw": policy.draw_odds},
            "first_knockdown": {"a": policy.side_odds, "b": policy.side_odds, "none": policy.none_odds}}
        limits = {key: getattr(policy, key) for key in ("min_stake", "max_stake", "account_liability", "market_payout")}
        # Decided once from the frozen start of this battle: a hero who heals or
        # recovers later still enters this battle with less than full HP.
        from app.services import hero_hp
        unhealed = hero_hp.enabled() and hero_hp.frozen_unhealed(job.payload)
        for kind, odds in markets.items():
            self.db.add(FixedBetOffer(job_id=job.job_id, input_checksum=job.input_checksum, market_type=kind,
                odds_version=policy.version + ":" + checksum({"odds": odds, "limits": limits})[:16],
                odds=odds, limits=limits, deadline=job.eligible_at, state="VOID" if unhealed else "OPEN",
                reason=hero_hp.NOT_FULL if unhealed else None, closed_at=now if unhealed else None))

    async def close(self, job):
        offers = (await self.db.scalars(select(FixedBetOffer).where(FixedBetOffer.job_id == job.job_id)
            .order_by(FixedBetOffer.id).with_for_update().execution_options(populate_existing=True))).all()
        now = await self.now()
        for offer in offers:
            if offer.state == "OPEN":
                offer.state, offer.closed_at = "CLOSED", now
        await self.db.flush()

    async def place(self, *, offer_id, account_id, outcome, stake, expected_odds, odds_version, request_key):
        if type(stake) is not int or stake <= 0 or not isinstance(request_key, str) or not 8 <= len(request_key) <= 128:
            raise BetError("INVALID_BET", 422)
        fingerprint = checksum({"offer": offer_id, "outcome": outcome, "stake": stake,
            "odds": str(Decimal(expected_odds).normalize()), "version": odds_version})
        # Read immutable offer identity; never take offer -> job locks.
        job_id = await self.db.scalar(select(FixedBetOffer.job_id).where(FixedBetOffer.id == offer_id))
        if job_id is None:
            raise BetError("OFFER_NOT_FOUND", 404)
        job = await self.db.get(CombatExecutionJob, job_id, with_for_update=True, populate_existing=True)
        offer = await self.db.get(FixedBetOffer, offer_id, with_for_update=True, populate_existing=True)
        user = await self.db.get(User, account_id, with_for_update=True, populate_existing=True)
        if user is None:
            raise BetError("ACCOUNT_NOT_FOUND", 404)
        existing = await self.db.scalar(select(FixedBetTicket).where(
            FixedBetTicket.account_id == account_id, FixedBetTicket.request_key == request_key))
        if existing:
            if existing.request_fingerprint != fingerprint:
                raise BetError("IDEMPOTENCY_CONFLICT")
            return existing
        if not BettingPolicy.configured().enabled:
            raise BetError("BETTING_DISABLED")
        if offer.input_checksum != job.input_checksum:
            raise BetError("OFFER_INVALIDATED")
        if offer.state == "VOID" and offer.reason == "HERO_HP_NOT_FULL":
            raise BetError("HERO_HP_NOT_FULL")
        if offer.state != "OPEN" or job.state != "QUEUED" or await self.now() >= offer.deadline:
            raise BetError("MARKET_CLOSED")
        participants = job.payload["initial_state"].get("participants", [])
        owners = {p.get("user_id") for p in participants} | set(job.payload["initial_state"].get("team_a_user_ids", [])) | set(job.payload["initial_state"].get("team_b_user_ids", []))
        if account_id in owners:
            raise BetError("PARTICIPANT_CANNOT_BET", 403)
        if outcome not in offer.odds:
            raise BetError("INVALID_OUTCOME", 422)
        quote = Decimal(offer.odds[outcome])
        if odds_version != offer.odds_version or Decimal(expected_odds) != quote:
            raise BetError("ODDS_CHANGED")
        if not offer.limits["min_stake"] <= stake <= offer.limits["max_stake"]:
            raise BetError("STAKE_LIMIT", 422)
        if await self.db.scalar(select(FixedBetTicket.id).where(FixedBetTicket.account_id == account_id, FixedBetTicket.offer_id == offer_id)):
            raise BetError("SINGLE_TICKET_PER_MARKET")
        total = potential_return(stake, quote)
        liability = await self.db.scalar(select(func.coalesce(func.sum(FixedBetTicket.total_return), 0)).where(
            FixedBetTicket.account_id == account_id, FixedBetTicket.state == "RESERVED"))
        market_total = await self.db.scalar(select(func.coalesce(func.sum(FixedBetTicket.total_return), 0)).where(FixedBetTicket.offer_id == offer_id))
        if liability + total > offer.limits["account_liability"]:
            raise BetError("ACCOUNT_LIABILITY_LIMIT")
        if market_total + total > offer.limits["market_payout"]:
            raise BetError("MARKET_PAYOUT_LIMIT")
        if Decimal(user.balance) - Decimal(user.reserved) < stake:
            raise BetError("INSUFFICIENT_AVAILABLE_COINS")
        adjust_reserved(user, cents(stake))
        ticket = FixedBetTicket(offer_id=offer_id, account_id=account_id, request_key=request_key,
            request_fingerprint=fingerprint, outcome=outcome, odds_version=odds_version,
            locked_odds=quote, stake=stake, total_return=total, state="RESERVED", currency="coins", rounding_version="floor_total_v1")
        self.db.add(ticket)
        await self.db.flush()
        self.db.add(FixedBetReceipt(ticket_id=ticket.id, effect="RESERVE", balance_delta=0, reserved_delta=stake))
        self.db.add(CurrencyTransaction(user_id=account_id, amount=stake, type="bet_reserve", reference_id=ticket.id))
        await self.db.flush()
        return ticket

    async def settle(self, job, *, refund_reason=None, raid_outcome=None):
        """Job lock is held by the fenced publisher/cancellation command."""
        offers = (await self.db.scalars(select(FixedBetOffer).where(FixedBetOffer.job_id == job.job_id)
            .order_by(FixedBetOffer.id).with_for_update().execution_options(populate_existing=True))).all()
        if not offers:
            return
        battle = await self.db.get(CombatV2Battle, job.battle_id, populate_existing=True)
        reason = refund_reason
        if not reason and (battle is None or battle.status != "completed"
                or battle.summary_json.get("end_reason") == "technical_failure"):
            reason = "NO_VALID_RESULT"
        teams = {p["combatant_id"]: p["team_id"] for p in job.payload["initial_state"].get("participants", [])}
        first = None
        events = (await self.db.scalars(select(CombatV2BattleEvent).where(
            CombatV2BattleEvent.battle_id == job.battle_id, CombatV2BattleEvent.event_type == "KNOCKDOWN")
            .order_by(CombatV2BattleEvent.tick, CombatV2BattleEvent.seq))).all()
        for event in events:
            targets = event.target_ids_json or ([event.primary_target_combatant_id] if event.primary_target_combatant_id else [])
            if len(targets) == 1 and teams.get(targets[0]) in {"a", "b"}:
                first = teams[targets[0]]
                break
        outcomes = {"pvp_outcome": battle.winner_team if battle and battle.winner_team in {"a", "b"} else "draw",
            "first_knockdown": first or "none", "raid_outcome": raid_outcome}
        invalid_markets = {}
        if battle and battle.winner_team not in {None, "a", "b", "draw"}:
            invalid_markets["pvp_outcome"] = "AMBIGUOUS_WINNER"
        if raid_outcome and raid_outcome not in {"victory", "defeat"}:
            invalid_markets["raid_outcome"] = "AMBIGUOUS_RAID_OUTCOME"
        eligible = [o for o in offers if o.state not in {"SETTLED", "VOID"}
            and (reason or o.market_type != "raid_outcome" or raid_outcome)]
        tickets = (await self.db.scalars(select(FixedBetTicket).where(
            FixedBetTicket.offer_id.in_([o.id for o in eligible]), FixedBetTicket.state == "RESERVED")
            .order_by(FixedBetTicket.account_id, FixedBetTicket.id).execution_options(populate_existing=True))).all()
        users = {u.id: u for u in (await self.db.scalars(select(User).where(User.id.in_(sorted({t.account_id for t in tickets})))
            .order_by(User.id).with_for_update().execution_options(populate_existing=True))).all()}
        now = await self.now()
        by_offer = {o.id: o for o in eligible}
        for ticket in tickets:
            offer = by_offer[ticket.offer_id]
            invalid = reason or invalid_markets.get(offer.market_type) or ("FROZEN_REVISION_INVALID" if offer.input_checksum != job.input_checksum else None)
            payout = ticket.stake if invalid else ticket.total_return if ticket.outcome == outcomes[offer.market_type] else 0
            user = users[ticket.account_id]
            if Decimal(user.reserved) < ticket.stake:
                raise BetError("WALLET_RESERVATION_INVARIANT")
            adjust_reserved(user, -cents(ticket.stake))
            # A voided ticket only releases its hold. No zero-value posting.
            if not invalid:
                await Wallet(self.db).post_locked(user, -cents(ticket.stake), "fixed_stake", ticket.id,
                                                  counterparty="system:fixed_market")
                if payout:
                    await Wallet(self.db).post_locked(user, cents(payout), "fixed_payout", ticket.id,
                                                      counterparty="system:fixed_market")
            ticket.state = "REFUNDED" if invalid else "WON" if payout else "LOST"
            ticket.payout, ticket.settled_at = payout, now
            self.db.add(FixedBetReceipt(ticket_id=ticket.id, effect="TERMINAL", balance_delta=payout-ticket.stake, reserved_delta=-ticket.stake))
            self.db.add(CurrencyTransaction(user_id=ticket.account_id, amount=payout-ticket.stake,
                type="bet_refund" if invalid else "bet_settle", reference_id=ticket.id))
        for offer in eligible:
            invalid = reason or invalid_markets.get(offer.market_type) or ("FROZEN_REVISION_INVALID" if offer.input_checksum != job.input_checksum else None)
            offer.state, offer.settled_at, offer.reason = ("VOID" if invalid else "SETTLED"), now, invalid
            offer.outcome = None if invalid else outcomes[offer.market_type]
            offer.closed_at = offer.closed_at or now
        await self.db.flush()

    async def closed_by_hp(self, *job_ids):
        """Facts stored with the battles; later healing cannot open their bets."""
        return set(await self.db.scalars(select(FixedBetOffer.job_id).where(FixedBetOffer.job_id.in_(job_ids),
            FixedBetOffer.state == "VOID", FixedBetOffer.reason == "HERO_HP_NOT_FULL")))

    async def offers(self, job_id):
        now = await self.now()
        rows = (await self.db.scalars(select(FixedBetOffer).where(FixedBetOffer.job_id == job_id).order_by(FixedBetOffer.id))).all()
        return [{"id": o.id, "job_id": o.job_id, "input_checksum": o.input_checksum, "market_type": o.market_type,
            "odds_version": o.odds_version, "odds": o.odds, "limits": o.limits,
            "state": "CLOSED" if o.state == "OPEN" and now >= o.deadline else o.state,
            "deadline": o.deadline.isoformat(), "outcome": o.outcome, "reason": o.reason,
            "pricing_method": "Closed-test fixed administrative prices; not calibrated probabilities.",
            "rounding": "floor(stake * decimal odds); total includes stake", "currency": "coins"} for o in rows]
