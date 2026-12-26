"""
Generate a runtime contract snapshot for contract-driven development.

Outputs a Markdown file containing:
- Live DB schema (tables/columns/types/indexes/constraints)
- Live Postgres enum types + values
- Current Alembic revision (from DB + optionally migrations folder heads)
- Distinct sample values for selected safe columns
- Registered FastAPI routes (from app.main:app)

This script is designed to be safe to run repeatedly.
It avoids dumping sensitive user data by only sampling a small allowlist of columns.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional


REDACT_KEYS = ("password", "secret", "token", "jwt", "cookie", "authorization")


def _repo_root_from_this_file() -> Path:
    return Path(__file__).resolve().parents[1]


def _read_env_file_kv(env_path: Path) -> dict[str, str]:
    """
    Minimal .env reader (no external dependency).
    Supports KEY=VALUE with optional quotes. Ignores comments and empty lines.
    """
    out: dict[str, str] = {}
    if not env_path.exists():
        return out
    for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip("'").strip('"')
        if not k:
            continue
        out[k] = v
    return out


def _mask_db_url(url: str) -> str:
    """
    Hide credentials in URLs (user:pass@host) while keeping host/db useful.
    """
    if not url:
        return url
    # postgresql://user:pass@host:port/db
    return re.sub(r"://([^/@]+)@", r"://<redacted>@", url)


def _to_sync_db_url(async_url: str) -> str:
    # Match the app's convention: asyncpg/aiosqlite -> psycopg2/sqlite.
    return (
        async_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
        .replace("sqlite+aiosqlite://", "sqlite://")
    )


def _ensure_importable_server(server_dir: Path) -> None:
    if str(server_dir) not in sys.path:
        sys.path.insert(0, str(server_dir))


def _get_database_url(server_dir: Path) -> str:
    # Priority: env var, else same .env file server uses.
    env_url = (os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        return env_url
    env_file = server_dir / "app" / ".env"
    kv = _read_env_file_kv(env_file)
    return (kv.get("DATABASE_URL") or "").strip()


def _safe_set_env_for_fastapi_import() -> None:
    """
    app.core.config validates JWT_SECRET_KEY at import time.
    For introspection-only contract dumping, ensure import won't fail.
    """
    os.environ.setdefault("APP_ENV", "development")
    os.environ.setdefault("ALLOW_DEV_JWT_SECRET_FALLBACK", "true")
    os.environ.setdefault("JWT_SECRET_KEY", "dev-only-introspection-secret")


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns_for_samples: tuple[str, ...] = ()


IMPORTANT_TABLES: tuple[TableSpec, ...] = (
    TableSpec("battle_rooms", ("mode", "status")),
    TableSpec("battle_results", ("winner_team",)),
    TableSpec("hero_orders", ("stance", "primary_action")),
    TableSpec("heroes", ("primary_role", "condition")),
    TableSpec("equipment", ("slot",)),
    TableSpec("inventory_slots", ()),
    TableSpec("item_instances", ()),
    TableSpec("items", ("type", "slot_type")),
    TableSpec("stash", ()),
    TableSpec("auctions", ("status",)),
    TableSpec("auction_lots", ("status",)),
    TableSpec("bids", ()),
)


def _md_header(title: str) -> str:
    return f"## {title}\n"


def _md_kv(k: str, v: str) -> str:
    return f"- **{k}**: {v}\n"


def _is_sensitive_identifier(name: str) -> bool:
    ln = name.lower()
    return any(k in ln for k in REDACT_KEYS)


def _format_list(items: Iterable[str]) -> str:
    xs = [x for x in items if x]
    return ", ".join(xs) if xs else "(none)"


def _resolve_path(repo_root: Path, user_path: str) -> Path:
    """
    Resolve a user-provided path:
    - Absolute paths are used as-is
    - Relative paths are resolved relative to repo_root
    """
    p = Path(user_path)
    if p.is_absolute():
        return p
    return (repo_root / p).resolve()


def _default_output_path(*, server_dir: Path, repo_root: Path) -> Path:
    """
    Default output path:
    - If --server-dir is absolute (e.g. D:\\Games\\Server), write next to server: <server-dir>\\docs\\runtime_contract_snapshot.md
    - Otherwise write into this workspace: <repo>\\docs\\runtime_contract_snapshot.md
    """
    if server_dir.is_absolute():
        return (server_dir / "docs" / "runtime_contract_snapshot.md").resolve()
    return (repo_root / "docs" / "runtime_contract_snapshot.md").resolve()


def _print(msg: str) -> None:
    print(msg, flush=True)


def generate_snapshot(*, server_dir: Path, output_path: Path) -> str:
    # Heavy imports are local so the script can still print a helpful message
    # if SQLAlchemy/Alembic are missing in the developer environment.
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import Engine
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy import inspect as sa_inspect

    now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

    raw_db_url = _get_database_url(server_dir)
    if not raw_db_url:
        raise SystemExit(
            "DATABASE_URL was not found.\n"
            f"- Checked env var: DATABASE_URL\n"
            f"- Checked file: {server_dir / 'app' / '.env'}\n"
            "Set DATABASE_URL (recommended) or add it to the server's app/.env and re-run."
        )

    sync_url = _to_sync_db_url(raw_db_url)

    # Try psycopg2 first (common), fall back to psycopg (v3) if available.
    engine: Optional[Engine] = None
    last_err: Optional[Exception] = None
    for candidate in (sync_url, sync_url.replace("postgresql+psycopg2://", "postgresql+psycopg://")):
        try:
            engine = create_engine(candidate, future=True)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            sync_url = candidate
            break
        except Exception as e:  # noqa: BLE001 - we want a robust fallback chain
            last_err = e
            engine = None

    if engine is None:
        raise SystemExit(
            "Failed to connect to database using DATABASE_URL.\n"
            f"- masked_url: {_mask_db_url(raw_db_url)}\n"
            f"- last_error: {last_err}"
        )

    insp = sa_inspect(engine)

    md: list[str] = []
    md.append("# Runtime contract snapshot\n\n")
    md.append(
        "Generated by `scripts/generate_runtime_contract.py`. "
        "This file is a **contract artifact** (schema + enums + routes). "
        "Do not edit by hand.\n\n"
    )

    md.append(_md_header("Metadata"))
    md.append(_md_kv("generated_at_utc", now))
    md.append(_md_kv("server_dir", str(server_dir)))
    md.append(_md_kv("output_path", str(output_path)))
    md.append(_md_kv("database_url_masked", _mask_db_url(raw_db_url)))
    md.append(_md_kv("database_url_sync_driver_masked", _mask_db_url(sync_url)))
    md.append("\n")

    # -------------------------
    # Alembic revision (DB truth)
    # -------------------------
    md.append(_md_header("Alembic (DB truth)"))
    current_rev = ""
    try:
        with engine.connect() as conn:
            res = conn.execute(text("SELECT version_num FROM alembic_version"))
            row = res.first()
            current_rev = str(row[0]) if row and row[0] else ""
    except SQLAlchemyError:
        current_rev = ""
    md.append(_md_kv("alembic_version_table", current_rev or "(not present / not readable)"))

    # Optional: heads from migrations folder (helps spot drift)
    heads = ""
    try:
        from alembic.config import Config as AlembicConfig
        from alembic.script import ScriptDirectory

        ini_path = server_dir / "alembic.ini"
        migrations_dir = server_dir / "migrations"
        if ini_path.exists() and migrations_dir.exists():
            cfg = AlembicConfig(str(ini_path))
            cfg.set_main_option("script_location", str(migrations_dir))
            script = ScriptDirectory.from_config(cfg)
            heads = _format_list(script.get_heads())
    except Exception:
        heads = ""
    md.append(_md_kv("migration_heads", heads or "(unavailable)"))
    md.append("\n")

    # -------------------------
    # Database schema
    # -------------------------
    md.append(_md_header("Database schema (live)"))
    try:
        schema = "public"
        all_tables = insp.get_table_names(schema=schema) if "public" in (insp.get_schema_names() or []) else insp.get_table_names()

        present_important = [t.name for t in IMPORTANT_TABLES if t.name in set(all_tables)]
        missing_important = [t.name for t in IMPORTANT_TABLES if t.name not in set(all_tables)]

        md.append(_md_kv("important_tables_present", _format_list(present_important)))
        md.append(_md_kv("important_tables_missing", _format_list(missing_important)))
        md.append(_md_kv("table_count", str(len(all_tables))))
        md.append("\n")

        def dump_table(table: str) -> None:
            md.append(f"### `{table}`\n\n")
            cols = insp.get_columns(table, schema=schema) if schema else insp.get_columns(table)
            pk = insp.get_pk_constraint(table, schema=schema) if schema else insp.get_pk_constraint(table)
            fks = insp.get_foreign_keys(table, schema=schema) if schema else insp.get_foreign_keys(table)
            uqs = insp.get_unique_constraints(table, schema=schema) if schema else insp.get_unique_constraints(table)
            idxs = insp.get_indexes(table, schema=schema) if schema else insp.get_indexes(table)

            md.append("**Columns**\n\n")
            md.append("| name | type | nullable | default |\n")
            md.append("|---|---|---:|---|\n")
            for c in cols:
                name = str(c.get("name", ""))
                ctype = str(c.get("type", ""))
                nullable = "yes" if bool(c.get("nullable", False)) else "no"
                default = str(c.get("default", "")) if c.get("default", None) is not None else ""
                md.append(f"| `{name}` | `{ctype}` | {nullable} | `{default}` |\n")
            md.append("\n")

            if pk and pk.get("constrained_columns"):
                md.append(f"**Primary key**: `{_format_list(pk.get('constrained_columns') or [])}`\n\n")

            if fks:
                md.append("**Foreign keys**\n\n")
                for fk in fks:
                    cols_fk = _format_list(fk.get("constrained_columns") or [])
                    ref_tbl = fk.get("referred_table") or ""
                    ref_cols = _format_list(fk.get("referred_columns") or [])
                    md.append(f"- `{cols_fk}` → `{ref_tbl}({ref_cols})`\n")
                md.append("\n")

            if uqs:
                md.append("**Unique constraints**\n\n")
                for uq in uqs:
                    nm = uq.get("name") or ""
                    cols_uq = _format_list(uq.get("column_names") or [])
                    md.append(f"- `{nm}`: `{cols_uq}`\n")
                md.append("\n")

            if idxs:
                md.append("**Indexes**\n\n")
                for ix in idxs:
                    nm = ix.get("name") or ""
                    cols_ix = _format_list(ix.get("column_names") or [])
                    unique = "unique" if ix.get("unique") else "non-unique"
                    md.append(f"- `{nm}` ({unique}): `{cols_ix}`\n")
                md.append("\n")

        # Dump important tables first, then a short list of other high-signal tables if present.
        for spec in IMPORTANT_TABLES:
            if spec.name in set(all_tables):
                dump_table(spec.name)

        # Also include a lightweight list of other tables (no column dump).
        other_tables = [t for t in all_tables if t not in {s.name for s in IMPORTANT_TABLES}]
        if other_tables:
            md.append("### Other tables (names only)\n\n")
            for t in sorted(other_tables)[:200]:
                md.append(f"- `{t}`\n")
            if len(other_tables) > 200:
                md.append(f"- ...(truncated; total={len(other_tables)})\n")
            md.append("\n")
    except Exception as e:  # noqa: BLE001
        md.append(f"- **error**: failed to inspect schema: `{e}`\n\n")

    # -------------------------
    # Postgres enums
    # -------------------------
    md.append(_md_header("PostgreSQL enum types (live)"))
    if engine.dialect.name.startswith("postgres"):
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        """
                        SELECT
                          n.nspname AS enum_schema,
                          t.typname AS enum_name,
                          e.enumlabel AS enum_value,
                          e.enumsortorder AS sort_order
                        FROM pg_type t
                        JOIN pg_enum e ON t.oid = e.enumtypid
                        JOIN pg_namespace n ON n.oid = t.typnamespace
                        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                        ORDER BY enum_schema, enum_name, sort_order
                        """
                    )
                ).fetchall()
            if not rows:
                md.append("- (no enum types found)\n\n")
            else:
                current = None
                for enum_schema, enum_name, enum_value, _sort in rows:
                    key = f"{enum_schema}.{enum_name}"
                    if key != current:
                        if current is not None:
                            md.append("\n")
                        md.append(f"### `{key}`\n\n")
                        current = key
                    md.append(f"- `{enum_value}`\n")
                md.append("\n")
        except Exception as e:  # noqa: BLE001
            md.append(f"- **error**: failed to read enums: `{e}`\n\n")
    else:
        md.append(f"- (not postgres: dialect=`{engine.dialect.name}`)\n\n")

    # -------------------------
    # Safe distinct samples
    # -------------------------
    md.append(_md_header("Runtime values (safe distinct samples)"))
    md.append(
        "These samples are intentionally limited to a small allowlist of non-sensitive columns.\n\n"
    )
    try:
        with engine.connect() as conn:
            def safe_distinct(table: str, col: str, limit: int = 20) -> str:
                if _is_sensitive_identifier(col):
                    return "(skipped: sensitive identifier)"
                try:
                    cols = {c.get("name") for c in insp.get_columns(table)}
                    if col not in cols:
                        return "(n/a: column not present)"
                except Exception:
                    pass
                try:
                    q = text(
                        f"SELECT DISTINCT {col} FROM {table} "
                        f"WHERE {col} IS NOT NULL LIMIT {int(limit)}"
                    )
                    vals = [
                        str(r[0])
                        for r in conn.execute(q).fetchall()
                        if r and r[0] is not None
                    ]
                    return _format_list(vals) or "(none)"
                except Exception as e:  # noqa: BLE001
                    return f"(error: {e})"

            md.append("### Tactical / battle rooms\n\n")
            if insp.has_table("battle_rooms"):
                md.append(_md_kv("battle_rooms.mode", safe_distinct("battle_rooms", "mode")))
                md.append(_md_kv("battle_rooms.status", safe_distinct("battle_rooms", "status")))
                md.append("\n")
            if insp.has_table("hero_orders"):
                md.append(_md_kv("hero_orders.stance", safe_distinct("hero_orders", "stance")))
                md.append(_md_kv("hero_orders.primary_action", safe_distinct("hero_orders", "primary_action")))
                md.append("\n")

            md.append("### Heroes\n\n")
            if insp.has_table("heroes"):
                md.append(_md_kv("heroes.primary_role", safe_distinct("heroes", "primary_role")))
                md.append(_md_kv("heroes.condition", safe_distinct("heroes", "condition")))
                md.append(_md_kv("heroes.is_dead", safe_distinct("heroes", "is_dead")))
                md.append(_md_kv("heroes.is_permadead", safe_distinct("heroes", "is_permadead")))
                md.append(_md_kv("heroes.is_deleted", safe_distinct("heroes", "is_deleted")))
                md.append("\n")

            md.append("### Inventory / equipment\n\n")
            if insp.has_table("equipment"):
                md.append(_md_kv("equipment.slot", safe_distinct("equipment", "slot")))
                md.append("\n")
            if insp.has_table("items"):
                md.append(_md_kv("items.type", safe_distinct("items", "type")))
                md.append(_md_kv("items.slot_type", safe_distinct("items", "slot_type")))
                md.append("\n")

            md.append("### Auctions\n\n")
            if insp.has_table("auctions"):
                md.append(_md_kv("auctions.status", safe_distinct("auctions", "status")))
                md.append("\n")
            if insp.has_table("auction_lots"):
                md.append(_md_kv("auction_lots.status", safe_distinct("auction_lots", "status")))
                md.append("\n")

            raid_tables = [t for t in insp.get_table_names() if "raid" in t.lower() or "boss" in t.lower()]
            if raid_tables:
                md.append("### Raid / PvE\n\n")
                for t in sorted(raid_tables)[:10]:
                    for col in ("status", "state", "phase", "mode"):
                        md.append(_md_kv(f"{t}.{col}", safe_distinct(t, col)))
                md.append("\n")
    except Exception as e:  # noqa: BLE001
        md.append(f"- **error**: failed to sample values: `{e}`\n\n")

    # -------------------------
    # FastAPI routes (runtime)
    # -------------------------
    md.append(_md_header("FastAPI routes (runtime)"))
    try:
        _safe_set_env_for_fastapi_import()
        _ensure_importable_server(server_dir)

        import importlib

        mod = importlib.import_module("app.main")
        app = getattr(mod, "app", None)
        if app is None:
            md.append("- **error**: `app.main` has no `app`\n\n")
        else:
            md.append(_md_kv("app_import_path", "app.main:app"))
            md.append("\n")
            routes = getattr(app, "routes", []) or []

            def route_kind(r) -> str:
                cls = r.__class__.__name__.lower()
                if "websocket" in cls:
                    return "ws"
                return "http"

            def route_methods(r) -> str:
                methods = getattr(r, "methods", None)
                if methods:
                    return ",".join(sorted([str(x) for x in methods if x]))
                return "WS" if route_kind(r) == "ws" else ""

            def route_path(r) -> str:
                return getattr(r, "path", None) or getattr(r, "path_format", "") or ""

            def route_name(r) -> str:
                return getattr(r, "name", "") or ""

            groups: dict[str, list] = {
                "Auth": [],
                "Heroes": [],
                "Tactical battle rooms": [],
                "Live battle": [],
                "Raid / bosses": [],
                "Inventory / equipment": [],
                "Auctions": [],
                "Chat": [],
                "Craft": [],
                "PvP / tournaments": [],
                "Server / health / misc": [],
                "WebSocket": [],
                "Other": [],
            }

            def classify(path: str, kind: str) -> str:
                p = (path or "").lower()
                if kind == "ws" or p.startswith("/ws") or "/ws/" in p:
                    return "WebSocket"
                if p.startswith("/auth"):
                    return "Auth"
                if p.startswith("/hero") or p.startswith("/heroes"):
                    return "Heroes"
                if p.startswith("/battle/room") or p.startswith("/battle/rooms") or p.startswith("/battle"):
                    return "Tactical battle rooms"
                if p.startswith("/live") or "live_battle" in p:
                    return "Live battle"
                if p.startswith("/raid") or "raid_boss" in p or "boss" in p:
                    return "Raid / bosses"
                if p.startswith("/inventory") or p.startswith("/equipment") or "item" in p:
                    return "Inventory / equipment"
                if p.startswith("/auction") or p.startswith("/bid"):
                    return "Auctions"
                if p.startswith("/chat"):
                    return "Chat"
                if p.startswith("/craft"):
                    return "Craft"
                if p.startswith("/pvp") or p.startswith("/tournament") or p.startswith("/tournaments"):
                    return "PvP / tournaments"
                if p.startswith("/health") or p.startswith("/server") or p == "/":
                    return "Server / health / misc"
                return "Other"

            for r in routes:
                path = route_path(r)
                kind = route_kind(r)
                key = classify(path, kind)
                groups.setdefault(key, []).append(r)

            for group_name, rs in groups.items():
                if not rs:
                    continue
                md.append(f"### {group_name}\n\n")
                md.append("| methods | path | name |\n")
                md.append("|---|---|---|\n")
                for r in sorted(rs, key=lambda x: (route_path(x), route_methods(x))):
                    md.append(f"| `{route_methods(r)}` | `{route_path(r)}` | `{route_name(r)}` |\n")
                md.append("\n")
    except Exception as e:  # noqa: BLE001
        md.append(f"- **error**: failed to import app / list routes: `{e}`\n\n")

    # -------------------------
    # Contract notes
    # -------------------------
    md.append(_md_header("Contract notes"))
    md.append("- **Authoritative fields (tactical rooms)**:\n")
    md.append("  - `battle_rooms.mode` is authoritative for team size and UI layout; never infer from roster length.\n")
    md.append("  - `battle_rooms.status` drives lifecycle gates (waiting/planning/simulating/completed/cancelled); client must not guess.\n")
    md.append("- **Lifecycle invariants (tactical rooms)**:\n")
    md.append("  - Leaving/cancelling must never mutate `battle_rooms.mode`.\n")
    md.append("  - Readiness and roster completeness must be validated against `mode`.\n")
    md.append("- **Governance**:\n")
    md.append("  - If models/migrations/live DB disagree, stop feature work and fix persistence contract first.\n")
    md.append("\n")

    return "".join(md)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a runtime contract snapshot (schema + enums + routes).")
    parser.add_argument(
        "--server-dir",
        default="arena/Server",
        help="Path to server root (contains alembic.ini and app/). Can be absolute (e.g. D:\\Games\\Server). Default: arena/Server",
    )
    parser.add_argument(
        "--output",
        default="",
        help=(
            "Output markdown path. If omitted, defaults to:\n"
            "  - <server-dir>\\docs\\runtime_contract_snapshot.md when --server-dir is absolute\n"
            "  - <repo>\\docs\\runtime_contract_snapshot.md when --server-dir is relative"
        ),
    )
    args = parser.parse_args()

    repo_root = _repo_root_from_this_file()
    server_dir = _resolve_path(repo_root, args.server_dir)
    output_path = (
        _resolve_path(repo_root, args.output)
        if str(args.output or "").strip()
        else _default_output_path(server_dir=server_dir, repo_root=repo_root)
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if not server_dir.exists():
        raise SystemExit(
            "Server dir not found.\n"
            f"- server_dir: {server_dir}\n"
            "Pass --server-dir with a valid path (example: --server-dir D:\\Games\\Server)."
        )
    if not (server_dir / "app").exists():
        raise SystemExit(
            "Server dir does not look like the expected layout (missing app/).\n"
            f"- server_dir: {server_dir}\n"
            "Expected: <server-dir>\\app\\main.py and (optionally) <server-dir>\\migrations\\."
        )

    try:
        _print("[contract] generating runtime contract snapshot…")
        _print(f"[contract] server_dir: {server_dir}")
        _print(f"[contract] output: {output_path}")
        content = generate_snapshot(server_dir=server_dir, output_path=output_path)
        output_path.write_text(content, encoding="utf-8")
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"Failed to generate snapshot: {e}") from e

    _print("[contract] success")
    _print(f"[contract] wrote: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

