"""R1 PostgreSQL integration gates. No ORM create_all or SQLite substitute.

Set ARENA_BOOTSTRAP_ADMIN_URL to an explicitly provisioned disposable control
database, and ARENA_TEST_DATABASE_URL to a separate migrated disposable runtime
database for the repository conftest. Both must end in _test. Never use arena_test.
Each database made here has a UUID name and is dropped only by its owning fixture.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.migration_assertions import current_source_head
from tests.database_isolation import disposable_database_url

SERVER = Path(__file__).resolve().parents[1]
PRIOR = "0034_canonical_raid_contribution_reward"
EXPECTED_HEAD = "0037_legacy_healing_foundation"


def _guard_admin(raw):
    try:
        disposable_database_url(raw, postgres_only=True)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from exc
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or not (url.database or "").endswith("_test") or url.database == "arena_test":
        raise ValueError("Bootstrap tests require an explicit disposable PostgreSQL control database ending _test (not arena_test)")
    return url.set(drivername="postgresql+psycopg2")


def _upgrade(url, revision="head", *, succeeds=True):
    env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False), APP_ENV="testing")
    result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=SERVER,
                            env=env, capture_output=True, text=True, timeout=120)
    if succeeds:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, "Expected explicit migration rejection"
    return result


@pytest.fixture(scope="module")
def databases():
    raw = os.environ.get("ARENA_BOOTSTRAP_ADMIN_URL")
    if not raw:
        raise RuntimeError("Set ARENA_BOOTSTRAP_ADMIN_URL to an isolated PostgreSQL control database")
    admin_url = _guard_admin(raw)
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    created = []

    def create():
        name = "r1_" + uuid4().hex + "_test"
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        created.append(name)
        url = admin_url.set(database=name)
        with create_engine(url).connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")) == 0
        return url

    yield create
    for name in created:
        assert re.fullmatch(r"r1_[0-9a-f]{32}_test", name)
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
    admin.dispose()


def _schema(connection):
    queries = {
        "columns": """SELECT table_name,column_name,ordinal_position,data_type,udt_name,
          character_maximum_length,numeric_precision,numeric_scale,is_nullable,column_default
          FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position""",
        "constraints": """SELECT c.relname AS table_name,x.conname,x.contype,
          pg_get_constraintdef(x.oid) AS definition,x.convalidated
          FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid
          JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' ORDER BY c.relname,x.conname""",
        "indexes": "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY tablename,indexname",
        "enums": """SELECT t.typname,e.enumlabel,e.enumsortorder FROM pg_type t
          JOIN pg_enum e ON t.oid=e.enumtypid JOIN pg_namespace n ON n.oid=t.typnamespace
          WHERE n.nspname='public' ORDER BY t.typname,e.enumsortorder""",
    }
    return {key: [dict(row) for row in connection.execute(text(sql)).mappings()] for key, sql in queries.items()}


def _seed(connection):
    seller = connection.scalar(text("INSERT INTO users(username,email,balance,reserved,role) VALUES ('r1seller','r1seller@example.com',1000,0,'user') RETURNING id"))
    buyer = connection.scalar(text("INSERT INTO users(username,email,balance,reserved,role) VALUES ('r1buyer','r1buyer@example.com',500,37.25,'user') RETURNING id"))
    item = connection.scalar(text("INSERT INTO items(name,type,slot_type) VALUES ('R1 item','equipment','weapon') RETURNING id"))
    instance = connection.scalar(text("INSERT INTO item_instances(owner_user_id,template_item_id,stack_qty,created_at) VALUES (:owner,:item,1,CURRENT_TIMESTAMP) RETURNING id"), dict(owner=seller,item=item))
    auction = connection.scalar(text("""INSERT INTO auctions(item_id,item_instance_id,seller_id,start_price,current_price,end_time,quantity,status)
        VALUES (:item,:instance,:seller,10,37.25,CURRENT_TIMESTAMP+interval '1 day',1,'active') RETURNING id"""),dict(item=item,instance=instance,seller=seller))
    bid = connection.scalar(text("""INSERT INTO bids(auction_id,bidder_id,amount,reserved_amount,is_winning,request_id)
        VALUES (:auction,:buyer,37.25,37.25,true,'r1-preservation-bid') RETURNING id"""),dict(auction=auction,buyer=buyer))
    connection.execute(text("""INSERT INTO auction_bid_reservations(auction_id,bidder_id,amount,status,idempotency_key)
        VALUES (:auction,:buyer,37.25,'active','r1-reservation')"""),dict(auction=auction,buyer=buyer))
    connection.execute(text("""INSERT INTO item_ownership(item_instance_id,owner_user_id,location_type,auction_id)
        VALUES (:instance,:seller,'AUCTION_ESCROW',:auction)"""),dict(instance=instance,seller=seller,auction=auction))
    connection.execute(text("""INSERT INTO auction_ledger_entries(auction_id,effect_key,effect_type,user_id,amount,balance_field)
        VALUES (:auction,'r1-ledger','BID_RESERVE',:buyer,37.25,'reserved')"""),dict(auction=auction,buyer=buyer))
    return dict(seller=seller,buyer=buyer,item=item,instance=instance,auction=auction,bid=bid)


DATA_TABLES = ("users", "items", "item_instances", "auctions", "bids", "auction_bid_reservations", "item_ownership", "auction_ledger_entries")


def _data(connection):
    return {table: [dict(row) for row in connection.execute(text(f'SELECT * FROM "{table}" ORDER BY id')).mappings()] for table in DATA_TABLES}


