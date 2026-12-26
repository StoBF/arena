"""Bound execution by canonical arena; preserve all historical job/result rows."""
from alembic import op
import sqlalchemy as sa

revision = "0054_bounded_arena_scheduling"
down_revision = "0053_recipe_widget_policy"
branch_labels = None
depends_on = None


def upgrade():
    from migrations.legacy_finality import prepare_arena_slots
    prepare_arena_slots(op.get_bind())
    op.add_column("combat_execution_jobs", sa.Column("arena_key", sa.String(128), nullable=True))
    op.add_column("combat_execution_jobs", sa.Column("eligible_at", sa.DateTime(timezone=True),
                                                   nullable=False, server_default=sa.text("clock_timestamp()")))
    # The old terminal-row trigger compares the entire record. Temporarily
    # disable only that trigger under this transaction's exclusive DDL lock so
    # adding infrastructure metadata can backfill historical terminal rows.
    # Every original column remains byte-for-byte unchanged; failure rolls the
    # trigger state and DDL back together. Drain workers before any migration.
    op.execute("ALTER TABLE combat_execution_jobs DISABLE TRIGGER combat_execution_job_invariants")
    op.execute("UPDATE combat_execution_jobs SET arena_key = payload->'initial_state'->>'arena_id'")
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE combat_execution_jobs ENABLE TRIGGER combat_execution_job_invariants")
    op.alter_column("combat_execution_jobs", "arena_key", nullable=False)
    op.create_index("uq_execution_active_arena", "combat_execution_jobs", ["arena_key"], unique=True,
                    postgresql_where=sa.text("state IN ('LEASED','RUNNING','RESULT_READY')"))
    op.execute("""CREATE FUNCTION execution_arena_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.arena_key IS DISTINCT FROM (NEW.payload->'initial_state'->>'arena_id')
        OR (TG_OP = 'UPDATE' AND (NEW.arena_key, NEW.eligible_at) IS DISTINCT FROM (OLD.arena_key, OLD.eligible_at))
      THEN RAISE EXCEPTION 'immutable arena scheduling identity' USING ERRCODE='23514'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER execution_arena_identity_guard BEFORE INSERT OR UPDATE ON combat_execution_jobs FOR EACH ROW EXECUTE FUNCTION execution_arena_identity_guard()")


def downgrade():
    op.execute("DROP TRIGGER execution_arena_identity_guard ON combat_execution_jobs")
    op.execute("DROP FUNCTION execution_arena_identity_guard()")
    op.drop_index("uq_execution_active_arena", table_name="combat_execution_jobs")
    op.drop_column("combat_execution_jobs", "eligible_at")
    op.drop_column("combat_execution_jobs", "arena_key")
