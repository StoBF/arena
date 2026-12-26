"""Real PostgreSQL money races and persisted authoritative settlement fixtures."""
import asyncio
from decimal import Decimal
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select, text, func
from app.database.session import AsyncSessionLocal
from app.database.models.user import User
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent
from app.database.models.fixed_betting import FixedBetOffer, FixedBetTicket, FixedBetReceipt
from app.services.fixed_betting import FixedBettingService, BetError, potential_return
from app.services.battle_execution.store import ExecutionStore
from app.services.battle_execution.contract import source_identity
from tests.test_closed_upgrade_scheduling import enqueue, POLICY


@pytest_asyncio.fixture(autouse=True)
async def money_setup(async_session, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_ENABLED", "true")
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS", "60")
    await async_session.execute(text("TRUNCATE combat_execution_jobs CASCADE"))
    await async_session.execute(text("UPDATE combat_execution_budget SET policy_checksum=NULL, policy_json=NULL"))
    await async_session.commit()


async def fixture(db, balance=1000, reserved=0):
    key = str(uuid4())
    user = User(username=key, email=key+"@example.test", balance=balance, reserved=0)
    db.add(user)
    if reserved:
        from app.services.wallet import Wallet, cents
        await db.flush()
        await Wallet(db).hold(user.id, "fixture", "prior", "prior", cents(reserved))
    await db.commit()
    job_id = await enqueue(db)
    offers = (await db.scalars(select(FixedBetOffer).where(FixedBetOffer.job_id == job_id).order_by(FixedBetOffer.id))).all()
    return user.id, job_id, offers


def request(offer, user, *, key=None, stake=100, outcome="a"):
    return dict(offer_id=offer.id, account_id=user, outcome=outcome, stake=stake,
        expected_odds=offer.odds[outcome], odds_version=offer.odds_version, request_key=key or str(uuid4()))


async def submit(body):
    async with AsyncSessionLocal() as db:
        try:
            ticket = await FixedBettingService(db).place(**body)
            await db.commit()
            return ticket.id
        except BetError as exc:
            await db.rollback()
            return exc.code


@pytest.mark.asyncio
async def test_concurrent_idempotency_changed_payload_quote_and_wallet_reservations(async_session):
    user, job, offers = await fixture(async_session, balance=150, reserved=20)
    body = request(offers[0], user)
    changed = dict(body, expected_odds="1.70")
    assert await submit(changed) == "ODDS_CHANGED"
    results = await asyncio.gather(submit(body), submit(body))
    assert type(results[0]) is int and results[0] == results[1]
    assert await submit(dict(body, stake=101)) == "IDEMPOTENCY_CONFLICT"
    assert await submit(request(offers[1], user, stake=40)) == "INSUFFICIENT_AVAILABLE_COINS"
    await async_session.refresh(await async_session.get(User, user))
    account = await async_session.get(User, user)
    assert (account.balance, account.reserved) == (Decimal(150), Decimal(120))
    assert await async_session.scalar(select(func.count()).select_from(FixedBetReceipt)) == 1


@pytest.mark.asyncio
async def test_competing_markets_share_one_available_balance(async_session):
    user, _, offers = await fixture(async_session, balance=100)
    result = await asyncio.gather(*(submit(request(o, user, stake=80)) for o in offers))
    assert sum(type(x) is int for x in result) == 1
    assert "INSUFFICIENT_AVAILABLE_COINS" in result


@pytest.mark.asyncio
async def test_cached_user_is_refreshed_before_wallet_check(async_session):
    user,_,offers=await fixture(async_session,balance=100)
    cached=await async_session.get(User,user)
    assert cached.reserved==0
    assert type(await submit(request(offers[0],user,stake=80))) is int
    with pytest.raises(BetError,match="INSUFFICIENT_AVAILABLE_COINS"):
        await FixedBettingService(async_session).place(**request(offers[1],user,stake=40))
    await async_session.rollback()


@pytest.mark.asyncio
async def test_deadline_close_claim_race_and_idempotent_late_retry(async_session,monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS","30")
    user, job_id, offers = await fixture(async_session)
    body = request(offers[0], user)
    later_body = request(offers[1], user)
    ticket = await submit(body)
    async with AsyncSessionLocal() as db:
        store = ExecutionStore(db, POLICY)
        assert await store.claim("too-early", source_sha256=source_identity()["sha256"]) is None
        await db.commit()
    await async_session.execute(text("SELECT pg_sleep(GREATEST(0,EXTRACT(EPOCH FROM deadline-clock_timestamp()))+0.1) FROM fixed_bet_offers WHERE id=:id"),{"id":body["offer_id"]})
    await async_session.rollback()
    async with AsyncSessionLocal() as db:
        lease = await ExecutionStore(db, POLICY).claim("worker", source_sha256=source_identity()["sha256"])
        assert lease and lease.job_id == job_id
        await db.commit()
    assert await submit(body) == ticket
    assert await submit(later_body) == "MARKET_CLOSED"
    async with AsyncSessionLocal() as db:
        await ExecutionStore(db, POLICY).fail(lease, "TEST_RETRY")
        await db.commit()
        assert set(await db.scalars(select(FixedBetOffer.state))) == {"CLOSED"}


@pytest.mark.asyncio
@pytest.mark.parametrize("refund,winning", [(False,True),(False,False),(True,False)])
async def test_settlement_refund_duplicate_and_restart_receipts(async_session, refund,winning):
    user, job_id, offers = await fixture(async_session,reserved=120)
    body = request(offers[0], user)
    ticket_id = await submit(body)
    async def settle():
        async with AsyncSessionLocal() as db:
            job = await db.get(CombatExecutionJob, job_id, with_for_update=True)
            battle = await db.get(CombatV2Battle, job.battle_id)
            battle.status, battle.winner_team = "completed", "a" if winning else "b"
            battle.summary_json = {"winner_team": battle.winner_team, "end_reason": "team_eliminated"}
            await db.flush()
            await FixedBettingService(db).settle(job, refund_reason="ABANDONED" if refund else None)
            await db.commit()
    await asyncio.gather(settle(), settle())
    await settle()  # New session models post-restart replay of the settlement command.
    async with AsyncSessionLocal() as db:
        account = await db.get(User, user)
        ticket = await db.get(FixedBetTicket, ticket_id)
        payout=100 if refund else 180 if winning else 0
        assert (account.balance, account.reserved) == (Decimal(900+payout), Decimal(120))
        assert (ticket.state, ticket.payout)==("REFUNDED" if refund else "WON" if winning else "LOST",payout)
        assert await db.scalar(select(func.count()).select_from(FixedBetReceipt).where(FixedBetReceipt.ticket_id == ticket_id)) == 2


@pytest.mark.asyncio
async def test_knockdown_affected_team_same_tick_order_and_none(async_session):
    user, job_id, offers = await fixture(async_session)
    ticket_id = await submit(request(offers[1], user, outcome="b"))
    job = await async_session.get(CombatExecutionJob, job_id, with_for_update=True)
    battle = await async_session.get(CombatV2Battle, job.battle_id)
    battle.status, battle.winner_team = "completed", None
    battle.summary_json = {"winner_team": None, "end_reason": "timeout"}
    for seq, target in [(10, "b-0-hero-102"), (11, "a-0-hero-101")]:
        async_session.add(CombatV2BattleEvent(battle_id=battle.id, seq=seq, tick=3,
            phase="COMBAT", event_type="KNOCKDOWN", target_ids_json=[target]))
    await async_session.flush()
    await FixedBettingService(async_session).settle(job)
    await async_session.commit()
    assert (await async_session.get(FixedBetTicket, ticket_id)).state == "WON"
    assert (await async_session.get(FixedBetOffer, offers[0].id)).outcome == "draw"
    # Empty authoritative stream has the explicit no-knockdown outcome.
    user2, job2, other = await fixture(async_session)
    none_ticket = await submit(request(other[1], user2, outcome="none"))
    job = await async_session.get(CombatExecutionJob, job2, with_for_update=True)
    battle = await async_session.get(CombatV2Battle, job.battle_id)
    battle.status, battle.winner_team, battle.summary_json = "completed", "b", {"end_reason": "timeout"}
    await async_session.flush()
    await FixedBettingService(async_session).settle(job)
    await async_session.commit()
    assert (await async_session.get(FixedBetTicket, none_ticket)).payout == 200


def test_decimal_rounding_total_includes_stake():
    assert potential_return(100, "1.80") == 180
    assert potential_return(3, "1.3333") == 3


@pytest.mark.asyncio
async def test_simultaneous_close_and_submit_never_accepts_after_closure(async_session):
    user,job_id,offers=await fixture(async_session)
    body=request(offers[0],user)
    other=request(offers[1],user)
    gate=asyncio.Event()
    async def close():
        await gate.wait()
        async with AsyncSessionLocal() as db:
            job=await db.get(CombatExecutionJob,job_id,with_for_update=True)
            await FixedBettingService(db).close(job)
            await db.commit()
    async def place():
        await gate.wait()
        return await submit(body)
    closing,placing=asyncio.create_task(close()),asyncio.create_task(place())
    gate.set()
    _,accepted=await asyncio.gather(closing,placing)
    assert type(accepted) is int or accepted=="MARKET_CLOSED"
    assert await submit(other)=="MARKET_CLOSED"
    async with AsyncSessionLocal() as db:
        account=await db.get(User,user)
        assert account.reserved==(100 if type(accepted) is int else 0)
        assert set(await db.scalars(select(FixedBetOffer.state)))=={"CLOSED"}


@pytest.mark.asyncio
async def test_actual_auction_and_bet_compete_for_same_wallet(async_session):
    from tests.test_auction_settlement import _seller_buyer,_list
    from app.services.bid import BidService
    seller,buyer,_,item,instance=await _seller_buyer(async_session)
    from app.services.wallet import Wallet
    await Wallet(async_session).spend(buyer.id, "fixture", "prior", 90000)
    await async_session.commit()
    auction=await _list(async_session,seller,item,instance)
    auction.buyout_price=200
    await async_session.commit()
    buyer_id,auction_id=buyer.id,auction.id
    job_id=await enqueue(async_session)
    offer=await async_session.scalar(select(FixedBetOffer).where(FixedBetOffer.job_id==job_id).order_by(FixedBetOffer.id))
    body=request(offer,buyer_id,stake=70)
    async def bid():
        async with AsyncSessionLocal() as db:
            try:
                value=await BidService(db).place_bid(buyer_id,auction_id,Decimal(70),request_id=str(uuid4()))
                await db.commit()
                return value.id
            except Exception as exc:
                await db.rollback()
                # Only insufficient funds may reject a valid competing bid.
                assert "fund" in str(exc).lower() or "balance" in str(exc).lower(),str(exc)
                return "INSUFFICIENT_AVAILABLE_COINS"
    results=await asyncio.gather(bid(),submit(body))
    assert sum(type(value) is int for value in results)==1,results
    async with AsyncSessionLocal() as db:
        account=await db.get(User,buyer_id)
        assert account.balance==100 and account.reserved==70


@pytest.mark.asyncio
async def test_failed_terminal_flush_rolls_back_wallet_ticket_and_receipt(async_session,monkeypatch):
    user,job_id,offers=await fixture(async_session)
    ticket_id=await submit(request(offers[0],user))
    job=await async_session.get(CombatExecutionJob,job_id)
    battle=await async_session.get(CombatV2Battle,job.battle_id)
    battle.status,battle.winner_team,battle.summary_json="completed","a",{"end_reason":"elimination"}
    await async_session.commit()
    async with AsyncSessionLocal() as db:
        job=await db.get(CombatExecutionJob,job_id,with_for_update=True)
        async def fail(*args,**kwargs): raise RuntimeError("controlled terminal flush failure")
        with monkeypatch.context() as patch:
            patch.setattr(db,"flush",fail)
            with pytest.raises(RuntimeError,match="controlled terminal flush failure"):
                await FixedBettingService(db).settle(job)
        await db.rollback()
    async with AsyncSessionLocal() as db:
        account=await db.get(User,user)
        ticket=await db.get(FixedBetTicket,ticket_id)
        assert (account.balance,account.reserved,ticket.state)==(1000,100,"RESERVED")
        assert await db.scalar(select(func.count()).select_from(FixedBetReceipt).where(FixedBetReceipt.ticket_id==ticket_id))==1
        job=await db.get(CombatExecutionJob,job_id,with_for_update=True)
        await FixedBettingService(db).settle(job)
        await db.commit()
        assert (account.balance,account.reserved,ticket.state)==(1080,0,"WON")
