"""Persist immutable physical sponsorship selections outside combat identity."""
from alembic import op

revision = "0056_sponsor_board_bindings"
down_revision = "0055_fixed_coin_betting"
branch_labels = None
depends_on = None

def upgrade():
    from app.database.models.sponsorship import SponsorBoardBinding
    SponsorBoardBinding.__table__.create(op.get_bind())
    op.execute("""CREATE FUNCTION sponsor_board_binding_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'immutable sponsor board binding' USING ERRCODE='23514'; END $$""")
    op.execute("CREATE TRIGGER sponsor_board_binding_immutable BEFORE UPDATE OR DELETE ON sponsor_board_bindings FOR EACH ROW EXECUTE FUNCTION sponsor_board_binding_immutable()")

def downgrade():
    op.execute("DROP TRIGGER sponsor_board_binding_immutable ON sponsor_board_bindings")
    op.execute("DROP FUNCTION sponsor_board_binding_immutable()")
    op.drop_table("sponsor_board_bindings")
