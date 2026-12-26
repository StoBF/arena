import importlib
import os
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa


@pytest.fixture(params=["sqlite", "postgresql"])
def receipt_connection(request, tmp_path):
    if request.param == "postgresql":
        url = sa.make_url(os.environ["DATABASE_URL"])
        if url.get_backend_name() != "postgresql":
            pytest.skip("PostgreSQL migration requires an isolated PostgreSQL test database")
        assert url.database.endswith("_test")
        engine = sa.create_engine(url.set(drivername="postgresql+psycopg2"))
    else:
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'chat_migration_test.sqlite'}")
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                if request.param == "postgresql":
                    schema = "chat_migration_" + uuid4().hex
                    connection.execute(sa.schema.CreateSchema(schema))
                    connection.execute(sa.text(f'SET LOCAL search_path TO "{schema}"'))
                else:
                    connection.execute(sa.text("PRAGMA foreign_keys=ON"))
                yield connection
            finally:
                # PostgreSQL DDL and fixtures stay in this rollback-only schema.
                transaction.rollback()
    finally:
        engine.dispose()


def test_private_receipt_migration_preserves_legacy_rows_and_roundtrips(receipt_connection, monkeypatch):
    migration = importlib.import_module("migrations.versions.0035_private_chat_receipts")
    connection = receipt_connection
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.Integer, primary_key=True))
    sa.Table("chat_messages", metadata, sa.Column("id", sa.Integer, primary_key=True))
    pending = sa.Table("offline_messages", metadata,
                       sa.Column("id", sa.Integer, primary_key=True),
                       sa.Column("sender_id", sa.Integer, sa.ForeignKey("users.id")),
                       sa.Column("recipient_id", sa.Integer, sa.ForeignKey("users.id")),
                       sa.Column("text", sa.String, nullable=False),
                       sa.Column("delivered", sa.Boolean, default=False))
    metadata.create_all(connection)
    connection.execute(metadata.tables["users"].insert(), [{"id": 10}, {"id": 20}])
    connection.execute(pending.insert().values(id=1, sender_id=10, recipient_id=20, text="legacy", delivered=False))
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    migration.upgrade()
    migration.upgrade()
    inspector = sa.inspect(connection)
    assert "chat_message_id" in {column["name"] for column in inspector.get_columns("offline_messages")}
    assert {index["name"] for index in inspector.get_indexes("offline_messages")} == {
        "uq_offline_chat_message", "ix_offline_recipient_unread"
    }
    receipt_fk = next(fk for fk in inspector.get_foreign_keys("offline_messages") if fk["name"] == "fk_offline_chat_message")
    assert receipt_fk["options"].get("ondelete") == "CASCADE"
    assert connection.execute(sa.text("SELECT text, chat_message_id, delivered FROM offline_messages")).one() == ("legacy", None, False)
    messages = metadata.tables["chat_messages"]
    receipts = sa.Table("offline_messages", sa.MetaData(), autoload_with=connection)
    connection.execute(messages.insert().values(id=10))
    connection.execute(receipts.insert().values(id=2, text="linked", chat_message_id=10))
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(receipts.insert().values(id=3, text="duplicate", chat_message_id=10))
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(receipts.insert().values(id=4, text="invalid", chat_message_id=999))
    connection.execute(messages.delete().where(messages.c.id == 10))
    assert connection.execute(sa.select(receipts.c.id)).scalars().all() == [1]
    migration.downgrade()
    assert "chat_message_id" not in {column["name"] for column in sa.inspect(connection).get_columns("offline_messages")}
    assert connection.execute(sa.text("SELECT text, delivered FROM offline_messages")).one() == ("legacy", False)
    migration.upgrade()
