"""Committed scheduling hints; durable jobs and existing fences remain authority."""
from alembic import op

revision = "0045_execution_notifications"
down_revision = "0044_execution_claim_indexes"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Execution notifications require PostgreSQL")
    op.execute("""
        CREATE FUNCTION public.combat_execution_schedule_notify()
        RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            PERFORM pg_catalog.pg_notify('arena_execution_schedule_v1', '');
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER combat_execution_schedule_insert
        AFTER INSERT ON public.combat_execution_jobs
        FOR EACH ROW WHEN (NEW.state IN ('QUEUED','RETRY_PENDING'))
        EXECUTE FUNCTION public.combat_execution_schedule_notify()
    """)
    op.execute("""
        CREATE TRIGGER combat_execution_schedule_transition
        AFTER UPDATE OF state ON public.combat_execution_jobs
        FOR EACH ROW WHEN (
            OLD.state IS DISTINCT FROM NEW.state AND (
                NEW.state IN ('QUEUED','RETRY_PENDING') OR
                (OLD.state IN ('LEASED','RUNNING','RESULT_READY') AND
                 NEW.state NOT IN ('LEASED','RUNNING','RESULT_READY'))
            )
        )
        EXECUTE FUNCTION public.combat_execution_schedule_notify()
    """)


def downgrade():
    # Remove only these advisory hints. No job, attempt, lease, index or fence
    # is changed; the legacy polling path remains usable at revision0044.
    op.execute("DROP TRIGGER combat_execution_schedule_transition ON public.combat_execution_jobs")
    op.execute("DROP TRIGGER combat_execution_schedule_insert ON public.combat_execution_jobs")
    op.execute("DROP FUNCTION public.combat_execution_schedule_notify()")
