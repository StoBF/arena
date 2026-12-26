"""Explicit private contact consent; archived messages do not imply consent."""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, CheckConstraint, Index
from app.database.base import Base


class ContactPreference(Base):
    __tablename__ = "chat_contact_preferences"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    mode = Column(String(16), nullable=False, default="requests")
    __table_args__ = (CheckConstraint("mode IN ('requests','all','accepted')", name="ck_contact_mode"),)


class ContactPermission(Base):
    __tablename__ = "chat_contact_permissions"
    low_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    high_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    __table_args__ = (CheckConstraint("low_id < high_id", name="ck_contact_permission_pair"),)


class ContactBlock(Base):
    __tablename__ = "chat_contact_blocks"
    blocker_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    blocked_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    __table_args__ = (CheckConstraint("blocker_id <> blocked_id", name="ck_contact_block_pair"),)


class ContactRequest(Base):
    __tablename__ = "chat_contact_requests"
    id = Column(Integer, primary_key=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    recipient_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    nonce = Column(String(36), nullable=False)
    preview = Column(String(240), nullable=False)
    status = Column(String(16), nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    resolved_at = Column(DateTime, nullable=True)
    message_id = Column(Integer, ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True)
    __table_args__ = (
        CheckConstraint("sender_id <> recipient_id", name="ck_contact_request_pair"),
        CheckConstraint("status IN ('pending','accepted','declined','blocked','expired')", name="ck_contact_request_status"),
        Index("uq_contact_request_sender_nonce", "sender_id", "nonce", unique=True),
        Index("ix_contact_request_recipient_status", "recipient_id", "status", "created_at"),
        Index("ix_contact_request_sender_created", "sender_id", "created_at"),
    )
