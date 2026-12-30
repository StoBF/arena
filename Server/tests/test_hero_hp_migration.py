"""0063 on a database that already has heroes. Run with ARENA_BOOTSTRAP_ADMIN_URL.

Only new, empty fixture databases are used; see test_postgres_bootstrap.
"""
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
import pytest

from app.services.control_center_prepare import verify_required_schema
from tests.migration_assertions import current_source_head
from tests.test_postgres_bootstrap import databases, _upgrade

BEFORE, REVISION = "0062_dodge_lesson", "0063_hero_hp_recovery"


@pytest.fixture(scope="module")
def upgraded(databases):
    url = databases()
    _upgrade(url, BEFORE)
    engine = create_engine(url, poolclass=NullPool)
    with engine.begin() as db:
        db.execute(text("INSERT INTO users(id,username,email,role,balance,reserved) VALUES (1,'owner','o@example.test','user',0,0)"))
        required = {row.column_name: row.data_type for row in db.execute(text(
            "SELECT column_name,data_type FROM information_schema.columns WHERE table_name='heroes'"
            " AND is_nullable='NO' AND column_default IS NULL"))}
        fixed = dict(name="'Hero'", owner_id="1", primary_role="'STRIKER'", current_hp=":hp", id=":id")
        zero = {"integer": "1", "bigint": "1", "double precision": "1", "boolean": "false",
                "timestamp without time zone": "now()", "character varying": "'en'"}
        values = {**{name: zero.get(kind, "'HEALTHY'") for name, kind in required.items()}, **fixed}
        for hero_id, hp in ((1, 140), (2, 70), (3, 1), (4, 0)):
            db.execute(text(f"INSERT INTO heroes({','.join(values)}) VALUES ({','.join(values.values())})"),
                       dict(id=hero_id, hp=hp))
        before = rows(db, "id,current_hp,state_version")
    _upgrade(url, REVISION)
    yield engine, before
    engine.dispose()


def rows(db, columns, where=""):
    return [tuple(row) for row in db.execute(text(f"SELECT {columns} FROM heroes {where} ORDER BY id"))]


def test_no_hero_loses_or_gains_hp(upgraded):
    engine, before = upgraded
    with engine.connect() as db:
        assert rows(db, "id,current_hp,state_version") == before
        assert rows(db, "battle_hp_ppm") == [(None,)] * 4
        assert db.scalar(text("SELECT count(DISTINCT hp_marked_at) FROM heroes WHERE hp_marked_at <= now()")) == 1


def test_control_panel_accepts_the_new_schema(upgraded):
    engine, _ = upgraded
    assert current_source_head() == REVISION
    with engine.connect() as db:
        verify_required_schema(db, REVISION)


def test_any_other_change_of_hp_starts_a_new_count(upgraded):
    engine, _ = upgraded
    with engine.connect() as db:
        transaction = db.begin()
        db.execute(text("UPDATE heroes SET battle_hp_ppm=300000, hp_marked_at='2026-01-01+00' WHERE id=1"))
        assert rows(db, "battle_hp_ppm,current_hp", "WHERE id=1") == [(300000, 140)]
        db.execute(text("UPDATE heroes SET name='Renamed' WHERE id=1"))
        assert rows(db, "battle_hp_ppm", "WHERE id=1") == [(300000,)]
        db.execute(text("UPDATE heroes SET current_hp=42 WHERE id=1"))
        assert rows(db, "battle_hp_ppm, hp_marked_at > now()-interval '1 minute'", "WHERE id=1") == [(None, True)]
        transaction.rollback()


@pytest.mark.parametrize("value", [-1, 1000001])
def test_impossible_share_is_refused(upgraded, value):
    engine, _ = upgraded
    with engine.connect() as db, pytest.raises(Exception, match="battle_hp_ppm"):
        db.execute(text("UPDATE heroes SET battle_hp_ppm=:v WHERE id=1"), dict(v=value))
