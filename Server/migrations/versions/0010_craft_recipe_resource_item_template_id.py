"""Add item_template_id to craft_recipe_resources.

This bridges legacy craft resources (resources.id) to the new inventory grid economy (items.id).
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0010_craft_recipe_resource_item_template_id"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    def _regclass_exists(qualified_name: str) -> bool:
        return bind.execute(sa.text("select to_regclass(:qname) is not null"), {"qname": qualified_name}).scalar() is True

    def _column_exists(table: str, column: str) -> bool:
        return (
            bind.execute(
                sa.text(
                    """
                    select 1
                    from information_schema.columns
                    where table_schema='public'
                      and table_name=:table
                      and column_name=:column
                    limit 1
                    """
                ),
                {"table": table, "column": column},
            ).scalar()
            is not None
        )

    if _regclass_exists("public.craft_recipe_resources") and not _column_exists("craft_recipe_resources", "item_template_id"):
        op.add_column(
            "craft_recipe_resources",
            sa.Column("item_template_id", sa.Integer(), nullable=True),
        )

    if _regclass_exists("public.craft_recipe_resources") and not _regclass_exists("public.ix_craft_recipe_resources_item_template_id"):
        op.create_index(
            "ix_craft_recipe_resources_item_template_id",
            "craft_recipe_resources",
            ["item_template_id"],
        )

    # FK name must be unique in the schema; check pg_constraint via to_regclass is not enough.
    fk_exists = bind.execute(
        sa.text("select 1 from pg_constraint where conname=:n limit 1"),
        {"n": "fk_craft_recipe_resources_item_template_id_items"},
    ).scalar() is not None
    if _regclass_exists("public.craft_recipe_resources") and not fk_exists:
        op.create_foreign_key(
            "fk_craft_recipe_resources_item_template_id_items",
            "craft_recipe_resources",
            "items",
            ["item_template_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    bind = op.get_bind()

    def _regclass_exists(qualified_name: str) -> bool:
        return bind.execute(sa.text("select to_regclass(:qname) is not null"), {"qname": qualified_name}).scalar() is True

    fk_exists = bind.execute(
        sa.text("select 1 from pg_constraint where conname=:n limit 1"),
        {"n": "fk_craft_recipe_resources_item_template_id_items"},
    ).scalar() is not None
    if fk_exists:
        op.drop_constraint(
            "fk_craft_recipe_resources_item_template_id_items",
            "craft_recipe_resources",
            type_="foreignkey",
        )
    if _regclass_exists("public.ix_craft_recipe_resources_item_template_id"):
        op.drop_index("ix_craft_recipe_resources_item_template_id", table_name="craft_recipe_resources")
    if _regclass_exists("public.craft_recipe_resources"):
        # Drop column only if it exists.
        col = bind.execute(
            sa.text(
                """
                select 1
                from information_schema.columns
                where table_schema='public'
                  and table_name='craft_recipe_resources'
                  and column_name='item_template_id'
                limit 1
                """
            )
        ).scalar() is not None
        if col:
            op.drop_column("craft_recipe_resources", "item_template_id")

