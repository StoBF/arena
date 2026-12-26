"""Allow one explicitly marked local nonfatal boss in the existing catalogue."""
from alembic import op
import sqlalchemy as sa

revision = "0049_mvp_raid_single_boss"
down_revision = "0048_hero_market_commands"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_raid_catalog_publication_boss_count"
CONDITION = 'boss_count = 9 OR (boss_count = 1 AND COALESCE(CAST(policy_snapshot AS jsonb)->\'local_profile\' = CAST(\'{"absorption": false,"boss_progression": false,"currency_rewards": false,"nonfatal": true,"permanent_death": false,"profile":"mvp_raid_nonfatal_v1","version": 1}\' AS jsonb), FALSE))'


def upgrade():
    # Same table, same constraint identity, atomic PostgreSQL DDL. Nine-boss
    # catalogues retain their original path; other one-boss markers fail closed.
    op.drop_constraint(CONSTRAINT, "raid_catalog_publications", type_="check")
    op.create_check_constraint(CONSTRAINT, "raid_catalog_publications", CONDITION)


def downgrade():
    if op.get_bind().execute(sa.text("SELECT id FROM raid_catalog_publications WHERE boss_count <> 9 LIMIT 1")).first():
        raise RuntimeError("Cannot discard durable local single-boss publications")
    op.drop_constraint(CONSTRAINT, "raid_catalog_publications", type_="check")
    op.create_check_constraint(CONSTRAINT, "raid_catalog_publications", "boss_count = 9")
