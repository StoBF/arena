"""Permit an explicitly typed canonical Raid advertising context only."""
from alembic import op
import sqlalchemy as sa

revision = "0050_raid_sponsorship_context"
down_revision = "0049_mvp_raid_single_boss"
branch_labels = None
depends_on = None

OLD_CONDITION = "context IN ('hub','auction','hero_generation','healing','match')"
CONDITION = "context IN ('hub','auction','hero_generation','healing','match','raid') AND (context <> 'raid' OR (room_id IS NULL AND context_key ~ '^raid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))"
RAID_PLACEMENTS = ("raid_room_card", "raid_arena_wall", "raid_result_credit", "raid_replay_overlay")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("The source migration chain requires explicitly selected PostgreSQL")
    op.drop_constraint("ck_sponsor_context", "sponsor_context_bindings", type_="check")
    op.create_check_constraint("ck_sponsor_context", "sponsor_context_bindings", CONDITION)
    table = sa.table("sponsor_placements", sa.column("code", sa.String()), sa.column("surface", sa.String()),
        sa.column("formats", sa.JSON()), sa.column("display_rules", sa.JSON()),
        sa.column("fallback", sa.String()), sa.column("max_concurrent", sa.Integer()))
    rules = {"aspect_ratio": "4:1", "max_width": 1024, "max_height": 256,
        "max_texture_bytes": 524288, "animation": False, "cover_gameplay": False, "disclosure_required": True}
    op.bulk_insert(table, [dict(code=code, surface="arena_venue" if code == "raid_arena_wall" else code,
        formats=["image", "text"], display_rules=rules, fallback="arena_neutral_v1", max_concurrent=1)
        for code in RAID_PLACEMENTS])


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT id FROM sponsor_context_bindings WHERE context='raid' LIMIT 1")).first():
        raise RuntimeError("Cannot discard durable canonical Raid sponsorship history")
    # Do not silently discard campaign references to the four added placements.
    for code in RAID_PLACEMENTS:
        if bind.execute(sa.text("SELECT id FROM sponsor_campaigns WHERE CAST(placement_codes AS jsonb) ? :code LIMIT 1"), {"code": code}).first():
            raise RuntimeError("Cannot discard configured Raid campaign placements")
    for code in RAID_PLACEMENTS:
        bind.execute(sa.text("DELETE FROM sponsor_placements WHERE code=:code"), {"code": code})
    op.drop_constraint("ck_sponsor_context", "sponsor_context_bindings", type_="check")
    op.create_check_constraint("ck_sponsor_context", "sponsor_context_bindings", OLD_CONDITION)
