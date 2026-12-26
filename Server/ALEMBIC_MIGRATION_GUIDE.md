# Alembic Migration System — Setup & Usage

## Overview

The repository contains an incremental migration chain. As of 2026-12-06
its head is `0057_chat_contacts`, following `0056_sponsor_board_bindings`.
Use `alembic heads` to determine the head of the checkout you actually deploy.
The April runtime contract snapshot records an older installation at revision
`0022`; it is not evidence that a retained database matches the current code.

Ordinary Control Center startup does not migrate or stamp the database. For a
retained database, first preserve a backup and rehearse its upgrade and restore
on an isolated copy. Never stamp an existing database merely to bypass missing
tables. See the current [operator guide](../../artifacts/server-release-20261206/OPERATOR_GUIDE_UK.txt).

The `env.py` safety filter prevents autogenerate from ever emitting
`DROP TABLE`, `DROP COLUMN`, `DROP INDEX`, or `DROP CONSTRAINT`
operations.

## Migration Chain

```
0001 ... 0056_sponsor_board_bindings -> 0057_chat_contacts (current head)
```

## Configuration

| File | Purpose |
|------|---------|
| `alembic.ini` | Alembic settings; DB URL loaded dynamically from `.env` |
| `migrations/env.py` | Runtime config: model imports, safety filters, async→sync URL |
| `app/.env` | `DATABASE_URL=postgresql+asyncpg://...` |

### Safety Filters in `env.py`

- **No DROP TABLE** — existing DB-only tables are preserved
- **No DROP COLUMN** — existing DB-only columns are preserved
- **No type changes** — `compare_type=False`
- **No server default diffs** — `compare_server_default=False`
- **Batch mode** — `render_as_batch=True` for SQLite compatibility

---

## Commands

All commands assume you are in `Server/` with the venv activated.

### Fresh Database (no tables exist)

```bash
alembic upgrade head
```

Creates all tables defined in the current SQLAlchemy models.

### Existing Database (tables already created by `create_all()`)

```bash
alembic stamp head
```

Stamping changes only Alembic bookkeeping and does not create missing columns,
tables, or data. Use it only after independently proving the complete schema
matches that exact revision. It is not a startup repair for retained databases.

### Full Reset (drop everything and recreate)

```bash
# PostgreSQL
psql -U <user> -d <dbname> -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
alembic upgrade head

# SQLite
rm data/hero_manager.db
alembic upgrade head
```

### Check Current Version

```bash
alembic current
```

### Generate a New Migration

```bash
alembic revision --autogenerate -m "description of changes"
```

**Always review** the generated file before running. The safety filters
prevent destructive ops in autogenerate, but manual review is still
recommended.

### Apply Pending Migrations

```bash
alembic upgrade head
```

### Roll Back One Step

```bash
alembic downgrade -1
```

### View Migration History

```bash
alembic history --verbose
```

---

## Production Deployment

1. **First time on existing DB**: `alembic stamp head`
2. **All subsequent deploys**: `alembic upgrade head`
3. **New schema changes**: modify models → `alembic revision --autogenerate -m "..."` → review → commit → deploy → `alembic upgrade head`
