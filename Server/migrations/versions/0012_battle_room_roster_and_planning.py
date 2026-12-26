"""Battle room: hero rosters + planning deadline.

team_a_ids / team_b_ids remain player user ids for ready/rewards.
team_a_hero_ids / team_b_hero_ids hold the actual hero ids used in simulation.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0012_battle_room_roster_and_planning"
down_revision = "0010_craft_recipe_resource_item_template_id"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    dialect = bind.dialect.name
    json_empty = sa.text("'[]'::json") if dialect == "postgresql" else sa.text("'[]'")
    if not _column_exists("battle_rooms", "team_a_hero_ids"):
        op.add_column(
            "battle_rooms",
            sa.Column(
                "team_a_hero_ids",
                sa.JSON(),
                nullable=False,
                server_default=json_empty,
            ),
        )
    if not _column_exists("battle_rooms", "team_b_hero_ids"):
        op.add_column(
            "battle_rooms",
            sa.Column(
                "team_b_hero_ids",
                sa.JSON(),
                nullable=False,
                server_default=json_empty,
            ),
        )
    if not _column_exists("battle_rooms", "planning_ends_at"):
        op.add_column("battle_rooms", sa.Column("planning_ends_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    if _column_exists("battle_rooms", "planning_ends_at"):
        op.drop_column("battle_rooms", "planning_ends_at")
    if _column_exists("battle_rooms", "team_b_hero_ids"):
        op.drop_column("battle_rooms", "team_b_hero_ids")
    if _column_exists("battle_rooms", "team_a_hero_ids"):
        op.drop_column("battle_rooms", "team_a_hero_ids")
