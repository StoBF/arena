"""API models for tactical market / reputation profile (MVP)."""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class TacticalMarketProfileExplainOut(BaseModel):
    """Compact explainability payload — counts, not secret formulas."""

    plan_follow: int = 0
    plan_break: int = 0
    panic: int = 0
    protect: int = 0
    intercept: int = 0
    support_heal: int = 0
    trust_assist: int = 0
    max_trust_partner: int = 0
    mean_trust_partner: float = 0.0


class TacticalMarketProfileOut(BaseModel):
    """Hero-level tactical market profile for hero detail + auction surfaces."""

    hero_id: int
    temperament_id: str = Field(description="Derived temperament bucket (existing domain).")
    tactical_battles: int = 0
    confidence: str = Field(description="low | medium | high sample confidence.")
    tactical_reliability: int = Field(ge=0, le=100)
    team_synergy_potential: int = Field(ge=0, le=100)
    temperament_stability: int = Field(ge=0, le=100)
    battle_experience: int = Field(ge=0, le=100)
    signature_style: int = Field(ge=0, le=100, description="Role/style clarity vs generic.")
    market_profile_score: int = Field(
        ge=0,
        le=100,
        description="Weighted blend for sorting — not a price or guarantee.",
    )
    signature_identity: str = Field(description="One-line readable identity from rules + data.")
    filter_tags: List[str] = Field(default_factory=list)
    demand_tier_hint: str = Field(
        default="developing",
        description="Soft narrative tier: developing | moderate | notable — not a bid suggestion.",
    )
    explain: TacticalMarketProfileExplainOut = Field(default_factory=TacticalMarketProfileExplainOut)


class TacticalMarketProfileCompactOut(BaseModel):
    """Subset for auction list rows and slim cards."""

    signature_identity: str
    market_profile_score: int = Field(ge=0, le=100)
    confidence: str
    demand_tier_hint: str = "developing"
    filter_tags: List[str] = Field(default_factory=list)

    @classmethod
    def from_full(cls, full: TacticalMarketProfileOut) -> "TacticalMarketProfileCompactOut":
        return cls(
            signature_identity=full.signature_identity,
            market_profile_score=full.market_profile_score,
            confidence=full.confidence,
            demand_tier_hint=full.demand_tier_hint,
            filter_tags=list(full.filter_tags),
        )
