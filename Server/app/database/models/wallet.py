"""Exact money journals: user totals remain Numeric(12,2), effects use minor units."""
from uuid import uuid4

from sqlalchemy import (BigInteger, CheckConstraint, Column, DateTime, ForeignKey,
                        Integer, JSON, String, UniqueConstraint, func)

from app.database.base import Base


def _uuid():
    return str(uuid4())


class WalletHold(Base):
    __tablename__ = "wallet_holds"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    action = Column(String(64), nullable=False)
    operation_id = Column(String(192), nullable=False)
    terms_hash = Column(String(64), nullable=False)
    amount_cents = Column(BigInteger, nullable=False)
    state = Column(String(12), nullable=False, default="HELD")
    reason = Column(String(128))
    recipient_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    closed_at = Column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("user_id", "action", "operation_id", name="uq_wallet_hold_operation"),
        CheckConstraint("amount_cents BETWEEN 1 AND 999999999999", name="ck_wallet_hold_amount"),
        CheckConstraint("state IN ('HELD','CAPTURED','RELEASED')", name="ck_wallet_hold_state"),
        CheckConstraint("(state='HELD')=(closed_at IS NULL)", name="ck_wallet_hold_closed"),
    )


class WalletPosting(Base):
    """One row is a double entry. Its internal ID is never a user intent key."""
    __tablename__ = "wallet_postings"
    id = Column(String(36), primary_key=True, default=_uuid)
    effect = Column(String(64), nullable=False, unique=True)
    kind = Column(String(64), nullable=False)
    debit_account = Column(String(128), nullable=False, index=True)
    credit_account = Column(String(128), nullable=False, index=True)
    amount_cents = Column(BigInteger, nullable=False)
    hold_id = Column(String(36), ForeignKey("wallet_holds.id"), unique=True)
    reverses_id = Column(String(36), ForeignKey("wallet_postings.id"), unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("amount_cents BETWEEN 1 AND 999999999999", name="ck_wallet_posting_amount"),
        CheckConstraint("debit_account <> credit_account", name="ck_wallet_posting_accounts"),
    )


class WalletReceipt(Base):
    __tablename__ = "wallet_receipts"
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    command = Column(String(16), primary_key=True)
    action = Column(String(64), primary_key=True)
    intent_id = Column(String(192), primary_key=True)
    fingerprint = Column(String(64), nullable=False)
    result = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WalletOutbox(Base):
    __tablename__ = "wallet_outbox"
    event_id = Column(String(64), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    delivered_at = Column(DateTime(timezone=True))
