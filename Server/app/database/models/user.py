# app/database/models/user.py

from sqlalchemy import Column, Integer, String, Boolean, Numeric, CheckConstraint
from sqlalchemy.orm import relationship
from app.database.base import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    # Legacy storage alias retained for pre-canonical rows and downstream
    # chat payloads.  New auth registration always sets username == nickname;
    # it is not a second public identity in the API contract.
    username = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    is_google_account = Column(Boolean, default=False)
    # Player-facing display name.  Nullable only for preserved legacy accounts;
    # canonical registration requires it and migration 0027 enforces
    # case-normalized uniqueness at the database level.
    nickname = Column(String(64), unique=True, index=True, nullable=True)
    balance = Column(Numeric(12, 2), default=0, nullable=False)  # User's available balance
    reserved = Column(Numeric(12, 2), default=0, nullable=False)  # Funds reserved for bids
    role = Column(String, default="user", nullable=False)  # user, admin, moderator
    stripe_customer_id = Column(String(128), nullable=True)  # Stripe customer ID

    __table_args__ = (
        CheckConstraint('balance >= 0', name='ck_user_balance_non_negative'),
        CheckConstraint('reserved >= 0', name='ck_user_reserved_non_negative'),
        CheckConstraint('reserved <= balance', name='ck_wallet_available'),
    )

    heroes = relationship("app.database.models.hero.Hero", back_populates="owner")
    items = relationship("Stash", back_populates="owner")
