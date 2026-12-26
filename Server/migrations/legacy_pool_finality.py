"""Reconcile only a 0053 tactical-room pool, in the migration owner's transaction.

Unlike 0055 fixed tickets, MatchBet placement debited balance, NOT reserved.
Freeze the semantics of BettingService.cancel_market/settle_market and the 0058
Wallet.post_locked receipt here: the live async service commits independently.
The caller supplies the proven room outcome and original participating accounts.
"""
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import text


def _digest(*parts):
    return sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _conflicting_credit(connection, market_id, bet, *, terminal_kind=None):
    """Pre-ledger terminal bets have no posting. A conflicting posting is never proof."""
    uid, bid = bet["bettor_id"], bet["id"]
    effects = {k: _digest("posting", uid, k, bid) for k in ("pool_refund", "pool_settlement")}
    matches = connection.execute(text("""
        SELECT effect, kind, amount_cents, debit_account, credit_account
          FROM public.wallet_postings WHERE effect IN (:pool_refund,:pool_settlement)
    """), effects).mappings().all()
    if not matches:
        return False
    valid = (terminal_kind and len(matches) == 1 and matches[0]["kind"] == terminal_kind
             and matches[0]["effect"] == effects[terminal_kind]
             and matches[0]["amount_cents"] == bet["payout"] * 100
             and matches[0]["debit_account"] == f"system:historical_market:{market_id}"
             and matches[0]["credit_account"] == f"user:{uid}")
    return not valid


