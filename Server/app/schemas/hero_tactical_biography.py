"""Hero tactical biography / history (MVP) — readable layers alongside market profile."""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class BiographyOverviewOut(BaseModel):
    identity_line: str = Field(description="Reuses market signature identity line.")
    experience_line: str = Field(description="Tactical maturity / sample confidence narrative.")
    career_summary: str = Field(description="Short career blurb from record + tags.")


class CombatPatternOut(BaseModel):
    headline: str
    tendencies: List[str] = Field(default_factory=list)


class BondAllyOut(BaseModel):
    ally_hero_id: int
    ally_name: str
    trust_points: int
    bond_label: str = Field(description="Compact tier label, e.g. Strong partnership.")
    coordination_note: str = Field(description="One-line coordination flavor.")


class RecentBattleBriefOut(BaseModel):
    room_id: int
    battle_result_id: int
    outcome: str = Field(description="win | loss | draw")
    summary_line: str = Field(description="One debrief line or recap snippet.")


class HeroTacticalBiographyOut(BaseModel):
    """Derived narrative history — not duplicate of tactical_market_profile numbers."""

    overview: BiographyOverviewOut
    combat_pattern: CombatPatternOut
    bonds: List[BondAllyOut] = Field(default_factory=list)
    notable_moments: List[str] = Field(default_factory=list)
    recent_battles: List[RecentBattleBriefOut] = Field(default_factory=list)
    tactical_reputation_line: str
    temperament_note: str
