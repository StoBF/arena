"""Durable receipts for one player's hero creation intent."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, Numeric, String, UniqueConstraint, func
from app.database.base import Base


class HeroGenerationOperation(Base):
    __tablename__ = "hero_generation_operations"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    operation_id = Column(String(36), nullable=False)
    payload_checksum = Column(String(64), nullable=False)
    request_json = Column(JSON, nullable=False)
    # Physical retention cleanup must remain possible. The immutable snapshot
    # retains the original ID and the receipt prevents a retry recreating it.
    hero_id = Column(Integer, ForeignKey("heroes.id", ondelete="SET NULL"), nullable=True)
    currency_transaction_id = Column(Integer, ForeignKey("currency_transactions.id", ondelete="SET NULL"), nullable=True)
    amount = Column(Numeric(12, 2), nullable=False)
    balance_after = Column(Numeric(12, 2), nullable=False)
    slots_after = Column(Integer, nullable=False)
    result_json = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "operation_id", name="uq_hero_generation_operation"),
        CheckConstraint("amount >= 0 AND balance_after >= 0", name="ck_hero_generation_amounts"),
        CheckConstraint("slots_after > 0", name="ck_hero_generation_slots"),
    )
