from sqlalchemy import (
    Column, Integer, String, Float, Boolean, ForeignKey, DateTime, Enum,
    JSON, Numeric, CheckConstraint, UniqueConstraint, Index, text,
)
from sqlalchemy.orm import relationship
from app.database.models.raid_boss import RaidBoss
from app.database.models.models import Base
from app.core.time import utcnow_naive

class CraftRecipe(Base):
    __tablename__ = "craft_recipes"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    item_type = Column(String, nullable=False)
    grade = Column(Integer)
    boss_id = Column(Integer, ForeignKey("raid_bosses.id"), nullable=True)
    drop_chance = Column(Float)
    craft_time_sec = Column(Integer)
    result_item_id = Column(Integer, ForeignKey("items.id"), nullable=True)
    craft_policy = Column(JSON, nullable=True)
    resources = relationship("CraftRecipeResource", back_populates="recipe", cascade="all, delete-orphan")
    boss = relationship("RaidBoss", back_populates="recipes")
    result_item = relationship("Item", foreign_keys=[result_item_id])

class CraftRecipeResource(Base):
    __tablename__ = "craft_recipe_resources"
    id = Column(Integer, primary_key=True)
    recipe_id = Column(Integer, ForeignKey("craft_recipes.id"), nullable=False)
    resource_id = Column(Integer, ForeignKey("resources.id"), nullable=False)
    # New: inventory grid consumes Item templates (`items.id`), not `resources.id`.
    # We keep `resource_id` for backward compatibility / seeded data,
    # but the authoritative craft deduction should use `item_template_id` when present.
    item_template_id = Column(Integer, ForeignKey("items.id"), nullable=True)
    quantity = Column(Integer, nullable=False)
    type = Column(String(8), nullable=False)  # 'pvp' або 'pve'
    recipe = relationship("CraftRecipe", back_populates="resources")
    resource = relationship("GameResource")
    item_template = relationship("Item")

class CraftedItem(Base):
    __tablename__ = "crafted_items"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    result_item_id = Column(Integer, ForeignKey("items.id"), nullable=True)
    item_type = Column(String)
    grade = Column(Integer)
    is_mutated = Column(Boolean, default=False)
    outcome = Column(String(16), nullable=False, default="success", server_default="success")
    recipe_id = Column(Integer, ForeignKey("craft_recipes.id"), nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    output_item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=True, unique=True)
    source_craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=True, unique=True)
    disenchant_at = Column(DateTime, nullable=True)
    item = relationship("Item")
    recipe = relationship("CraftRecipe")

class CraftQueue(Base):
    __tablename__ = "craft_queue"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    recipe_id = Column(Integer, ForeignKey("craft_recipes.id", ondelete="RESTRICT"), nullable=False)
    ready_at = Column(DateTime, nullable=True)  # legacy compatibility projection
    outcome = Column(String(16), nullable=True)
    operation_key = Column(String(128), nullable=True)
    request_fingerprint = Column(String(128), nullable=True)
    queue_version = Column(Integer, nullable=False, default=1, server_default="1")
    status = Column(String(32), nullable=False, default="PENDING", server_default="PENDING", index=True)
    recipe_version = Column(String(64), nullable=False, default="catalog_v1", server_default="catalog_v1")
    recipe_policy_code = Column(String(64), nullable=False, default="canonical_craft_v1", server_default="canonical_craft_v1")
    # Keep DDL portable for the SQLite metadata fixtures as well as PostgreSQL.
    # JSON columns coerce these string literals to JSON on both dialects; the
    # PostgreSQL-only ``::jsonb`` cast breaks ``Base.metadata.create_all`` in
    # the isolated SQLite service tests.
    recipe_snapshot = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    input_snapshot = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    output_snapshot = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    resource_cost_snapshot = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    started_at = Column(DateTime, nullable=True)
    completes_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0, server_default="0")
    max_attempts = Column(Integer, nullable=False, default=5, server_default="5")
    next_attempt_at = Column(DateTime, nullable=True)
    retry_exhausted_at = Column(DateTime, nullable=True)
    failure_classification = Column(String(32), nullable=True)
    last_failure_at = Column(DateTime, nullable=True)
    failure_history = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    claim_owner = Column(String(128), nullable=True)
    claim_acquired_at = Column(DateTime, nullable=True)
    claim_expires_at = Column(DateTime, nullable=True)
    failure_code = Column(String(64), nullable=True)
    failure_detail = Column(String(512), nullable=True)

    __table_args__ = (
        Index("ix_craft_queue_operation_key", "user_id", "operation_key", unique=True),
        CheckConstraint("queue_version >= 1", name="ck_craft_queue_version_positive"),
        CheckConstraint("max_attempts >= 1", name="ck_craft_queue_max_attempts_positive"),
        CheckConstraint("status IN ('PENDING','IN_PROGRESS','COMPLETION_PENDING','COMPLETED','CANCELLED','FAILED_RETRYABLE','FAILED_TERMINAL','QUARANTINED')", name="ck_craft_queue_status"),
    )