def reconcile_pool(connection, room_id, *, winner, participants, inspect_only=False):
    """None means a proven technical cancellation; a draw also voids the pool."""
    counts = {"refunds": 0, "settled": 0, "markets": 0}
    lock = "" if inspect_only else " FOR UPDATE"
    matches = connection.execute(text("""
        SELECT id, match_id, status::text AS status, winner_ref, settled_at, total_pool,
               side_a_pool, side_b_pool, house_edge_pct
          FROM public.betting_markets
         WHERE match_type='tactical_room'
           AND (match_id=:room OR ltrim(btrim(match_id), '+0')=:room)
         ORDER BY id LIMIT 2
    """ + lock), {"room": str(room_id)}).mappings().all()
    if not matches:
        return counts
    market = matches[0]
    mid = market["id"]

    def reject(reason):
        raise RuntimeError(f"LEGACY_POOL_UNVERIFIABLE room={room_id} market={mid}: {reason}")

    if len(matches) != 1 or market["match_id"] != str(room_id):
        reject("неоднозначна прив’язка ринку до кімнати")
    if winner not in ("a", "b", "draw", None):
        reject("непідтверджений результат бою")
    side = winner.upper() if winner in ("a", "b") else None
    bets = connection.execute(text("""
        SELECT id, bettor_id, amount, side, is_winner, payout, settled_at
          FROM public.match_bets WHERE market_id=:market ORDER BY bettor_id,id
    """ + lock), {"market": mid}).mappings().all()
    wallet = connection.scalar(text("SELECT to_regclass('public.wallet_reconciliation') IS NOT NULL"))
    status = market["status"]
    if status in ("settled", "cancelled"):
        # Older pools predate the wallet ledger. Their completed effects are
        # already part of the 0058 opening balance, never replay these credits.
        if status == "cancelled" and market["winner_ref"] is not None:
            reject("скасований ринок містить переможця")
        if status == "settled" and (side is None or market["winner_ref"] != side
                                    or market["settled_at"] is None):
            reject("результат закритого ринку не відповідає бою")
        for bet in bets:
            paid = bet["payout"]
            if (bet["settled_at"] is None or paid is None or not paid.is_finite()
                    or bet["side"] not in ("A", "B") or not bet["amount"].is_finite()
                    or (status == "cancelled" and (paid != bet["amount"] or bet["is_winner"] is not None))
                    or (status == "settled" and (bet["is_winner"] != (bet["side"] == side)
                        or (paid < bet["amount"] if bet["is_winner"] else paid != 0)))):
                reject(f"неузгоджена закрита ставка bet={bet['id']}")
            kind = "pool_refund" if status == "cancelled" else "pool_settlement"
            if wallet and _conflicting_credit(connection, mid, bet, terminal_kind=kind):
                reject(f"суперечлива виплата закритої ставки bet={bet['id']}")
        return counts
    if status not in ("open", "locked") or market["settled_at"] is not None or market["winner_ref"] is not None:
        reject("суперечливий стан відкритого ринку")

    totals = {"A": Decimal(0), "B": Decimal(0)}
    accounts = set()
    for bet in bets:
        uid = bet["bettor_id"]
        if (not participants or uid in participants or uid in accounts or bet["side"] not in totals
                or not bet["amount"].is_finite() or bet["amount"] <= 0
                or any(bet[k] is not None for k in ("settled_at", "payout", "is_winner"))):
            reject(f"перевірте власника, суму та стан ставки bet={bet['id']} account={uid}")
        totals[bet["side"]] += bet["amount"]
        accounts.add(uid)
    if (totals["A"], totals["B"], sum(totals.values())) != (
            market["side_a_pool"], market["side_b_pool"], market["total_pool"]):
        reject("суми ставок не відповідають записаним пулам A/B")
    edge = Decimal(str(market["house_edge_pct"]))
    if side and (not edge.is_finite() or not 0 <= edge <= 1):
        reject("невідома комісія ринку")
    if side:
        distributable = totals["B" if side == "A" else "A"] * (1 - edge)

    if not wallet and not inspect_only:
        reject("потрібна схема гаманця 0058")
    credits = []
    for bet in bets:
        bid, uid = bet["id"], bet["bettor_id"]
        account = connection.execute(text("""
            SELECT balance, reserved FROM public.users WHERE id=:uid
        """ + lock), {"uid": uid}).mappings().one_or_none()
        if (not account or account["balance"] is None or account["reserved"] is None
                or not account["balance"].is_finite() or not account["reserved"].is_finite()
                or not 0 <= account["reserved"] <= account["balance"]):
            reject(f"непідтверджений гаманець account={uid} bet={bid}")
        if wallet and (_conflicting_credit(connection, mid, bet) or connection.scalar(text(
                "SELECT EXISTS (SELECT FROM public.wallet_reconciliation WHERE user_id=:uid)"
        ), {"uid": uid})):
            reject(f"перевірте грошові проводки account={uid} bet={bid}")
        amount = bet["amount"]
        if not side:
            payout = amount
        elif bet["side"] == side:
            payout = (amount + distributable * amount / totals[side]).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            payout = Decimal(0)
        if account["balance"] + payout > Decimal("9999999999.99"):
            reject(f"переповнення балансу account={uid} bet={bid}")
        credits.append((bid, uid, payout, bet["side"] == side if side else None))
    if sum(c[2] for c in credits) > market["total_pool"]:
        reject("виплати перевищують суму пулу")

    counts["markets"] = 1
    counts["settled" if side else "refunds"] = len(bets)
    if inspect_only:
        return counts
    for bid, uid, payout, won in credits:
        if payout:
            kind = "pool_settlement" if side else "pool_refund"
            effect = _digest("posting", uid, kind, bid)
            pid = str(uuid4())
            cents = int(payout * 100)
            connection.execute(text("""
                INSERT INTO public.wallet_postings
                    (id,effect,kind,debit_account,credit_account,amount_cents)
                VALUES (:pid,:effect,:kind,:debit,:credit,:cents)
            """), dict(pid=pid, effect=effect, kind=kind, debit=f"system:historical_market:{mid}",
                      credit=f"user:{uid}", cents=cents))
            connection.execute(text("""
                INSERT INTO public.wallet_outbox(event_id,user_id,payload)
                VALUES (:event,:uid,CAST(:payload AS json))
            """), dict(event=_digest("wallet", uid, effect), uid=uid,
                      payload=json.dumps(dict(posting_id=pid, kind=kind, delta_cents=cents))))
            connection.execute(text("UPDATE public.users SET balance=balance+:amount WHERE id=:uid"),
                               dict(amount=payout, uid=uid))
        connection.execute(text("""
            UPDATE public.match_bets SET payout=:payout,is_winner=:won,
                   settled_at=timezone('UTC',clock_timestamp()) WHERE id=:bid
        """), dict(payout=payout, won=won, bid=bid))
    if side:
        connection.execute(text("""
            UPDATE public.betting_markets SET status='settled',winner_ref=:side,
                   settled_at=timezone('UTC',clock_timestamp()) WHERE id=:mid
        """), dict(side=side, mid=mid))
    else:
        connection.execute(text("UPDATE public.betting_markets SET status='cancelled' WHERE id=:mid"),
                           dict(mid=mid))
    return counts
