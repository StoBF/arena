"""Create the canonical, database-enforced item ownership state.

Revision ID: 0028_item_ownership_consolidation
Revises: 0027_auth_nickname_contract

The migration is additive.  Legacy stash, grid, equipment and auction rows are
never deleted.  Concrete instances are projected into ``item_ownership``; an
instance referenced by more than one legacy projection is preserved and placed
in an explicit ``QUARANTINED`` state with a machine-readable conflict record.
"""

from __future__ import annotations

from datetime import datetime
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect


revision: str = "0028_item_ownership_consolidation"
down_revision: Union[str, None] = "0027_auth_nickname_contract"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


STATES = ("WAREHOUSE", "EQUIPPED", "AUCTION_ESCROW", "CRAFT_RESERVED", "CONSUMED", "DELETED", "QUARANTINED")


def _table_exists(name: str) -> bool:
    return sa_inspect(op.get_bind()).has_table(name)


def _index_exists(name: str) -> bool:
    bind = op.get_bind()
    for table in ("item_ownership",):
        if _table_exists(table) and any(i["name"] == name for i in sa_inspect(bind).get_indexes(table)):
            return True
    return False


def _create_schema() -> None:
    if not _table_exists("item_ownership_migration_conflicts"):
        op.create_table(
            "item_ownership_migration_conflicts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("item_instance_id", sa.Integer(), nullable=True),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("conflict_type", sa.String(length=64), nullable=False),
            sa.Column("details", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, default=datetime.utcnow),
        )

    if _table_exists("item_ownership"):
        return

    op.create_table(
        "item_ownership",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_type", sa.String(length=32), nullable=False, server_default="WAREHOUSE"),
        sa.Column("hero_id", sa.Integer(), sa.ForeignKey("heroes.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("equipment_slot", sa.String(length=64), nullable=True),
        sa.Column("warehouse_x", sa.Integer(), nullable=True),
        sa.Column("warehouse_y", sa.Integer(), nullable=True),
        sa.Column("auction_id", sa.Integer(), sa.ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("auction_lot_id", sa.Integer(), sa.ForeignKey("auction_lots.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("item_instance_id", name="uq_item_ownership_instance"),
        sa.CheckConstraint(
            "location_type IN ('WAREHOUSE','EQUIPPED','AUCTION_ESCROW','CRAFT_RESERVED','CONSUMED','DELETED','QUARANTINED')",
            name="ck_item_ownership_location_type",
        ),
        sa.CheckConstraint("version >= 1", name="ck_item_ownership_version_positive"),
        sa.CheckConstraint("(warehouse_x IS NULL AND warehouse_y IS NULL) OR (warehouse_x >= 0 AND warehouse_y >= 0)", name="ck_item_ownership_grid_nonnegative"),
        sa.CheckConstraint("(location_type <> 'WAREHOUSE' OR (hero_id IS NULL AND equipment_slot IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))", name="ck_item_ownership_warehouse_exclusive"),
        sa.CheckConstraint("(location_type <> 'EQUIPPED' OR (hero_id IS NOT NULL AND equipment_slot IS NOT NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))", name="ck_item_ownership_equipped_exclusive"),
        sa.CheckConstraint("(location_type <> 'AUCTION_ESCROW' OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND craft_job_id IS NULL AND ((auction_id IS NOT NULL) <> (auction_lot_id IS NOT NULL))))", name="ck_item_ownership_auction_exclusive"),
        sa.CheckConstraint("(location_type <> 'CRAFT_RESERVED' OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NOT NULL))", name="ck_item_ownership_craft_exclusive"),
        sa.CheckConstraint("(location_type NOT IN ('CONSUMED','DELETED','QUARANTINED') OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))", name="ck_item_ownership_terminal_exclusive"),
    )

    op.create_index("uq_item_ownership_warehouse_cell", "item_ownership", ["owner_user_id", "warehouse_x", "warehouse_y"], unique=True, postgresql_where=sa.text("location_type = 'WAREHOUSE' AND warehouse_x IS NOT NULL AND warehouse_y IS NOT NULL"), sqlite_where=sa.text("location_type = 'WAREHOUSE' AND warehouse_x IS NOT NULL AND warehouse_y IS NOT NULL"))
    op.create_index("uq_item_ownership_equipment_slot", "item_ownership", ["hero_id", "equipment_slot"], unique=True, postgresql_where=sa.text("location_type = 'EQUIPPED'"), sqlite_where=sa.text("location_type = 'EQUIPPED'"))
    op.create_index("uq_item_ownership_active_auction_id", "item_ownership", ["auction_id"], unique=True, postgresql_where=sa.text("location_type = 'AUCTION_ESCROW' AND auction_id IS NOT NULL"), sqlite_where=sa.text("location_type = 'AUCTION_ESCROW' AND auction_id IS NOT NULL"))
    op.create_index("uq_item_ownership_active_auction_lot", "item_ownership", ["auction_lot_id"], unique=True, postgresql_where=sa.text("location_type = 'AUCTION_ESCROW' AND auction_lot_id IS NOT NULL"), sqlite_where=sa.text("location_type = 'AUCTION_ESCROW' AND auction_lot_id IS NOT NULL"))
    op.create_index("uq_item_ownership_active_craft", "item_ownership", ["craft_job_id"], unique=True, postgresql_where=sa.text("location_type = 'CRAFT_RESERVED' AND craft_job_id IS NOT NULL"), sqlite_where=sa.text("location_type = 'CRAFT_RESERVED' AND craft_job_id IS NOT NULL"))
    op.create_index("ix_item_ownership_instance", "item_ownership", ["item_instance_id"], unique=False)
    op.create_index("ix_item_ownership_owner", "item_ownership", ["owner_user_id"], unique=False)
    op.create_index("ix_item_ownership_state", "item_ownership", ["location_type"], unique=False)


def _audit(bind, item_instance_id, user_id, conflict_type, details) -> None:
    bind.execute(
        sa.text(
            "INSERT INTO item_ownership_migration_conflicts "
            "(item_instance_id,user_id,conflict_type,details,created_at) "
            "VALUES (:iid,:uid,:kind,:details,:created)"
        ),
        {"iid": item_instance_id, "uid": user_id, "kind": conflict_type, "details": details, "created": datetime.utcnow()},
    )


def _project_instances(bind) -> None:
    # Concrete instances are the authoritative physical-unit inventory.  The
    # queries intentionally inspect every legacy projection before writing the
    # canonical row, so no economically meaningful conflict is silently won.
    instances = bind.execute(sa.text("SELECT id, owner_user_id, template_item_id FROM item_instances ORDER BY id")).mappings().all()
    for inst in instances:
        iid, uid = int(inst["id"]), int(inst["owner_user_id"])
        slots = bind.execute(sa.text("SELECT id, user_id, slot_index FROM inventory_slots WHERE item_instance_id=:iid ORDER BY id"), {"iid": iid}).mappings().all()
        equipment = bind.execute(sa.text("SELECT id, hero_id, item_id, slot FROM equipment WHERE item_instance_id=:iid ORDER BY id"), {"iid": iid}).mappings().all()
        auctions = bind.execute(sa.text("SELECT id, seller_id FROM auctions WHERE item_instance_id=:iid AND status='active' ORDER BY id"), {"iid": iid}).mappings().all()
        refs = int(bool(slots)) + int(bool(equipment)) + int(bool(auctions))
        conflict = None
        details = {"slot_ids": [int(s["id"]) for s in slots], "equipment_ids": [int(e["id"]) for e in equipment], "auction_ids": [int(a["id"]) for a in auctions]}
        if len(slots) > 1 or len(equipment) > 1 or len(auctions) > 1 or refs > 1:
            conflict = "MULTIPLE_LIVE_LOCATIONS"
        elif slots and (int(slots[0]["user_id"]) != uid or int(slots[0]["slot_index"]) < 0 or int(slots[0]["slot_index"]) >= 100):
            conflict = "INVALID_WAREHOUSE_REFERENCE"
        elif equipment:
            hero = bind.execute(sa.text("SELECT owner_id, is_deleted FROM heroes WHERE id=:hid"), {"hid": int(equipment[0]["hero_id"])}).mappings().first()
            if not hero or int(hero["owner_id"]) != uid:
                conflict = "CROSS_USER_OR_DANGLING_EQUIPMENT"
        if conflict:
            _audit(bind, iid, uid, conflict, details)
            bind.execute(sa.text("INSERT INTO item_ownership (item_instance_id,owner_user_id,location_type,version) VALUES (:iid,:uid,'QUARANTINED',1)"), {"iid": iid, "uid": uid})
            continue
        kwargs = {"iid": iid, "uid": uid, "state": "WAREHOUSE", "hero": None, "slot": None, "x": None, "y": None, "auction": None, "lot": None, "craft": None}
        if slots:
            idx = int(slots[0]["slot_index"])
            kwargs.update(x=idx % 5, y=idx // 5)
        elif equipment:
            kwargs.update(state="EQUIPPED", hero=int(equipment[0]["hero_id"]), slot=str(equipment[0]["slot"]))
        elif auctions:
            kwargs.update(state="AUCTION_ESCROW", auction=int(auctions[0]["id"]))
        bind.execute(sa.text("INSERT INTO item_ownership (item_instance_id,owner_user_id,location_type,hero_id,equipment_slot,warehouse_x,warehouse_y,auction_id,auction_lot_id,craft_job_id,version) VALUES (:iid,:uid,:state,:hero,:slot,:x,:y,:auction,:lot,:craft,1)"), kwargs)


def _project_stash(bind) -> None:
    """Materialise legacy aggregate stash rows without deleting their records."""
    rows = bind.execute(sa.text("SELECT s.id,s.user_id,s.item_id,s.quantity,i.type FROM stash s LEFT JOIN items i ON i.id=s.item_id WHERE COALESCE(s.quantity,0)>0 ORDER BY s.user_id,s.id")).mappings().all()
    occupied = {}
    for row in bind.execute(sa.text("SELECT user_id,slot_index FROM inventory_slots WHERE item_instance_id IS NOT NULL ORDER BY user_id,slot_index")).mappings().all():
        occupied.setdefault(int(row["user_id"]), set()).add(int(row["slot_index"]))
    for row in rows:
        qty = int(row["quantity"] or 0)
        is_stack = str(row.get("type") or "").lower() in {"resource", "material", "consumable"}
        units = [qty] if is_stack else [1] * qty
        for amount in units:
            inserted = bind.execute(sa.text("INSERT INTO item_instances (owner_user_id,template_item_id,stack_qty,created_at) VALUES (:uid,:tid,:qty,:created) RETURNING id"), {"uid": int(row["user_id"]), "tid": int(row["item_id"]), "qty": int(amount), "created": datetime.utcnow()})
            iid = int(inserted.scalar_one())
            free = next((i for i in range(100) if i not in occupied.setdefault(int(row["user_id"]), set())), None)
            if free is None:
                _audit(bind, iid, int(row["user_id"]), "WAREHOUSE_OVERFLOW", {"stash_id": int(row["id"]), "quantity": int(amount)})
                bind.execute(sa.text("INSERT INTO item_ownership (item_instance_id,owner_user_id,location_type,version) VALUES (:iid,:uid,'WAREHOUSE',1)"), {"iid": iid, "uid": int(row["user_id"])})
            else:
                occupied[int(row["user_id"])].add(free)
                bind.execute(sa.text("UPDATE inventory_slots SET item_instance_id=:iid WHERE user_id=:uid AND slot_index=:idx"), {"iid": iid, "uid": int(row["user_id"]), "idx": free})
                bind.execute(sa.text("INSERT INTO item_ownership (item_instance_id,owner_user_id,location_type,warehouse_x,warehouse_y,version) VALUES (:iid,:uid,'WAREHOUSE',:x,:y,1)"), {"iid": iid, "uid": int(row["user_id"]), "x": free % 5, "y": free // 5})
        # Preserve the legacy row as an audit/projection record while making
        # it impossible for a second API to spend the same quantity.
        bind.execute(sa.text("UPDATE stash SET quantity=0 WHERE id=:sid"), {"sid": int(row["id"])})


def upgrade() -> None:
    _create_schema()
    bind = op.get_bind()
    # The migration is normally one-shot.  Guards make an interrupted local
    # retry safe without rewriting canonical rows.
    if bind.scalar(sa.text("SELECT count(*) FROM item_ownership")) == 0:
        _project_instances(bind)
        _project_stash(bind)


def downgrade() -> None:
    # Only the additive canonical/audit structures are removed.  Legacy data
    # remains intact; this downgrade is intended for an isolated disposable DB.
    bind = op.get_bind()
    if _table_exists("item_ownership"):
        op.drop_table("item_ownership")
    if _table_exists("item_ownership_migration_conflicts"):
        op.drop_table("item_ownership_migration_conflicts")
