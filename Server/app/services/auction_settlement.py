"""Canonical item-auction commands and exactly-once settlement.

``Auction`` is the sole writable physical-item marketplace record.  The hero
``AuctionLot`` product remains historical/compatibility data and is never
passed to this service.  Every command locks the auction first, then the
canonical ownership row, then accounts in deterministic user-id order.
"""

from __future__ import annotations

from datetime import datetime
from app.services.wallet import Wallet, cents, adjust_reserved, digest
from app.database.models.models import AutoBid
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.reward_config import AUCTION_ECONOMY
from app.database.models.models import (
    Auction,
    AuctionBidReservation,
    AuctionLedgerEntry,
    AuctionOutbox,
    AuctionSettlement,
    Bid,
    InventorySlot,
    ItemInstance,
    ItemLocationState,
    ItemOwnership,
)
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService
from app.database.models.currency_transaction import CurrencyTransaction


class AuctionCommandError(HTTPException):
    """Stable public auction command error without SQL/constraint leakage."""

    def __init__(self, code: str, message: str, status_code: int = 409):
        self.code = code
        self.message = message
        super().__init__(status_code=status_code, detail={"code": code, "message": message})


CENT = Decimal("0.01")


def _money(value: Decimal | int | str | None) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def marketplace_fee(gross: Decimal) -> tuple[Decimal, str]:
    """Return the configured seller-paid fee and immutable policy code."""
    bps = int(AUCTION_ECONOMY.get("marketplace_fee_bps", 0))
    fee = (_money(gross) * Decimal(bps) / Decimal(10_000)).quantize(CENT, rounding=ROUND_HALF_UP)
    minimum = _money(AUCTION_ECONOMY.get("marketplace_fee_min_minor", 0))
    if fee > 0 and minimum > fee:
        fee = minimum
    return fee, f"seller_bps_{bps}_v1"


