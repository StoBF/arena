# Модель для майбутнього довідника перків (поки не використовується у продакшн)
from sqlalchemy import Column, Integer, String, JSON, ForeignKey, Boolean, Text, UniqueConstraint, Index
from sqlalchemy.orm import relationship
from app.database.base import Base

class Perk(Base):
    __tablename__ = "perks"
    id = Column(Integer, primary_key=True)
    name = Column(String(50), unique=True, nullable=False)
    description = Column(String(255), nullable=True)
    effect_type = Column(String(30), nullable=True)  # offensive/defensive/support/utility
    max_level = Column(Integer, default=100)
    modifiers = Column(JSON, default={})  # v2 stat keys, e.g. {"stamina": 2, "reflex": 1}
    affected = Column(JSON, default=[])   # v2 stat keys, e.g. ["stamina", "reflex"]
    hero_links = relationship("HeroPerk", back_populates="perk", cascade="all, delete-orphan")


class HeroPerk(Base):
    __tablename__ = "hero_perks"

    id = Column(Integer, primary_key=True, index=True)
    hero_id = Column(Integer, ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False, index=True)
    perk_id = Column(Integer, ForeignKey("perks.id", ondelete="CASCADE"), nullable=False, index=True)
    level = Column(Integer, nullable=False, default=1)
    is_active = Column(Boolean, nullable=False, default=True)
    payload_json = Column(Text, nullable=True)

    hero = relationship("Hero", back_populates="perks")
    perk = relationship("Perk", back_populates="hero_links")

    __table_args__ = (
        UniqueConstraint("hero_id", "perk_id", name="uq_hero_perk_hero_perk"),
        Index("ix_hero_perks_hero_active", "hero_id", "is_active"),
    )