def _expected_after(before):
    # 0036 deliberately adds this nullable column; all old values must survive.
    return {table: [dict(row, combat_metadata=None) if table == 'items' else dict(row)
                    for row in rows] for table, rows in before.items()}


@pytest.fixture(scope="module")
def migrated_pair(databases):
    clean, staged = databases(), databases()
    _upgrade(clean)
    _upgrade(staged, PRIOR)
    engine = create_engine(staged)
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PRIOR
        ids = _seed(connection)
        before = _data(connection)
        schema_before = _schema(connection)
    _upgrade(staged)
    engine.dispose()
    return clean, staged, before, schema_before, ids


def test_a_empty_bootstrap_reaches_head_with_exact_reserved_amount(migrated_pair):
    clean = migrated_pair[0]
    assert current_source_head() == EXPECTED_HEAD
    engine = create_engine(clean)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == EXPECTED_HEAD
        columns = [row for row in _schema(connection)["columns"] if row['table_name']=='bids' and row['column_name']=='reserved_amount']
        assert len(columns) == 1
        column = columns[0]
        assert (column['data_type'],column['numeric_precision'],column['numeric_scale'],column['is_nullable'],column['column_default']) == ('numeric',12,2,'NO',"'0'::numeric")
        checks = _schema(connection)['constraints']
        assert any(row['conname']=='ck_bid_reserved_amount_non_negative' and row['convalidated'] for row in checks)
    engine.dispose()


def test_b_existing_0034_upgrade_preserves_all_seeded_rows(migrated_pair):
    _, staged, before, schema_before, _ = migrated_pair
    engine = create_engine(staged)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == EXPECTED_HEAD
        assert _data(connection) == _expected_after(before)
        assert connection.scalar(text('SELECT reserved_amount FROM bids')) == before['bids'][0]['reserved_amount']
        assert str(before['bids'][0]['reserved_amount']) == '37.25'
        after = _schema(connection)
        for section in ('columns','constraints','indexes'):
            belongs = lambda row: row.get('table_name',row.get('tablename')) in DATA_TABLES
            actual = [row for row in after[section] if belongs(row)]
            if section == 'columns':
                actual = [row for row in actual if row['column_name'] != 'combat_metadata']
            assert actual == [row for row in schema_before[section] if belongs(row)]
    engine.dispose()


def test_c_repeat_upgrade_changes_neither_schema_nor_data(migrated_pair):
    staged = migrated_pair[1]
    engine = create_engine(staged)
    with engine.connect() as connection: before = (_schema(connection),_data(connection))
    _upgrade(staged)
    with engine.connect() as connection: assert (_schema(connection),_data(connection)) == before
    engine.dispose()


@pytest.mark.parametrize('definition',[
    'TEXT', 'NUMERIC(14,2) NOT NULL DEFAULT 0', 'NUMERIC(12,4) NOT NULL DEFAULT 0',
    'NUMERIC(12,2) DEFAULT 0', 'NUMERIC(12,2) NOT NULL DEFAULT 7',
    'NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (reserved_amount >= 10)',
])
def test_d_unversioned_incompatible_reserved_amount_fails_without_changes(databases,definition):
    url = databases();engine = create_engine(url)
    with engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE TABLE bids (id INTEGER PRIMARY KEY, reserved_amount {definition})')
        connection.exec_driver_sql("INSERT INTO bids VALUES (1, 12)")
        before = connection.execute(text('SELECT * FROM bids')).all()
    result = _upgrade(url,succeeds=False)
    assert '0001_BOOTSTRAP_NONEMPTY_SCHEMA' in result.stderr
    with engine.connect() as connection:
        assert connection.execute(text('SELECT * FROM bids')).all() == before
        assert connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename!='alembic_version'")) == 1
    engine.dispose()


def test_e_clean_and_staged_schemas_match_every_definition(migrated_pair):
    engines = [create_engine(url) for url in migrated_pair[:2]]
    with engines[0].connect() as a, engines[1].connect() as b:
        assert _schema(a) == _schema(b)
    for engine in engines: engine.dispose()


def test_f_reservation_and_ownership_constraints_and_rollback(migrated_pair):
    _,url,before,_,ids = migrated_pair;engine=create_engine(url)
    with engine.connect() as connection:
        invalid = [
            'UPDATE bids SET reserved_amount=-1', 'UPDATE bids SET amount=0',
            'UPDATE bids SET auction_id=2147483647', 'UPDATE bids SET bidder_id=2147483647',
            'UPDATE auction_bid_reservations SET amount=-1',
            'UPDATE auction_ledger_entries SET amount=-1',
            'UPDATE item_ownership SET owner_user_id=2147483647',
            "UPDATE item_ownership SET location_type='EQUIPPED'",
        ]
        for statement in invalid:
            with pytest.raises(IntegrityError):
                with connection.begin_nested():connection.exec_driver_sql(statement)
        connection.rollback()
        with connection.begin():
            connection.execute(text('UPDATE bids SET reserved_amount=38.25 WHERE id=:bid'),ids)
            connection.execute(text('UPDATE users SET reserved=38.25 WHERE id=:buyer'),ids)
            connection.rollback()
        assert _data(connection)==_expected_after(before)
    engine.dispose()


@pytest.mark.parametrize('raw',['sqlite:///r1_test.db','postgresql://localhost/arena','postgresql://localhost/arena_test','postgresql://localhost/postgres'])
def test_g_isolation_guard_rejects_existing_or_non_test_database(raw):
    with pytest.raises(ValueError):_guard_admin(raw)
