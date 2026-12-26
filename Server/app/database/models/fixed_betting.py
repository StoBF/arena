"""Additive fixed-odds coin tickets; historical pool markets remain untouched."""
from sqlalchemy import Column, Integer, BigInteger, String, DateTime, JSON, Numeric, ForeignKey, UniqueConstraint, CheckConstraint, func
from app.database.base import Base


class FixedBetOffer(Base):
    __tablename__ = "fixed_bet_offers"
    id = Column(Integer, primary_key=True)
    job_id = Column(String(128), ForeignKey("combat_execution_jobs.job_id"), nullable=False, index=True)
    input_checksum = Column(String(64), nullable=False)
    market_type = Column(String(32), nullable=False)
    odds_version = Column(String(96), nullable=False)
    odds = Column(JSON, nullable=False)
    limits = Column(JSON, nullable=False)
    state = Column(String(16), nullable=False, default="OPEN")
    deadline = Column(DateTime(timezone=True), nullable=False)
    closed_at = Column(DateTime(timezone=True))
    settled_at = Column(DateTime(timezone=True))
    outcome = Column(String(16))
    reason = Column(String(64))
    __table_args__ = (UniqueConstraint("job_id", "market_type", name="uq_fixed_offer_job_type"),
        CheckConstraint("state IN ('OPEN','CLOSED','SETTLED','VOID')", name="ck_fixed_offer_state"))


class FixedBetTicket(Base):
    __tablename__ = "fixed_bet_tickets"
    id = Column(Integer, primary_key=True)
    offer_id = Column(Integer, ForeignKey("fixed_bet_offers.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    request_key = Column(String(128), nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    outcome = Column(String(16), nullable=False)
    odds_version = Column(String(96), nullable=False)
    locked_odds = Column(Numeric(8, 4), nullable=False)
    stake = Column(BigInteger, nullable=False)
    total_return = Column(BigInteger, nullable=False)
    currency = Column(String(16), nullable=False, default="coins")
    rounding_version = Column(String(32), nullable=False, default="floor_total_v1")
    state = Column(String(16), nullable=False, default="RESERVED")
    payout = Column(BigInteger)
    accepted_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    settled_at = Column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("account_id", "request_key", name="uq_fixed_ticket_request"),
        UniqueConstraint("offer_id", "account_id", name="uq_fixed_ticket_account_offer"),
        CheckConstraint("stake > 0 AND total_return >= stake", name="ck_fixed_ticket_amount"),
        CheckConstraint("state IN ('RESERVED','WON','LOST','REFUNDED')", name="ck_fixed_ticket_state"))


class FixedBetReceipt(Base):
    __tablename__ = "fixed_bet_receipts"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("fixed_bet_tickets.id"), nullable=False)
    effect = Column(String(16), nullable=False)
    balance_delta = Column(Numeric(12, 2), nullable=False)
    reserved_delta = Column(Numeric(12, 2), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (UniqueConstraint("ticket_id", "effect", name="uq_fixed_receipt_effect"),)
