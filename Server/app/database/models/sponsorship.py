"""Presentation-only sponsorship storage; never referenced by gameplay authority.

No foreign keys point into combat, heroes, auctions, inventory or accounting.
Room IDs are authorized read-only references, not lifecycle dependencies.
"""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer,
    JSON, String, UniqueConstraint,
)
from app.database.base import Base
from app.core.time import utcnow_naive


class Sponsor(Base):
    __tablename__ = "sponsors"
    id = Column(Integer, primary_key=True)
    code = Column(String(64), nullable=False, unique=True)
    display_name = Column(String(128), nullable=False)
    legal_identity = Column(String(256), nullable=True)
    category = Column(String(32), nullable=False)
    status = Column(String(16), nullable=False, default="active")
    approved_domains = Column(JSON, nullable=False, default=list)
    contact_metadata = Column(JSON, nullable=False, default=dict)
    demo = Column(Boolean, nullable=False, default=False)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (
        CheckConstraint("status IN ('active','paused')", name="ck_sponsor_status"),
        CheckConstraint("category IN ('demo','sports','education','technology','arts')", name="ck_sponsor_category"),
        CheckConstraint("version > 0", name="ck_sponsor_version"),
    )


class SponsorCampaign(Base):
    __tablename__ = "sponsor_campaigns"
    id = Column(Integer, primary_key=True)
    sponsor_id = Column(Integer, ForeignKey("sponsors.id", ondelete="RESTRICT"), nullable=False)
    code = Column(String(64), nullable=False, unique=True)
    name = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="draft")
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    placement_codes = Column(JSON, nullable=False)
    locales = Column(JSON, nullable=False)
    priority = Column(Integer, nullable=False, default=0)
    allocation_policy = Column(String(40), nullable=False, default="deterministic_priority_v1")
    destination_url = Column(String(512), nullable=True)
    contract_reference = Column(String(128), nullable=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (
        CheckConstraint("status IN ('draft','pending_review','approved','active','paused','expired')", name="ck_sponsor_campaign_status"),
        CheckConstraint("ends_at > starts_at", name="ck_sponsor_campaign_period"),
        CheckConstraint("priority BETWEEN 0 AND 100", name="ck_sponsor_campaign_priority"),
        CheckConstraint("allocation_policy = 'deterministic_priority_v1'", name="ck_sponsor_campaign_allocation"),
        CheckConstraint("version > 0", name="ck_sponsor_campaign_version"),
        Index("ix_sponsor_campaign_eligibility", "status", "starts_at", "ends_at"),
    )


class SponsorCreative(Base):
    __tablename__ = "sponsor_creatives"
    id = Column(Integer, primary_key=True)
    campaign_id = Column(Integer, ForeignKey("sponsor_campaigns.id", ondelete="RESTRICT"), nullable=False)
    format = Column(String(16), nullable=False)
    asset_key = Column(String(64), nullable=True)
    width = Column(Integer, nullable=False)
    height = Column(Integer, nullable=False)
    media_type = Column(String(32), nullable=False)
    content_hash = Column(String(64), nullable=False)
    alt_text = Column(String(200), nullable=False)
    text = Column(String(240), nullable=True)
    locale = Column(String(2), nullable=False)
    moderation_status = Column(String(24), nullable=False, default="pending_review")
    review_note = Column(String(512), nullable=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (
        CheckConstraint("format IN ('image','text')", name="ck_sponsor_creative_format"),
        CheckConstraint("locale IN ('en','uk','pl')", name="ck_sponsor_creative_locale"),
        CheckConstraint("moderation_status IN ('pending_review','approved','rejected')", name="ck_sponsor_creative_moderation"),
        CheckConstraint("width BETWEEN 1 AND 1024 AND height BETWEEN 1 AND 512", name="ck_sponsor_creative_dimensions"),
        CheckConstraint("version > 0", name="ck_sponsor_creative_version"),
        Index("ix_sponsor_creative_campaign", "campaign_id", "locale", "moderation_status"),
    )


class SponsorPlacement(Base):
    __tablename__ = "sponsor_placements"
    code = Column(String(48), primary_key=True)
    surface = Column(String(64), nullable=False)
    formats = Column(JSON, nullable=False)
    display_rules = Column(JSON, nullable=False)
    fallback = Column(String(64), nullable=False)
    max_concurrent = Column(Integer, nullable=False, default=1)
    __table_args__ = (CheckConstraint("max_concurrent = 1", name="ck_sponsor_placement_concurrency"),)


class SponsorContextBinding(Base):
    __tablename__ = "sponsor_context_bindings"
    id = Column(Integer, primary_key=True)
    context_key = Column(String(128), nullable=False, unique=True)
    context = Column(String(24), nullable=False)
    room_id = Column(Integer, nullable=True)
    assignments = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (CheckConstraint("context IN ('hub','auction','hero_generation','healing','match','raid') AND (context <> 'raid' OR (room_id IS NULL AND context_key ~ '^raid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))", name="ck_sponsor_context"),)


class SponsorPresentation(Base):
    __tablename__ = "sponsor_presentations"
    id = Column(Integer, primary_key=True)
    nonce_hash = Column(String(64), nullable=False, unique=True)
    subject_hash = Column(String(64), nullable=False)
    binding_id = Column(Integer, ForeignKey("sponsor_context_bindings.id", ondelete="RESTRICT"), nullable=False)
    assignments = Column(JSON, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (
        Index("ix_sponsor_presentation_subject_time", "subject_hash", "created_at"),
        Index("ix_sponsor_presentation_retention", "created_at"),
    )


class SponsorDisplay(Base):
    __tablename__ = "sponsor_displays"
    id = Column(Integer, primary_key=True)
    presentation_id = Column(Integer, ForeignKey("sponsor_presentations.id", ondelete="CASCADE"), nullable=False)
    placement_code = Column(String(48), ForeignKey("sponsor_placements.code", ondelete="RESTRICT"), nullable=False)
    campaign_id = Column(Integer, ForeignKey("sponsor_campaigns.id", ondelete="RESTRICT"), nullable=False)
    creative_id = Column(Integer, ForeignKey("sponsor_creatives.id", ondelete="RESTRICT"), nullable=False)
    validity = Column(String(40), nullable=False, default="untrusted_client_report")
    billable = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
    __table_args__ = (
        UniqueConstraint("presentation_id", "placement_code", name="uq_sponsor_display_nonce_placement"),
        CheckConstraint("validity = 'untrusted_client_report'", name="ck_sponsor_display_validity"),
        CheckConstraint("billable = false", name="ck_sponsor_display_nonbillable"),
    )


class SponsorDailyAggregate(Base):
    __tablename__ = "sponsor_daily_aggregates"
    id = Column(Integer, primary_key=True)
    campaign_id = Column(Integer, ForeignKey("sponsor_campaigns.id", ondelete="RESTRICT"), nullable=False)
    placement_code = Column(String(48), ForeignKey("sponsor_placements.code", ondelete="RESTRICT"), nullable=False)
    day = Column(String(10), nullable=False)
    presentations = Column(Integer, nullable=False, default=0)
    untrusted_displays = Column(Integer, nullable=False, default=0)
    __table_args__ = (
        UniqueConstraint("campaign_id", "placement_code", "day", name="uq_sponsor_daily_aggregate"),
        CheckConstraint("presentations >= 0 AND untrusted_displays >= 0", name="ck_sponsor_aggregate_counts"),
    )


class SponsorAdminAction(Base):
    __tablename__ = "sponsor_admin_actions"
    id = Column(Integer, primary_key=True)
    actor_user_id = Column(Integer, nullable=False)
    action = Column(String(48), nullable=False)
    target_type = Column(String(24), nullable=False)
    target_id = Column(Integer, nullable=False)
    target_version = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)


class SponsorBoardBinding(Base):
    """Immutable presentation assignment, separate from combat and semantic ads."""
    __tablename__ = "sponsor_board_bindings"
    battle_uuid = Column(String(36), primary_key=True)
    arena_id = Column(String(128), nullable=False)
    arena_revision = Column(Integer, nullable=False)
    catalog_version = Column(Integer, nullable=False)
    assignments = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)