class AuctionSettlementService(BaseService):
    """Single command/settlement authority for physical item auctions."""

    @staticmethod
    def _settlement_key(auction_id, reason, supplied, existing):
        # Economic effects are keyed only by auction and action. Preserve raw
        # delivery IDs in the journal but reserve a disjoint server namespace.
        internal = "arena.internal:" + digest("item-settlement", int(auction_id), reason)
        if supplied is None:
            legacy = f"auction:{auction_id}:settlement:{reason}"
            if existing is not None and existing.idempotency_key == legacy:
                return legacy
            return internal
        if not isinstance(supplied, str) or not supplied.strip() or len(supplied) > 128 or "\0" in supplied:
            raise AuctionCommandError("INVALID_SETTLEMENT_KEY", "Invalid settlement intent", 422)
        if supplied.startswith("arena.internal:"):
            if existing is None:
                raise AuctionCommandError("INVALID_SETTLEMENT_KEY", "Reserved settlement namespace", 422)
            if existing.idempotency_key != supplied or supplied == internal:
                raise AuctionCommandError("SETTLEMENT_INTENT_CONFLICT", "The settlement ID is not a client intent")
        return supplied

    async def _lock_auction(self, auction_id: int) -> Auction:
        row = (await self.session.execute(
            select(Auction).where(Auction.id == int(auction_id)).with_for_update().execution_options(populate_existing=True)
        )).scalars().first()
        if row is None:
            raise AuctionCommandError("AUCTION_NOT_FOUND", "Auction was not found", 404)
        return row

    async def _lock_accounts(self, user_ids: Iterable[int]) -> dict[int, User]:
        ids = sorted({int(uid) for uid in user_ids if uid is not None})
        if not ids:
            return {}
        rows = (await self.session.execute(
            select(User).where(User.id.in_(ids)).order_by(User.id).with_for_update().execution_options(populate_existing=True)
        )).scalars().all()
        result = {int(user.id): user for user in rows}
        missing = [uid for uid in ids if uid not in result]
        if missing:
            raise AuctionCommandError("ACCOUNT_NOT_FOUND", "Auction account was not found", 404)
        return result

    async def _ledger(
        self,
        *,
        settlement_id: int | None,
        auction_id: int,
        effect_key: str,
        effect_type: str,
        user_id: int | None,
        amount: Decimal,
        balance_field: str = "balance",
        metadata: dict | None = None,
    ) -> None:
        existing = (await self.session.execute(
            select(AuctionLedgerEntry).where(AuctionLedgerEntry.effect_key == effect_key).with_for_update()
        )).scalars().first()
        if existing is not None:
            return
        self.session.add(AuctionLedgerEntry(
            settlement_id=settlement_id,
            auction_id=int(auction_id),
            effect_key=effect_key,
            effect_type=effect_type,
            user_id=user_id,
            amount=_money(amount),
            balance_field=balance_field,
            metadata_json=metadata or {},
        ))

    async def _outbox(
        self,
        *,
        auction_id: int,
        event_type: str,
        business_key: str,
        payload: dict,
        settlement_id: int | None = None,
    ) -> None:
        existing = (await self.session.execute(
            select(AuctionOutbox).where(AuctionOutbox.business_key == business_key).with_for_update()
        )).scalars().first()
        if existing is None:
            self.session.add(AuctionOutbox(
                auction_id=int(auction_id), settlement_id=settlement_id,
                event_type=event_type, business_key=business_key, payload=payload,
            ))

    async def _move_escrow_item(
        self,
        auction: Auction,
        *,
        target_user_id: int,
        expected_owner_id: int,
    ) -> tuple[ItemInstance, ItemOwnership]:
        ownership_service = ItemOwnershipService(self.session)
        instance, ownership = await ownership_service._locked_instance(int(auction.item_instance_id))
        if int(instance.owner_user_id) != int(expected_owner_id):
            raise AuctionCommandError("ITEM_AUCTION_MISMATCH", "Auction item owner does not match the auction seller")
        if (instance.template_item_id != auction.item_id or instance.stack_qty != auction.quantity
                or int(instance.stack_qty or 0) <= 0):
            raise AuctionCommandError("ITEM_AUCTION_MISMATCH", "Escrow template or physical quantity changed")
        if ownership.location_type == ItemLocationState.QUARANTINED.value:
            raise AuctionCommandError("AUCTION_QUARANTINED", "Auction item ownership is quarantined")
        if ownership.location_type != ItemLocationState.AUCTION_ESCROW.value:
            raise AuctionCommandError("ITEM_NOT_IN_AUCTION_ESCROW", "Item is not in canonical auction escrow")
        if int(ownership.auction_id or 0) != int(auction.id):
            raise AuctionCommandError("ITEM_AUCTION_MISMATCH", "Canonical escrow belongs to another auction")

        slots = (await self.session.execute(
            select(InventorySlot).where(InventorySlot.item_instance_id == int(instance.id)).with_for_update()
        )).scalars().all()
        for slot in slots:
            slot.item_instance_id = None

        instance.owner_user_id = int(target_user_id)
        ownership.owner_user_id = int(target_user_id)
        try:
            x, y = await ownership_service._first_free_cell(int(target_user_id))
        except ItemOwnershipError as exc:
            if exc.code != "WAREHOUSE_FULL":
                raise
            x = y = None
        transition = await ownership_service._transition(
            ownership,
            ItemLocationState.WAREHOUSE.value,
            warehouse_x=x,
            warehouse_y=y,
        )
        if x is not None and y is not None:
            slot_index = ownership_service.xy_to_slot(int(x), int(y))
            target = (await self.session.execute(
                select(InventorySlot).where(
                    InventorySlot.user_id == int(target_user_id),
                    InventorySlot.slot_index == int(slot_index),
                ).with_for_update()
            )).scalars().first()
            if target is not None:
                target.item_instance_id = int(instance.id)
            else:
                self.session.add(InventorySlot(user_id=int(target_user_id), slot_index=slot_index,
                    item_instance_id=int(instance.id)))
        return instance, ownership

    async def _return_escrow_item(self, auction: Auction) -> None:
        await self._move_escrow_item(
            auction,
            target_user_id=int(auction.seller_id),
            expected_owner_id=int(auction.seller_id),
        )

    async def _active_reservations(self, auction_id: int) -> list[AuctionBidReservation]:
        return list((await self.session.execute(
            select(AuctionBidReservation)
            .where(AuctionBidReservation.auction_id == int(auction_id), AuctionBidReservation.status == "active")
            .order_by(AuctionBidReservation.bidder_id)
            .with_for_update().execution_options(populate_existing=True)
        )).scalars().all())

    async def settle(
        self,
        auction_id: int,
        *,
        reason: str,
        buyer_id: int | None = None,
        winning_bid_id: int | None = None,
        amount: Decimal | None = None,
        idempotency_key: str | None = None,
    ) -> Auction:
        """Run settlement and persist unexpected failures for retry/operations.

        Financial and ownership changes remain one PostgreSQL transaction.  If
        an injected/transient exception aborts that transaction, the failure
        marker is written in a separate transaction after rollback; this never
        claims a partial settlement succeeded and leaves the auction retryable.
        Public command validation errors are deliberately not persisted as
        failures because they are caller errors, not settlement incidents.
        """
        had_outer_transaction = self.session.in_transaction()
        # The request preflight can start an implicit transaction. An explicit
        # sweep/outer transaction must *not* be committed by this helper.
        from sqlalchemy.orm import SessionTransactionOrigin
        outer = self.session.sync_session.get_transaction()
        request_autobegin = outer is not None and outer.origin == SessionTransactionOrigin.AUTOBEGIN
        # Debug-level only; useful when diagnosing nested sweep/request
        # transaction ownership without exposing state to clients.
        import logging
        logging.getLogger(__name__).debug("auction settlement transaction outer=%s auction_id=%s", had_outer_transaction, auction_id)
        try:
            return await self._settle_impl(
                auction_id,
                reason=reason,
                buyer_id=buyer_id,
                winning_bid_id=winning_bid_id,
                amount=amount,
                idempotency_key=idempotency_key,
            )
        except HTTPException:
            raise
        except Exception as exc:
            # A sweep may call this command inside its advisory-lock
            # transaction.  Roll back only the command savepoint there; a
            # standalone command can safely roll back its whole transaction.
            if not had_outer_transaction:
                await self.session.rollback()
            try:
                await self._record_failure(
                    int(auction_id), reason=reason, idempotency_key=idempotency_key,
                    failure_code=type(exc).__name__, buyer_id=buyer_id, amount=amount,
                )
                if request_autobegin:
                    await self.session.commit()
            except Exception:
                # Never mask the original exception with diagnostics failure.
                import logging
                logging.getLogger(__name__).exception("auction settlement failure marker could not be persisted")
                if not had_outer_transaction or request_autobegin:
                    await self.session.rollback()
            raise

    async def _record_failure(
        self,
        auction_id: int,
        *,
        reason: str,
        idempotency_key: str | None,
        failure_code: str,
        buyer_id: int | None,
        amount: Decimal | None,
    ) -> None:
        """Persist a retryable settlement failure without financial effects."""
        async with self._txn():
            auction = (await self.session.execute(
                select(Auction).where(Auction.id == int(auction_id)).with_for_update().execution_options(populate_existing=True)
            )).scalars().first()
            if auction is None or auction.item_instance_id is None:
                return
            settlement = (await self.session.execute(
                select(AuctionSettlement).where(
                    AuctionSettlement.auction_id == int(auction_id)
                ).with_for_update()
            )).scalars().first()
            # A competing command may have committed after this attempt rolled
            # back and released its locks. A late failure marker cannot reopen
            # that successfully settled lot.
            if auction.status in {"sold", "expired_no_bids", "cancelled", "finished"} or (settlement is not None and settlement.status == "succeeded"):
                return
            key = self._settlement_key(auction_id, reason, idempotency_key, settlement)
            if settlement is None:
                recipient = int(buyer_id or auction.winner_id or 0) or None
                quoted = _money(auction.buyout_price if reason == "buyout" else (amount if amount is not None else auction.current_price)) if recipient else Decimal("0.00")
                fee, policy = marketplace_fee(quoted)
                settlement = AuctionSettlement(
                    auction_id=int(auction_id), idempotency_key=key,
                    status="failed", reason=reason,
                    seller_id=int(auction.seller_id),
                    item_instance_id=int(auction.item_instance_id),
                    buyer_id=recipient, gross_amount=quoted, fee_amount=fee,
                    seller_net_amount=quoted-fee, policy_code=policy,
                    failure_code=failure_code, attempt_count=1,
                )
                self.session.add(settlement)
            elif settlement.status != "succeeded":
                # A concurrent failed attempt can own the receipt after rollback.
                # Never attach our failure or attempt count to another intent.
                if (settlement.reason != reason or settlement.idempotency_key != key or
                        (reason == "buyout" and settlement.buyer_id != buyer_id)):
                    return
                settlement.status = "failed"
                settlement.failure_code = failure_code
                settlement.attempt_count = int(settlement.attempt_count or 0) + 1
            auction.status = "settlement_failed"
            auction.settlement_reason = reason

    async def _settle_impl(
        self,
        auction_id: int,
        *,
        reason: str,
        buyer_id: int | None = None,
        winning_bid_id: int | None = None,
        amount: Decimal | None = None,
        idempotency_key: str | None = None,
    ) -> Auction:
        """Settle/cancel/expire one canonical item auction atomically."""
        async with self._txn():
            auction = await self._lock_auction(auction_id)
            existing = (await self.session.execute(
                select(AuctionSettlement).where(AuctionSettlement.auction_id == int(auction.id)).with_for_update()
            )).scalars().first()
            settlement_key = self._settlement_key(auction.id, reason, idempotency_key, existing)
            if reason in ("buyout", "cancelled"):
                principal = buyer_id if reason == "buyout" else auction.seller_id
                await Wallet(self.session).serialize_command(principal, reason, settlement_key)
                actor_column = AuctionSettlement.buyer_id if reason == "buyout" else AuctionSettlement.seller_id
                other = await self.session.scalar(select(AuctionSettlement.auction_id).where(
                    AuctionSettlement.reason == reason, actor_column == principal,
                    AuctionSettlement.idempotency_key == settlement_key))
                if other is not None and other != auction.id:
                    raise AuctionCommandError("SETTLEMENT_INTENT_CONFLICT", "The settlement key belongs to another auction")
            if existing is not None:
                requested_buyer = int(buyer_id or auction.winner_id or 0) or None
                if (existing.reason != reason or (reason == "buyout" and
                        (existing.buyer_id != requested_buyer or existing.idempotency_key != settlement_key))):
                    raise AuctionCommandError("SETTLEMENT_INTENT_CONFLICT", "Reconcile the original settlement intent")
                if existing.status != "succeeded" and existing.buyer_id != requested_buyer:
                    raise AuctionCommandError("SETTLEMENT_INTENT_CONFLICT", "The original settlement recipient cannot change")
            if existing is not None and existing.status == "succeeded":
                return auction
            if auction.item_instance_id is None:
                raise AuctionCommandError("LEGACY_AUCTION_SETTLEMENT_RETIRED", "Only canonical physical item auctions can settle")
            if auction.status in {"sold", "expired_no_bids", "cancelled", "finished"} and existing is None:
                raise AuctionCommandError("AUCTION_ALREADY_TERMINAL", "Auction is already terminal")
            now = datetime.utcnow()
            admitted_buyout_retry = existing is not None and existing.reason == "buyout" and existing.status == "failed"
            if reason == "buyout":
                if auction.status not in {"active", "settlement_failed"}:
                    raise AuctionCommandError("AUCTION_NOT_ACTIVE", "Auction is not active")
                if auction.end_time <= now and not admitted_buyout_retry:
                    raise AuctionCommandError("AUCTION_EXPIRED", "Auction has expired")
                if not admitted_buyout_retry and (auction.buyout_price is None or _money(auction.buyout_price) <= 0):
                    raise AuctionCommandError("AUCTION_NO_BUYOUT", "This auction has no buyout price", 400)
            if reason == "expired" and auction.end_time > now:
                raise AuctionCommandError("AUCTION_NOT_EXPIRED", "Auction has not reached its expiry")
            if reason == "cancelled" and (auction.winner_id is not None or _money(auction.current_price) != _money(auction.start_price)):
                raise AuctionCommandError("CANCELLATION_AFTER_BID", "An auction with bids cannot be cancelled")

            # The auction lock fixes participants; lock the physical asset before wallets.
            await ItemOwnershipService(self.session)._locked_instance(int(auction.item_instance_id))
            proxies = (await self.session.scalars(select(AutoBid).where(AutoBid.auction_id == auction.id)
                .order_by(AutoBid.user_id).execution_options(populate_existing=True))).all()
            reservations = await self._active_reservations(int(auction.id))
            winner = int(buyer_id or auction.winner_id or 0) or None
            if reason == "expired" and winner is None and reservations:
                winner = int(max(reservations, key=lambda row: _money(row.amount)).bidder_id)
            winning_bid = None
            if winning_bid_id is not None:
                winning_bid = (await self.session.execute(
                    select(Bid).where(Bid.id == int(winning_bid_id), Bid.auction_id == int(auction.id)).with_for_update()
                )).scalars().first()
            elif winner is not None:
                winning_bid = (await self.session.execute(
                    select(Bid).where(Bid.auction_id == int(auction.id), Bid.bidder_id == int(winner))
                    .order_by(Bid.amount.desc(), Bid.id.desc()).with_for_update()
                )).scalars().first()

            gross = _money(amount if amount is not None else (auction.current_price if winner else Decimal("0")))
            if reason != "buyout" and winner != auction.winner_id:
                raise AuctionCommandError("SETTLEMENT_WINNER_CHANGED", "Refresh auction terms")
            if reason != "buyout" and winner is not None and (not winning_bid or winning_bid.bidder_id != winner
                    or _money(winning_bid.amount) != _money(auction.current_price) or _money(auction.current_price) != gross):
                raise AuctionCommandError("SETTLEMENT_QUOTE_CHANGED", "Winning bid does not match the retained quote")
            if reason == "buyout":
                gross = _money(existing.gross_amount) if admitted_buyout_retry else _money(auction.buyout_price)
            if winner is None:
                gross = Decimal("0.00")
            fee, policy = marketplace_fee(gross)
            seller_net = gross - fee
            if fee < 0 or seller_net < 0:
                raise AuctionCommandError("AUCTION_FEE_OUT_OF_RANGE", "Fee exceeds the accepted quote")
            if existing is not None:
                if winner is not None and _money(existing.gross_amount) <= 0:
                    raise AuctionCommandError("SETTLEMENT_INTENT_INCOMPLETE", "The original settlement quote is unavailable")
                gross, fee, seller_net, policy = (_money(existing.gross_amount), _money(existing.fee_amount),
                    _money(existing.seller_net_amount), existing.policy_code)
            if existing is None:
                settlement = AuctionSettlement(
                    auction_id=int(auction.id), idempotency_key=settlement_key,
                    status="pending", reason=reason, seller_id=int(auction.seller_id),
                    buyer_id=winner, item_instance_id=int(auction.item_instance_id),
                    winning_bid_id=int(winning_bid.id) if winning_bid else None,
                    gross_amount=gross, fee_amount=fee, seller_net_amount=seller_net,
                    policy_code=policy, attempt_count=1,
                )
                self.session.add(settlement)
                await self.session.flush()
            else:
                settlement = existing
                settlement.attempt_count = int(settlement.attempt_count or 0) + 1
                settlement.winning_bid_id = int(winning_bid.id) if winning_bid else None
                settlement.failure_code = None

            auction.status = "settlement_pending"
            auction.settlement_reason = reason

            reservation_users = [int(row.bidder_id) for row in reservations] + [row.user_id for row in proxies]
            users = await self._lock_accounts([int(auction.seller_id), *(reservation_users), *( [winner] if winner else [])])
            seller = users[int(auction.seller_id)]
            for proxy in proxies:
                if proxy.reserved_amount:
                    adjust_reserved(users[proxy.user_id], -cents(proxy.reserved_amount))
                await self.session.delete(proxy)

            if winner is None or reason in {"cancelled", "expired_no_bids"}:
                await self._return_escrow_item(auction)
                for reservation in reservations:
                    user = users[int(reservation.bidder_id)]
                    reserve_amount = _money(reservation.amount)
                    adjust_reserved(user, -cents(reserve_amount))
                    reservation.status = "released"
                    reservation.version = int(reservation.version or 1) + 1
                    await self._ledger(
                        settlement_id=int(settlement.id), auction_id=int(auction.id),
                        effect_key=f"auction:{auction.id}:reservation-release:{reservation.bidder_id}",
                        effect_type="EXPIRATION_RELEASE" if reason.startswith("expired") else "CANCELLATION_RELEASE",
                        user_id=int(reservation.bidder_id), amount=reserve_amount, balance_field="reserved",
                    )
                auction.status = "expired_no_bids" if reason.startswith("expired") else "cancelled"
                auction.settlement_reason = reason
                auction.fee_amount = Decimal("0.00")
                auction.fee_policy = policy
                auction.terminal_at = now
                settlement.status = "succeeded"
                settlement.settled_at = now
                await self._outbox(
                    auction_id=int(auction.id), settlement_id=int(settlement.id),
                    event_type="AUCTION_EXPIRED" if reason.startswith("expired") else "AUCTION_CANCELLED",
                    business_key=f"auction:{auction.id}:event:{'expired' if reason.startswith('expired') else 'cancelled'}",
                    payload={"auction_id": int(auction.id), "status": auction.status},
                )
                return auction

            buyer = users[int(winner)]
            if int(winner) == int(auction.seller_id):
                raise AuctionCommandError("AUCTION_SELLER_CANNOT_BID", "Seller cannot settle their own auction")
            # A buyer's own winning reservation is part of the payment.  It
            # is released/consumed below, so include it in the locked
            # available-funds check; otherwise a bidder could never buy out
            # their own auction after reserving the opening bid.
            own_reserved = sum(
                (_money(row.amount) for row in reservations if int(row.bidder_id) == int(winner)),
                Decimal("0.00"),
            )
            if _money(buyer.balance) - _money(buyer.reserved) + own_reserved < gross:
                raise AuctionCommandError("INSUFFICIENT_AVAILABLE_BALANCE", "Buyer does not have sufficient available balance", 400)

            for reservation in reservations:
                user = users[int(reservation.bidder_id)]
                reserve_amount = _money(reservation.amount)
                adjust_reserved(user, -cents(reserve_amount))
                reservation.status = "consumed" if int(reservation.bidder_id) == int(winner) else "released"
                reservation.version = int(reservation.version or 1) + 1
                await self._ledger(
                    settlement_id=int(settlement.id), auction_id=int(auction.id),
                    effect_key=f"auction:{auction.id}:reservation-{reservation.status}:{reservation.bidder_id}",
                    effect_type="WINNER_DEBIT" if reservation.status == "consumed" else "OUTBID_RELEASE",
                    user_id=int(reservation.bidder_id), amount=reserve_amount, balance_field="reserved",
                )

            wallet = Wallet(self.session)
            clearing = f"escrow:item:{auction.id}"
            await wallet.post_locked(buyer, -cents(gross), "item_purchase", auction.id, counterparty=clearing)
            if seller_net > 0:
                await wallet.post_locked(seller, cents(seller_net), "item_sale", auction.id, counterparty=clearing)
            if fee > 0:
                await wallet.system_transfer("item_fee", auction.id, clearing, "system:marketplace", cents(fee))
            await self._ledger(
                settlement_id=int(settlement.id), auction_id=int(auction.id),
                effect_key=f"auction:{auction.id}:winner-debit",
                effect_type="WINNER_DEBIT", user_id=int(winner), amount=gross, balance_field="balance",
            )
            if seller_net > 0:
                await self._ledger(
                    settlement_id=int(settlement.id), auction_id=int(auction.id),
                    effect_key=f"auction:{auction.id}:seller-credit",
                    effect_type="SELLER_CREDIT", user_id=int(auction.seller_id), amount=seller_net, balance_field="balance",
                )
            if fee > 0:
                await self._ledger(
                    settlement_id=int(settlement.id), auction_id=int(auction.id),
                    effect_key=f"auction:{auction.id}:marketplace-fee",
                    effect_type="MARKETPLACE_FEE", user_id=None, amount=fee, balance_field="none",
                )
            self.session.add(CurrencyTransaction(user_id=int(winner), amount=-gross, type="auction_winner_debit", reference_id=int(auction.id)))
            if seller_net > 0:
                self.session.add(CurrencyTransaction(user_id=int(auction.seller_id), amount=seller_net, type="auction_seller_credit", reference_id=int(auction.id)))

            await self._move_escrow_item(auction, target_user_id=int(winner), expected_owner_id=int(auction.seller_id))
            await self.session.execute(
                Bid.__table__.update().where(Bid.auction_id == int(auction.id)).values(is_winning=False)
            )
            if winning_bid is not None:
                winning_bid.is_winning = True
            auction.winner_id = int(winner)
            auction.current_price = gross
            auction.status = "sold"
            auction.settlement_reason = reason
            auction.fee_amount = fee
            auction.fee_policy = policy
            auction.terminal_at = now
            settlement.status = "succeeded"
            settlement.settled_at = now
            await self._outbox(
                auction_id=int(auction.id), settlement_id=int(settlement.id),
                event_type="AUCTION_SOLD", business_key=f"auction:{auction.id}:event:sold",
                payload={"auction_id": int(auction.id), "buyer_id": int(winner), "amount": str(gross), "fee": str(fee)},
            )
            await self._outbox(
                auction_id=int(auction.id), settlement_id=int(settlement.id),
                event_type="AUCTION_WON", business_key=f"auction:{auction.id}:event:won:{winner}",
                payload={"auction_id": int(auction.id), "buyer_id": int(winner)},
            )
        return auction

    async def reconcile(self, *, limit: int = 100) -> dict:
        """Read-only invariant report; ambiguous rows are never guessed."""
        active = (await self.session.execute(
            select(Auction).where(Auction.item_instance_id.is_not(None), Auction.status == "active").limit(limit)
        )).scalars().all()
        escrow = (await self.session.execute(
            select(ItemOwnership).where(ItemOwnership.location_type == ItemLocationState.AUCTION_ESCROW.value).limit(limit)
        )).scalars().all()
        issues: list[dict] = []
        active_ids = {int(a.id) for a in active}
        for row in escrow:
            if int(row.auction_id or 0) not in active_ids:
                issues.append({"code": "ESCROW_WITHOUT_ACTIVE_AUCTION", "item_instance_id": int(row.item_instance_id), "auction_id": row.auction_id})
        for auction in active:
            row = (await self.session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == int(auction.item_instance_id)))).scalars().first()
            if row is None or row.location_type != ItemLocationState.AUCTION_ESCROW.value or int(row.auction_id or 0) != int(auction.id):
                issues.append({"code": "ACTIVE_AUCTION_WITHOUT_ESCROW", "auction_id": int(auction.id), "item_instance_id": int(auction.item_instance_id)})
        return {"checked_active": len(active), "checked_escrow": len(escrow), "issues": issues, "quarantined": bool(issues)}