class CraftInputReservation(Base):
    """Immutable relation between one craft job and one physical input."""

    __tablename__ = "craft_input_reservations"
    id = Column(Integer, primary_key=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False, index=True)
    requested_item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False)
    reserved_item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    quantity = Column(Integer, nullable=False)
    expected_version = Column(Integer, nullable=False)
    state = Column(String(16), nullable=False, default="RESERVED", server_default="RESERVED")
    source_stack_split = Column(Boolean, nullable=False, default=False, server_default="false")
    consumed_at = Column(DateTime, nullable=True)
    released_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        UniqueConstraint("craft_job_id", "reserved_item_instance_id", name="uq_craft_input_job_instance"),
        CheckConstraint("quantity > 0", name="ck_craft_input_quantity_positive"),
        CheckConstraint("state IN ('RESERVED','CONSUMED','RELEASED')", name="ck_craft_input_state"),
        Index("uq_craft_input_active_item", "reserved_item_instance_id", unique=True, postgresql_where=text("state = 'RESERVED'"), sqlite_where=text("state = 'RESERVED'")),
    )


class CraftOutput(Base):
    """Physical output provenance; one row per materialized output instance."""

    __tablename__ = "craft_outputs"
    id = Column(Integer, primary_key=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False, index=True)
    output_index = Column(Integer, nullable=False)
    item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False, unique=True)
    template_item_id = Column(Integer, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    quantity = Column(Integer, nullable=False, default=1, server_default="1")
    location_type = Column(String(16), nullable=False, default="WAREHOUSE", server_default="WAREHOUSE")
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        UniqueConstraint("craft_job_id", "output_index", name="uq_craft_output_job_index"),
        CheckConstraint("quantity > 0", name="ck_craft_output_quantity_positive"),
        CheckConstraint("location_type IN ('WAREHOUSE','OVERFLOW')", name="ck_craft_output_location"),
    )


class CraftCompletionJournal(Base):
    """Exactly-once completion effect for a queue job."""

    __tablename__ = "craft_completion_journal"
    id = Column(Integer, primary_key=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False, unique=True)
    operation_key = Column(String(128), nullable=False)
    status = Column(String(16), nullable=False, default="COMPLETED", server_default="COMPLETED")
    output_count = Column(Integer, nullable=False, default=0, server_default="0")
    attempt_count = Column(Integer, nullable=False, default=1, server_default="1")
    completed_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))
    failure_code = Column(String(64), nullable=True)
    failure_detail = Column(String(512), nullable=True)


class CraftResourceEffect(Base):
    """Immutable aggregate-resource effect record (when a catalog uses one)."""

    __tablename__ = "craft_resource_effects"
    id = Column(Integer, primary_key=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    resource_id = Column(Integer, ForeignKey("resources.id", ondelete="RESTRICT"), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    effect_type = Column(String(16), nullable=False)
    effect_key = Column(String(160), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))


class CraftDisenchantJournal(Base):
    """Physical-instance disenchant history and idempotency boundary."""

    __tablename__ = "craft_disenchant_journal"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    source_item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False, unique=True)
    operation_key = Column(String(128), nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "operation_key", name="uq_craft_disenchant_actor"),)
    policy_code = Column(String(64), nullable=False, default="recipe_inputs_half_v1", server_default="recipe_inputs_half_v1")
    output_snapshot = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    status = Column(String(16), nullable=False, default="COMPLETED", server_default="COMPLETED")
    completed_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))


class CraftOutbox(Base):
    """Transactional notification outbox for craft lifecycle events."""

    __tablename__ = "craft_outbox"
    id = Column(Integer, primary_key=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    event_type = Column(String(48), nullable=False)
    business_key = Column(String(160), nullable=False, unique=True)
    payload = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    state = Column(String(16), nullable=False, default="PENDING", server_default="PENDING", index=True)
    lease_owner = Column(String(128), nullable=True)
    lease_acquired_at = Column(DateTime, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    next_attempt_at = Column(DateTime, nullable=True)
    max_attempts = Column(Integer, nullable=False, default=10, server_default="10")
    dead_letter_reason = Column(String(512), nullable=True)
    publish_timeout_ms = Column(Integer, nullable=False, default=5000, server_default="5000")
    delivered_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    last_error = Column(String(512), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        CheckConstraint("state IN ('PENDING','IN_FLIGHT','DELIVERED','DEAD_LETTER')", name="ck_craft_outbox_state"),
        CheckConstraint("max_attempts >= 1", name="ck_craft_outbox_max_attempts_positive"),
    )


class CraftAdminAction(Base):
    """Audited idempotency boundary for typed operator commands."""

    __tablename__ = "craft_admin_actions"
    id = Column(Integer, primary_key=True)
    action_key = Column(String(160), nullable=False)
    __table_args__ = (UniqueConstraint("actor_user_id", "action_type", "action_key", name="uq_craft_admin_actor_action"),)
    action_type = Column(String(32), nullable=False)
    target_id = Column(Integer, nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String(16), nullable=False, default="COMPLETED", server_default="COMPLETED")
    result_snapshot = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, server_default=text("CURRENT_TIMESTAMP"))

class LearnedCraftRecipe(Base):
    __tablename__ = "learned_craft_recipes"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    recipe_id = Column(Integer, ForeignKey("craft_recipes.id", ondelete="RESTRICT"), primary_key=True)
    source_item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=True)
    registered_at = Column(DateTime, nullable=False, default=utcnow_naive)
