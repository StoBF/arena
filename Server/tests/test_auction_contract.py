"""API, authorization and outbox contracts for the canonical auction gate."""

from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.database.models.models import AuctionOutbox
from app.main import app
from app.services.auction import AuctionService
from app.services.auction_outbox import deliver_auction_outbox_once

from tests.test_auction_settlement import _list, _seller_buyer


def test_openapi_exposes_canonical_auction_contracts():
    schema = app.openapi()
    paths = schema["paths"]
    assert "/auctions/" in paths
    assert "/auctions/{auction_id}/settlement" in paths
    assert "/auctions/reconciliation" in paths
    auction_create = schema["components"]["schemas"]["AuctionCreate"]
    assert "item_instance_id" in auction_create["required"]
    assert "expected_version" in auction_create["required"]
    assert "Idempotency-Key" in str(paths["/auctions/"]["post"])


@pytest.mark.asyncio
async def test_only_seller_can_cancel_canonical_item(async_session):
    seller, buyer, _other, item, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, item, instance)
    with pytest.raises(HTTPException) as exc:
        await AuctionService(async_session).cancel_auction(auction.id, seller_id=buyer.id)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_outbox_delivery_is_retryable_and_exactly_once(async_session, monkeypatch):
    seller, _buyer, _other, item, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, item, instance)
    calls = []

    async def publish(payload):
        calls.append(payload)

    monkeypatch.setattr("app.services.auction_outbox.publish_auction_update", publish)
    first = await deliver_auction_outbox_once(async_session)
    second = await deliver_auction_outbox_once(async_session)
    # The suite may leave another listing outbox row from an earlier test;
    # this worker claims all eligible rows in its bounded batch.
    assert first["delivered"] >= 1
    assert second["delivered"] == 0
    assert len(calls) == first["delivered"]
    row = (await async_session.execute(select(AuctionOutbox).where(AuctionOutbox.auction_id == auction.id))).scalars().one()
    assert row.delivered_at is not None
