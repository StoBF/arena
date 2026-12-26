"""Guarded real PG15 acceptance; no retained service/database may be selected.

No archive or installation copy is created. All state belongs to this one
marked fixture. Commands never put passwords in arguments or public receipts.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from uuid import uuid4

WORKSPACE = Path(__file__).resolve().parents[2]
SERVER = WORKSPACE / "Server"
ROOT = SERVER / "test-results/control-startup-20261213-pg15"
PG = WORKSPACE / ".codex-tools/postgresql15/bin"
DATA = ROOT / "pgdata"
PORT = 52783
API_PORT = 52784
DB = "arena_control_20261213_test"
RESTORE = "arena_control_20261213_restore_test"
FAILDB = "arena_control_20261213_fail_test"
GUIDB = "arena_control_20261213_gui_test"
GUIRESTORE = "arena_control_20261213_gui_restore_test"
HEALTHDB = "arena_control_20261213_health_test"
OVERLAYDB = "arena_control_20261213_overlay_test"
OVERLAYRESTORE = "arena_control_20261213_overlay_restore_test"
OVERLAY_API_PORT = 52786
NEXT_OVERLAYDB = "arena_control_20261214_overlay_test"
NEXT_OVERLAYRESTORE = "arena_control_20261214_overlay_restore_test"
NEXT_OVERLAY_API_PORT = 52787
GAMEPLAYDB = "arena_gameplay_20261215_test"
GAMEPLAY_API_PORT = 52813
ROLE = "arena_control_dec13"
MARKER = "OWNED_DISPOSABLE_ACCEPTANCE.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PRIVATE = ROOT / ".private"
ADMIN_DB = "postgres"


def write(name, value):
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2), encoding="utf-8")


def checked_root():
    if ROOT.resolve() != (WORKSPACE / "Server/test-results/control-startup-20261213-pg15").resolve():
        raise RuntimeError("Wrong fixture root")
    if ROOT.exists():
        marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
        if marker.get("purpose") != "isolated automatic startup acceptance" or marker.get("port") != PORT:
            raise RuntimeError("Missing/mismatching fixture ownership marker")
    else:
        ROOT.mkdir(parents=True)
        write(MARKER, {"purpose": "isolated automatic startup acceptance", "created_utc": datetime.now(timezone.utc).isoformat(),
                       "data": str(DATA), "port": PORT, "api_port": API_PORT, "database": DB,
                       "postgres_binary": str(PG / "postgres.exe"), "postgres_major": 15})
    return ROOT


def private():
    checked_root()
    PRIVATE.mkdir(exist_ok=True)
    path = PRIVATE / "settings.json"
    if not path.exists():
        path.write_text(json.dumps({"role": ROLE, "password": secrets.token_urlsafe(27),
                                    "jwt_secret": secrets.token_urlsafe(40)}), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def env(db=DB):
    info = private()
    api_port = (GAMEPLAY_API_PORT if db == GAMEPLAYDB
                else NEXT_OVERLAY_API_PORT if db in {NEXT_OVERLAYDB, NEXT_OVERLAYRESTORE}
                else OVERLAY_API_PORT if db in {OVERLAYDB, OVERLAYRESTORE} else API_PORT)
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith(("PG", "ARENA_", "MVP_"))}
    environment.update(PGHOST="127.0.0.1", PGPORT=str(PORT), PGUSER=ROLE, PGPASSWORD=info["password"],
                       PGDATABASE=db, PGCONNECT_TIMEOUT="5", PGCLIENTENCODING="UTF8",
                       APP_ENV="testing", DATABASE_URL=f"postgresql+asyncpg://{ROLE}:{info['password']}@127.0.0.1:{PORT}/{db}",
                       ARENA_TEST_DATABASE_URL=f"postgresql+asyncpg://{ROLE}:{info['password']}@127.0.0.1:{PORT}/{db}",
                       JWT_SECRET_KEY=info["jwt_secret"], REDIS_URL="", RUN_ALEMBIC_ON_STARTUP="false",
                       HOST="127.0.0.1", PORT=str(api_port),
                       PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    return environment


def command(label, arguments, timeout=90, environment=None):
    checked_root()
    original, attempt = label, 1
    while (ROOT / (label + ".json")).exists() or (ROOT / (label + ".log")).exists():
        attempt += 1
        label = f"{original}-{attempt}"
    started = time.monotonic()
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.run([str(value) for value in arguments], cwd=str(SERVER),
                                     env=environment or env(), stdin=subprocess.DEVNULL, stdout=output,
                                     stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW)
            code = process.returncode
        except subprocess.TimeoutExpired:
            code = "TIMEOUT"
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace")
    info = private()
    text = text.replace(info["password"], "[REDACTED]").replace(info["jwt_secret"], "[REDACTED]")
    (ROOT / (label + ".log")).write_text(text, encoding="utf-8")
    receipt = {"exit_code": code, "duration_seconds": round(time.monotonic() - started, 3),
               "log": str(ROOT / (label + ".log")), "arguments": [str(value) for value in arguments]}
    write(label + ".json", receipt)
    if code != 0:
        raise RuntimeError(f"{label}: exit={code}; log={receipt['log']}")
    return receipt


def connect(database=DB, readonly=False):
    import psycopg2
    info = private()
    connection = psycopg2.connect(host="127.0.0.1", port=PORT, user=ROLE,
                                  password=info["password"], dbname=database, connect_timeout=5,
                                  application_name="arena_control_fixture")
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('data_directory'), inet_server_port(), current_database(), system_identifier::text FROM pg_control_system()")
        data, port, db, system_id = cursor.fetchone()
        if Path(data).resolve() != DATA.resolve() or port != PORT or db != database:
            connection.close()
            raise RuntimeError("Authenticated SQL selected a foreign fixture cluster/database")
        marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
        if marker.get("system_identifier") and marker["system_identifier"] != system_id:
            connection.close()
            raise RuntimeError("Fixture system identifier changed")
        if not marker.get("system_identifier"):
            marker["system_identifier"] = system_id
            write(MARKER, marker)
        if readonly:
            cursor.execute("SET default_transaction_read_only=on")
    return connection


def is_free(port):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def initialize():
    checked_root()
    info = private()
    if (DATA / "PG_VERSION").exists():
        if (DATA / "PG_VERSION").read_text().strip() != "15":
            raise RuntimeError("Wrong PG data major")
        return {"already_initialized": True}
    if DATA.exists() and any(DATA.iterdir()):
        raise RuntimeError("Nonempty uninitialized fixture retained; inspect rather than delete")
    password_file = PRIVATE / "initdb-password.txt"
    password_file.write_text(info["password"] + "\n", encoding="ascii")
    command("initdb", [PG / "initdb.exe", "-D", DATA, "-U", ROLE, "--pwfile", password_file,
                        "--auth-host=scram-sha-256", "--auth-local=scram-sha-256", "--encoding=UTF8", "--locale=C"], timeout=120)
    with (DATA / "postgresql.conf").open("a", encoding="utf-8") as handle:
        handle.write(f"\n# Owned acceptance fixture only\nlisten_addresses = '127.0.0.1'\nport = {PORT}\n")
    return {"initialized": True}


def start():
    checked_root()
    if not (DATA / "PG_VERSION").is_file():
        raise RuntimeError("Initialize own fixture first")
    if not is_free(PORT):
        with closing(connect(ADMIN_DB, readonly=True)):
            return {"already_running_exact_fixture": True}
    if (DATA / "postmaster.pid").exists():
        raise RuntimeError("Fixture PID file exists while no listener; inspect, never remove")
    command("pg-start", [PG / "pg_ctl.exe", "-D", DATA, "-l", ROOT / "postgresql.log", "-w", "-t", "40", "start"], timeout=50)
    with closing(connect(ADMIN_DB, readonly=True)):
        pass
    return {"started": True}


def stop():
    checked_root()
    if is_free(PORT):
        return {"already_stopped": True}
    with closing(connect(ADMIN_DB, readonly=True)):
        pass
    # Only the authenticated marker's exact own data directory reaches pg_ctl.
    command("pg-stop", [PG / "pg_ctl.exe", "-D", DATA, "-m", "fast", "-w", "-t", "40", "stop"], timeout=50)
    if not is_free(PORT) or (DATA / "postmaster.pid").exists():
        raise RuntimeError("Own fixture did not stop cleanly")
    return {"stopped": True}


def create_database(name):
    from psycopg2 import sql
    if name not in {DB, RESTORE, FAILDB, GUIDB, GUIRESTORE, HEALTHDB, OVERLAYDB, OVERLAYRESTORE,
                    NEXT_OVERLAYDB, NEXT_OVERLAYRESTORE, GAMEPLAYDB}:
        raise RuntimeError("Unowned database requested")
    with closing(connect(ADMIN_DB)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,))
        if cursor.fetchone():
            raise RuntimeError("Database already exists; preserve earlier evidence")
        cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name)))


def snapshot(name):
    with closing(connect(name, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT version_num FROM alembic_version")
        revisions = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT id, username, email FROM users WHERE username LIKE 'control_acceptance_%' ORDER BY id")
        users = cursor.fetchall()
        cursor.execute("SELECT marker, amount FROM control_acceptance_retained ORDER BY marker")
        rows = cursor.fetchall()
        cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        tables = cursor.fetchone()[0]
    return {"database": name, "port": PORT, "revisions": revisions, "users": users,
            "representative_rows": rows, "table_count": tables}


def prepare(name, label, request_override=None):
    # Direct actual backend API, no mocks/SQL bypass. Set process settings before
    # imports exactly like the backend subprocess. Credentials never leave env.
    os.environ.update(env(name))
    sys.path.insert(0, str(SERVER))
    from app.services.control_center_prepare import prepare_database
    marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
    request = {"protocol": 1, "expected": {"database": name, "host": "127.0.0.1", "port": PORT,
               "data_directory": str(DATA), "system_identifier": marker["system_identifier"]},
               "pg_dump_exe": str(PG / "pg_dump.exe"), "backup_directory": str(ROOT / "backups"),
               "lock_timeout_seconds": 10, "backup_timeout_seconds": 60, "migration_timeout_seconds": 120}
    request.update(request_override or {})
    events = []
    result = prepare_database(request, database_url=env(name)["DATABASE_URL"], emit=events.append)
    write(label + ".json", {"request": request, "events": events, "result": result})
    return result


def seed_representative(name):
    if name not in {DB, FAILDB, GUIDB, OVERLAYDB, NEXT_OVERLAYDB}:
        raise RuntimeError("Representative seed allowed only in owned acceptance databases")
    with closing(connect(name)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT version_num FROM alembic_version")
        if cursor.fetchall() != [("0053_recipe_widget_policy",)]:
            raise RuntimeError("Representative seed requires actual 0053, never stamps or downgrades")
        cursor.execute("SELECT count(*) FROM users WHERE username LIKE 'control_acceptance_%'")
        if cursor.fetchone()[0]:
            raise RuntimeError("Representative records already exist; preserve them rather than reseed")
        cursor.execute("INSERT INTO users (username,email,hashed_password,balance,reserved,role,is_active,is_google_account) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                       ("control_acceptance_dec13", "control_acceptance_dec13@example.invalid", "fixture-only-hash", 137, 0, "user", True, False))
        cursor.execute("CREATE TABLE control_acceptance_retained (marker text PRIMARY KEY, amount integer NOT NULL)")
        cursor.execute("INSERT INTO control_acceptance_retained VALUES ('existing-balance',137),('existing-inventory',23)")


def run():
    checked_root()
    create_database(DB)
    command("schema-0053", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "0053_recipe_widget_policy"], environment=env(DB), timeout=120)
    seed_representative(DB)
    return exercise_preparation()


def resume_fixture_setup():
    # The original run reached 0053 but its test INSERT omitted ORM-only
    # defaults. Keep that failure and the same database/sequence state.
    write("fixture-setup-original-error.json", {"operation": "representative INSERT before preparation",
        "error": "NotNullViolation: users.balance was omitted by the original fixture INSERT",
        "classification": "fixture setup failure, no managed migration attempted",
        "preserved_database": DB, "preserved_revision": "0053_recipe_widget_policy"})
    seed_representative(DB)
    return exercise_preparation()


def provision_gui():
    create_database(GUIDB)
    command("schema-gui-0053", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "0053_recipe_widget_policy"], environment=env(GUIDB), timeout=120)
    seed_representative(GUIDB)
    result = snapshot(GUIDB)
    write("gui-before-0053.json", result)
    return result


def provision_overlay():
    """New 0053 database for a previous-installation replacement-file test."""
    create_database(OVERLAYDB)
    command("schema-overlay-0053", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "0053_recipe_widget_policy"], environment=env(OVERLAYDB), timeout=120)
    seed_representative(OVERLAYDB)
    result = snapshot(OVERLAYDB)
    marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
    result.update(api_port=OVERLAY_API_PORT, data_directory=str(DATA),
                  system_identifier=marker["system_identifier"], postgres_major=15,
                  environment="new isolated previous-installation overlay fixture, not laptop")
    write("overlay-before-0053.json", result)
    return result


def provision_overlay_next():
    """Fresh Dec14 0053 database; never starts/stops PG or reuses older DBs."""
    if not (ROOT / MARKER).is_file() or not (DATA / "PG_VERSION").is_file():
        raise RuntimeError("The existing owned PostgreSQL fixture must be prepared and started separately")
    receipt = ROOT / "overlay-next-before-0053.json"
    if receipt.exists():
        raise RuntimeError("Next overlay evidence already exists; preserve the earlier run")
    # create_database authenticates the existing marker's exact cluster before
    # CREATE and refuses an existing name; no fallback, reset or DROP is used.
    create_database(NEXT_OVERLAYDB)
    create_database(NEXT_OVERLAYRESTORE)
    command("schema-overlay-next-0053", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "0053_recipe_widget_policy"], environment=env(NEXT_OVERLAYDB), timeout=120)
    seed_representative(NEXT_OVERLAYDB)
    result = snapshot(NEXT_OVERLAYDB)
    marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
    result.update(api_port=NEXT_OVERLAY_API_PORT, data_directory=str(DATA),
                  system_identifier=marker["system_identifier"], postgres_major=15,
                  restore_database=NEXT_OVERLAYRESTORE,
                  environment="fresh Dec14 isolated previous-installation overlay fixture, not laptop")
    write("overlay-next-before-0053.json", result)
    return result


def provision_gameplay():
    """Create only a fresh Dec15 player-journey database on the owned warm PG.

    No process start/stop, TRUNCATE, reset, seed-account replacement or database
    fallback is authorized by this operation. Root owns the separate API start.
    """
    if not (ROOT / MARKER).is_file() or not (DATA / "PG_VERSION").is_file() or not (PRIVATE / "settings.json").is_file():
        raise RuntimeError("The existing owned PostgreSQL fixture must be prepared and started separately")
    checked_root()
    marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
    if not marker.get("system_identifier") or (DATA / "PG_VERSION").read_text().strip() != "15":
        raise RuntimeError("Missing known owned PG15 cluster identity; gameplay database was not created")
    if (ROOT / "gameplay-provision.json").exists():
        raise RuntimeError("Gameplay provisioning evidence already exists; preserve the earlier run")
    with closing(connect(ADMIN_DB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('server_version'), current_setting('server_version_num')::integer")
        version, version_num = cursor.fetchone()
        if not 150000 <= version_num < 160000:
            raise RuntimeError("Gameplay acceptance requires the explicitly owned PG15 fixture")
    create_database(GAMEPLAYDB)  # Authenticates identity again; refuses any existing database.
    command("schema-gameplay-head", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "head"],
            environment=env(GAMEPLAYDB), timeout=180)
    os.environ.update(env(GAMEPLAYDB))
    sys.path.insert(0, str(SERVER))
    from app.services.schema_version import application_alembic_head
    required = application_alembic_head()
    with closing(connect(GAMEPLAYDB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT version_num FROM alembic_version")
        revisions = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT count(*) FROM users")
        users = cursor.fetchone()[0]
        cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        tables = cursor.fetchone()[0]
    if not required or revisions != [required] or users != 0:
        raise RuntimeError("Fresh gameplay schema/empty-account verification failed; preserve this database for inspection")
    result = {"database": GAMEPLAYDB, "postgres_port": PORT, "api_port": GAMEPLAY_API_PORT,
              "data_directory": str(DATA), "system_identifier": marker["system_identifier"],
              "postgres_version": version, "revision": required, "user_count": users, "table_count": tables,
              "database_created": True, "api_started": False, "process_actions": 0,
              "environment": "fresh owned Windows PostgreSQL15 player-journey fixture, not laptop",
              "created_utc": datetime.now(timezone.utc).isoformat()}
    write("gameplay-provision.json", result)
    return result


def _gameplay_http(path, *, method="GET", body=None, token=None, headers=None):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    if token:
        request_headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(f"http://127.0.0.1:{GAMEPLAY_API_PORT}{path}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method, headers=request_headers)
    try:
        with opener.open(request, timeout=60) as response:
            return json.loads(response.read()), response.status
    except urllib.error.HTTPError as error:
        # A failed auth request must never echo its private payload/response.
        raise RuntimeError(f"Gameplay HTTP {method} {path}: status {error.code}") from None


def _gameplay_api_identity():
    """Authenticate the actual managed API before sending fixture credentials."""
    import psutil
    with closing(connect(GAMEPLAYDB, readonly=True)):
        pass
    path = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER/artifacts/server-control-center/runtime/.private/managed-api.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    target = registry.get("target") or {}
    if (target.get("port") != GAMEPLAY_API_PORT or (target.get("database") or {}).get("name") != GAMEPLAYDB
            or Path(target.get("backend_root", "")).resolve() != SERVER.resolve()):
        raise RuntimeError("Private managed registry selects another target; no gameplay request sent")
    parent = psutil.Process(registry["pid"])
    if parent.create_time() != registry["created"] or parent.exe() != registry["executable"]:
        raise RuntimeError("Gameplay API process identity changed")
    pids = {parent.pid, *(child.pid for child in parent.children(recursive=True))}
    ready, code = _gameplay_http("/health/ready")
    if code != 200 or ready.get("status") != "ready" or ready.get("ready") is not True or ready.get("code") != "READY":
        raise RuntimeError("The configured gameplay API has not reached strict readiness")
    monitor, code = _gameplay_http("/control-center/status", token=registry["token"])
    identity, database = monitor.get("identity") or {}, monitor.get("database") or {}
    if (code != 200 or identity.get("pid") not in pids or identity.get("managed") is not True
            or Path(identity.get("backend_root", "")).resolve() != SERVER.resolve()
            or database.get("name") != GAMEPLAYDB or database.get("port") != PORT or database.get("ok") is not True):
        raise RuntimeError("Authenticated gameplay monitor does not identify this exact backend/database")
    return {"api_pid": identity["pid"], "database": GAMEPLAYDB, "postgres_port": PORT,
            "api_port": GAMEPLAY_API_PORT, "strict_ready": True}


async def _seed_gameplay_inventory(accounts, suffix):
    # This operation is reached only after all three ordinary registrations and
    # UUID-idempotent hero generations. No existing player rows are altered.
    os.environ.update(env(GAMEPLAYDB))
    sys.path.insert(0, str(SERVER))
    from sqlalchemy import func, select, text
    from app.database.session import AsyncSessionLocal
    from app.database.models.user import User
    from app.database.models.hero import Hero
    from app.database.models.models import InventorySlot, Item, ItemInstance, ItemOwnership
    from app.database.models.craft import CraftRecipe, CraftRecipeResource
    from app.database.models.resource import GameResource
    expected_ids = {row["user_id"] for row in accounts}
    with closing(connect(GAMEPLAYDB, readonly=True)):
        pass
    async with AsyncSessionLocal() as db:
        async with db.begin():
            actual_database, actual_port, actual_data = (await db.execute(text(
                "SELECT current_database(), inet_server_port(), current_setting('data_directory')"))).one()
            if actual_database != GAMEPLAYDB or actual_port != PORT or Path(actual_data).resolve() != DATA.resolve():
                raise RuntimeError("ORM selected another gameplay database; no fixture inventory was added")
            users = (await db.scalars(select(User))).all()
            if {user.id for user in users} != expected_ids:
                raise RuntimeError("Gameplay accounts differ from the three freshly registered identities")
            by_id = {user.id: user for user in users}
            for account in accounts:
                user = by_id[account["user_id"]]
                hero = await db.get(Hero, account["hero_id"])
                if user.email != account["email"].strip().lower() or user.nickname != account["nickname"] or not hero or hero.owner_id != user.id:
                    raise RuntimeError("New gameplay account/hero ownership did not match ordinary API results")
            owner_id = accounts[0]["user_id"]
            if await db.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id.in_(expected_ids))):
                raise RuntimeError("New gameplay accounts already own physical items; preserve them rather than overwrite")
            material = Item(name=f"QA15 Material {suffix}", type="material", slot_type="artifact")
            helmet = Item(name=f"QA15 Forged Helmet {suffix}", type="helmet", slot_type="helmet", bonus_defense=3)
            book = Item(name=f"QA15 Helmet Recipe {suffix}", type="artifact", slot_type="artifact")
            boots = Item(name=f"QA15 Stationary Boots {suffix}", type="equipment", slot_type="boots", bonus_defense=1)
            db.add_all([material, helmet, book, boots])
            await db.flush()
            resource_id = int(await db.scalar(select(func.coalesce(func.max(GameResource.id), 0)))) + 1
            resource = GameResource(id=resource_id, code="qa15_" + suffix, name="QA15 physical craft resource", category="basic")
            recipe = CraftRecipe(name=f"QA15 Helmet Forge {suffix}", item_type="helmet", grade=1,
                craft_time_sec=20, result_item_id=helmet.id,
                craft_policy={"success_probability": 1.0, "output_quantity": 1, "requires_registration": True,
                              "recipe_item_template_id": book.id, "consume_on_registration": False})
            db.add_all([resource, recipe])
            await db.flush()
            db.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id,
                                      item_template_id=material.id, quantity=2, type="physical"))
            placements = []
            for label, template, quantity, cell in (("material", material, 5, 0), ("recipe_book", book, 1, 6),
                                                     ("stationary_boots", boots, 1, 21)):
                instance = ItemInstance(owner_user_id=owner_id, template_item_id=template.id, stack_qty=quantity)
                db.add(instance)
                await db.flush()
                db.add_all([InventorySlot(user_id=owner_id, slot_index=cell, item_instance_id=instance.id),
                    ItemOwnership(item_instance_id=instance.id, owner_user_id=owner_id, location_type="WAREHOUSE",
                                  warehouse_x=cell % 5, warehouse_y=cell // 5, version=1)])
                placements.append({"label": label, "item_instance_id": instance.id, "template_id": template.id,
                                   "quantity": quantity, "cell": cell, "version": 1})
            return {"owner_user_id": owner_id, "recipe_id": recipe.id, "recipe_name": recipe.name,
                    "recipe_book_template_id": book.id, "result_helmet_template_id": helmet.id,
                    "material_template_id": material.id, "craft_duration_seconds": 20,
                    "material_requirement": 2, "physical_items": placements}


def prepare_gameplay():
    """Prepare private login material and scoped game content; never start API."""
    if not (ROOT / "gameplay-provision.json").is_file():
        raise RuntimeError("Provision the new gameplay database first")
    identity = _gameplay_api_identity()
    path = PRIVATE / "gameplay-accounts.json"
    if path.exists() or (ROOT / "gameplay-preparation.json").exists():
        raise RuntimeError("Gameplay accounts/preparation already exist; preserve the earlier evidence")
    suffix = uuid4().hex[:8]
    accounts = [{"label": label, "nickname": f"QA15_{label}_{suffix}",
                 "email": f"arenaqa15{label.lower()}{suffix}@example.com", "password": secrets.token_urlsafe(27),
                 "hero_operation_id": str(uuid4())} for label in ("A", "B", "C")]
    private_receipt = {"database": GAMEPLAYDB, "api_port": GAMEPLAY_API_PORT, "accounts": accounts,
                       "prepared": False, "created_utc": datetime.now(timezone.utc).isoformat()}
    def checkpoint():
        path.write_text(json.dumps(private_receipt, ensure_ascii=True, indent=2), encoding="utf-8")
    checkpoint()
    for account in accounts:
        registered, _ = _gameplay_http("/auth/register", method="POST", body={
            "email": account["email"], "nickname": account["nickname"], "password": account["password"]})
        account["user_id"] = registered["id"]
        checkpoint()
        login, _ = _gameplay_http("/auth/login", method="POST", body={"login": account["nickname"], "password": account["password"]})
        account.update(access_token=login["access_token"], refresh_token=login["refresh_token"])
        checkpoint()
        hero, _ = _gameplay_http("/heroes/generate", method="POST", token=account["access_token"],
            headers={"Idempotency-Key": account["hero_operation_id"]}, body={"locale": "uk", "boost_amount": 0})
        account["hero_id"] = hero["id"]
        checkpoint()
    inventory = asyncio.run(_seed_gameplay_inventory(accounts, suffix))
    private_receipt.update(prepared=True, inventory=inventory)
    checkpoint()
    result = {**identity, "accounts": [{key: account[key] for key in ("label", "nickname", "user_id", "hero_id", "hero_operation_id")}
                                     for account in accounts], "inventory": inventory,
              "input_provenance": "SCRIPTED ordinary register/login and UUID-idempotent hero API; scoped ORM inventory setup",
              "credentials": "Only .private/gameplay-accounts.json; absent from this public receipt",
              "environment": "owned Windows PG15/API player-journey fixture, not laptop", "process_actions": 0}
    write("gameplay-preparation.json", result)
    return result


def negative_preparation():
    """Native failure/retry on one additional explicitly test-owned database."""
    create_database(FAILDB)
    command("schema-negative-0053", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "0053_recipe_widget_policy"], environment=env(FAILDB), timeout=120)
    seed_representative(FAILDB)
    before = snapshot(FAILDB)
    write("negative-before-0053.json", before)
    backup_failure = prepare(FAILDB, "negative-backup-pgdata-refused", {"backup_directory": str(DATA / "forbidden-backup")})
    if backup_failure["ok"] or backup_failure["code"] != "BACKUP_LOCATION_INVALID":
        raise RuntimeError("Invalid backup location did not fail before migrations")
    if snapshot(FAILDB) != before:
        raise RuntimeError("Backup failure changed representative data/schema")
    # This trigger belongs solely to FAILDB and deliberately raises a native
    # PostgreSQL DDL error during real revision 0055. No migration source is
    # patched, and revision 0054 must roll back with the enclosing transaction.
    with closing(connect(FAILDB)) as connection, connection.cursor() as cursor:
        cursor.execute("""CREATE FUNCTION control_acceptance_reject_fixed_table() RETURNS event_trigger
            LANGUAGE plpgsql AS $$ BEGIN
              IF current_query() ~* 'CREATE[[:space:]]+TABLE[[:space:]]+fixed_bet_offers' THEN
                RAISE EXCEPTION 'CONTROL_ACCEPTANCE_INJECTED_0055_DDL_FAILURE';
              END IF;
            END $$""")
        cursor.execute("CREATE EVENT TRIGGER control_acceptance_0055_failure ON ddl_command_start WHEN TAG IN ('CREATE TABLE') EXECUTE FUNCTION control_acceptance_reject_fixed_table()")
    migration_failure = prepare(FAILDB, "negative-migration-original-failure")
    after_failure = snapshot(FAILDB)
    write("negative-after-migration-failure.json", after_failure)
    with closing(connect(FAILDB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='combat_execution_jobs' AND column_name='arena_key'")
        rolled_back = cursor.fetchone()[0] == 0
    if migration_failure["ok"] or migration_failure.get("failed_revision") != "0055_fixed_coin_betting":
        raise RuntimeError("Native DDL failure was not attributed to actual revision 0055")
    if "CONTROL_ACCEPTANCE_INJECTED_0055_DDL_FAILURE" not in migration_failure.get("message", ""):
        raise RuntimeError("Native migration error was not retained")
    if not migration_failure.get("backup_path") or not Path(migration_failure["backup_path"]).is_file():
        raise RuntimeError("Migration failure lost its completed backup")
    if after_failure != before or not rolled_back:
        raise RuntimeError("Failed migration did not roll its actual 0054 DDL back atomically")
    # Repair only the deliberately installed fixture failure; retain original
    # failure JSON and backup, then retry from the unchanged real 0053 marker.
    with closing(connect(FAILDB)) as connection, connection.cursor() as cursor:
        cursor.execute("DROP EVENT TRIGGER control_acceptance_0055_failure")
        cursor.execute("DROP FUNCTION control_acceptance_reject_fixed_table()")
    retry = prepare(FAILDB, "negative-safe-retry")
    after_retry = snapshot(FAILDB)
    write("negative-after-retry.json", after_retry)
    if not retry["ok"] or before["users"] != after_retry["users"] or before["representative_rows"] != after_retry["representative_rows"]:
        raise RuntimeError("Safe retry failed or changed representative data")
    result = {"environment": "owned isolated Windows PostgreSQL 15.18, not laptop",
              "backup_failure": backup_failure["code"], "backup_failure_zero_mutations": True,
              "migration_failure": migration_failure["code"], "failed_revision": migration_failure["failed_revision"],
              "native_error_preserved": True, "original_backup_preserved": migration_failure["backup_path"],
              "failed_transaction_revision": after_failure["revisions"], "actual_0054_ddl_rolled_back": rolled_back,
              "retry_revision": after_retry["revisions"], "records_unchanged": True}
    write("RESULT-negative.json", result)
    return result


def capture_gui_ready():
    """Public same-account SQL/HTTP/process evidence; never export the token."""
    import psutil
    launcher = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER"
    registry = json.loads((launcher / "artifacts/server-control-center/runtime/.private/managed-api.json").read_text(encoding="utf-8"))
    target = registry.get("target") or {}
    if target.get("port") != API_PORT or (target.get("database") or {}).get("name") != GUIDB:
        raise RuntimeError("Private managed registry selects another target; no monitor request sent")
    parent = psutil.Process(registry["pid"])
    if parent.create_time() != registry["created"] or parent.exe() != registry["executable"]:
        raise RuntimeError("Managed process identity changed")
    tree = [parent, *parent.children(recursive=True)]
    pids = {item.pid for item in tree}
    processes = []
    for process in tree:
        processes.append({"pid": process.pid, "parent_pid": process.ppid(), "created": process.create_time(),
                          "name": process.name(), "executable": process.exe()})
    request = urllib.request.Request(f"http://127.0.0.1:{API_PORT}/health/ready")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        health_status, health = response.status, json.loads(response.read())
    request = urllib.request.Request(f"http://127.0.0.1:{API_PORT}/control-center/status", headers={"Authorization": "Bearer " + registry["token"]})
    with opener.open(request, timeout=5) as response:
        monitor_status, monitor = response.status, json.loads(response.read())
    api_identity = monitor.get("identity") or {}
    if api_identity.get("pid") not in pids or Path(api_identity.get("backend_root", "")).resolve() != SERVER.resolve() or api_identity.get("managed") is not True:
        raise RuntimeError("Authenticated monitor does not identify this managed backend tree")
    listeners = [{"address": connection.laddr.ip, "port": connection.laddr.port, "pid": connection.pid}
                 for connection in psutil.net_connections(kind="inet")
                 if connection.status == psutil.CONN_LISTEN and connection.laddr.port in {PORT, API_PORT}]
    api_listeners = [row for row in listeners if row["port"] == API_PORT]
    owned_listener = bool(api_listeners) and all(row["pid"] in pids for row in api_listeners)
    before = json.loads((ROOT / "gui-before-0053.json").read_text(encoding="utf-8"))
    after = snapshot(GUIDB)
    # JSON baselines use lists while psycopg returns tuples; compare their
    # serialized values, not the incidental Python container types.
    rows_unchanged = (json.dumps(before["users"]) == json.dumps(after["users"])
                      and json.dumps(before["representative_rows"]) == json.dumps(after["representative_rows"]))
    with closing(connect(GUIDB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_port(), current_setting('data_directory'), current_setting('server_version'), system_identifier::text FROM pg_control_system()")
        database, port, data, version, system_id = cursor.fetchone()
    version_process = subprocess.run([registry["executable"], "--version"], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
    strict_ready = health_status == 200 and health.get("status") == "ready" and health.get("ready") is True and health.get("code") == "READY"
    result = {"captured_utc": datetime.now(timezone.utc).isoformat(), "environment": "actual existing BAT and GUI on Windows fixture, not laptop",
              "health": {"http_status": health_status, "body": health, "strict_ready": strict_ready},
              "monitor": {"http_status": monitor_status, "identity": api_identity, "startup": monitor.get("startup"),
                          "startup_complete": monitor.get("startup_complete"), "shutdown_in_progress": monitor.get("shutdown_in_progress"),
                          "active_workers": (monitor.get("metrics") or {}).get("active_workers")},
              "sql_identity": {"database": database, "port": port, "data_directory": data, "server_version": version, "system_identifier": system_id},
              "before": before, "after": after, "representative_rows_unchanged": rows_unchanged,
              "managed_process_tree": processes, "listeners": listeners, "api_listener_owned": owned_listener,
              "logical_managed_api_instances": 1 if owned_listener else None,
              "os_process_count_in_managed_tree": len(processes),
              "selected_python_version": version_process.stdout.strip(), "helper_python_version": sys.version.split()[0],
              "input_provenance": "START input provenance pending operator confirmation; these are read-only HTTP/SQL checks"}
    write("gui-actual-ready.json", result)
    if not strict_ready or not owned_listener or not rows_unchanged:
        raise RuntimeError("GUI readiness/ownership/retained-record acceptance failed; receipt preserved")
    return {"strict_ready": strict_ready, "actual_revision": after["revisions"], "representative_rows_unchanged": rows_unchanged,
            "logical_managed_api_instances": result["logical_managed_api_instances"], "os_process_count_in_managed_tree": len(processes),
            "python_version": result["selected_python_version"], "evidence": str(ROOT / "gui-actual-ready.json")}


def restore_gui_backup():
    launcher = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER"
    backup = launcher / "artifacts/server-control-center/runtime/database-backups/arena_control_20261213_gui_test-20261213T105509.860255Z.sql"
    if not backup.is_file() or backup.stat().st_size < 100:
        raise RuntimeError("Expected actual GUI-created SQL backup is missing")
    before = json.loads((ROOT / "gui-before-0053.json").read_text(encoding="utf-8"))
    create_database(GUIRESTORE)
    command("restore-actual-gui-backup", [PG / "psql.exe", "--no-password", "--set", "ON_ERROR_STOP=1", "--file", backup], environment=env(GUIRESTORE), timeout=90)
    restored = snapshot(GUIRESTORE)
    same = (restored["revisions"] == before["revisions"]
            and json.dumps(restored["users"]) == json.dumps(before["users"])
            and json.dumps(restored["representative_rows"]) == json.dumps(before["representative_rows"]))
    result = {"backup": str(backup), "backup_size": backup.stat().st_size,
              "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(), "restored": restored,
              "matches_original_0053": same, "environment": "isolated PostgreSQL15.18, not laptop"}
    write("gui-backup-restore.json", result)
    if not same:
        raise RuntimeError("Actual GUI backup did not restore original 0053 records/revision")
    return result


def health_regressions():
    """Existing pytest conftest may truncate only this freshly created DB."""
    untouched_before = {name: snapshot(name) for name in (DB, GUIDB)}
    create_database(HEALTHDB)
    command("schema-health-head", [sys.executable, "-B", "-m", "alembic", "-c", SERVER / "alembic.ini", "upgrade", "head"], environment=env(HEALTHDB), timeout=120)
    # This authenticated identity guard runs before the pytest process exists.
    # Its conftest is allowed to truncate this new _health_test DB only.
    with closing(connect(HEALTHDB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_port(), current_setting('data_directory'), system_identifier::text FROM pg_control_system()")
        database, port, data, system_id = cursor.fetchone()
        cursor.execute("SELECT version_num FROM alembic_version")
        revisions = [row[0] for row in cursor.fetchall()]
        if database != HEALTHDB or not database.endswith("_health_test") or port != PORT or Path(data).resolve() != DATA.resolve():
            raise RuntimeError("Refusing pytest truncation: health fixture identity mismatch")
        marker = json.loads((ROOT / MARKER).read_text(encoding="utf-8"))
        if system_id != marker["system_identifier"]:
            raise RuntimeError("Refusing pytest truncation: health cluster system identifier mismatch")
    write("health-pytest-before-identity.json", {"database": database, "port": port, "data_directory": data,
        "system_identifier": system_id, "revisions": revisions, "truncate_scope": "only new explicitly owned _health_test database"})
    receipt = command("pytest-operational-health-gate", [sys.executable, "-B", "-m", "pytest",
        "tests/test_operational_health_gate.py", "-q", "--tb=short", "--maxfail=1"], environment=env(HEALTHDB), timeout=120)
    untouched_after = {name: snapshot(name) for name in (DB, GUIDB)}
    if untouched_before != untouched_after:
        raise RuntimeError("Main or GUI acceptance rows changed during isolated health pytest")
    result = {"database": HEALTHDB, "postgres_version": "15.18", "revisions": revisions,
              "environment": "existing pytest on isolated Windows PostgreSQL fixture, not laptop",
              "pytest": receipt, "main_and_gui_snapshots_unchanged": True}
    write("RESULT-health-pytest.json", result)
    return result


def exercise_preparation():
    before = snapshot(DB)
    write("before-0053.json", before)
    first = prepare(DB, "prepare-0053-to-head")
    write("after-prepare.json", snapshot(DB))
    if not first["ok"]:
        raise RuntimeError("Real preparation failed; see retained prepare-0053-to-head.json")
    after = snapshot(DB)
    if before["users"] != after["users"] or before["representative_rows"] != after["representative_rows"]:
        raise RuntimeError("Representative records changed")
    create_database(RESTORE)
    command("restore-backup", [PG / "psql.exe", "--no-password", "--set", "ON_ERROR_STOP=1", "--file", first["backup_path"]], environment=env(RESTORE), timeout=90)
    restored = snapshot(RESTORE)
    write("restored-0053.json", restored)
    if before["users"] != restored["users"] or before["representative_rows"] != restored["representative_rows"] or before["revisions"] != restored["revisions"]:
        raise RuntimeError("Backup restore differs from original 0053 records/revision")
    second = prepare(DB, "prepare-current-again")
    if not second["ok"] or second["migrated_revisions"] or second["backup_path"]:
        raise RuntimeError("Current schema performed backup/migration")
    result = {"postgres_version": "15.18", "environment": "isolated Windows fixture, not laptop",
              "revision_before": before["revisions"], "revision_after": after["revisions"],
              "migrated_revisions": first["migrated_revisions"], "backup": first["backup"],
              "backup_restored_revision": restored["revisions"], "records_unchanged": True,
              "current_schema_zero_migrations": True, "current_schema_zero_backups": True,
              "api": "NOT VERIFIED by this direct preparation helper"}
    write("RESULT.json", result)
    return result


def state():
    checked_root()
    result = {"data": str(DATA), "port": PORT, "listener_present": not is_free(PORT),
              "pid_file_present": (DATA / "postmaster.pid").exists()}
    if result["listener_present"]:
        with closing(connect(ADMIN_DB, readonly=True)) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT version(), system_identifier::text FROM pg_control_system()")
            result["version"], result["system_identifier"] = cursor.fetchone()
    write("STATE.json", result)
    return result


def serve_gameplay(resume=False):
    """Keep the real panel controller alive for this owned interactive QA.

    This is test orchestration, not a second operator entry point. The normal
    START implementation owns preparation, API process and normal STOP.
    """
    checked_root()
    provision = json.loads((ROOT / "gameplay-provision.json").read_text(encoding="utf-8"))
    if provision.get("database") != GAMEPLAYDB:
        raise RuntimeError("Wrong gameplay fixture receipt")
    with closing(connect(GAMEPLAYDB, readonly=True)):
        pass
    if not is_free(GAMEPLAY_API_PORT):
        raise RuntimeError("Gameplay API port is occupied; never start a second owner")
    suffix = "-resume" if resume else ""
    stop_file = PRIVATE / ("gameplay-stop" + suffix + "-request.txt")
    if stop_file.exists():
        raise RuntimeError("Previous gameplay session stop marker exists; preserve that session")
    sys.path.insert(0, str(WORKSPACE / "ARENA_SERVER_ONE_LUNCHER/scripts"))
    from server_control.runtime import ControlRuntime
    from unittest.mock import patch
    environment = env(GAMEPLAYDB)
    environment.update(ARENA_POSTGRES_HOME=str(PG.parent), ARENA_POSTGRES_DATA=str(DATA))
    with patch.dict(os.environ, environment, clear=True):
        controller = ControlRuntime(WORKSPACE / "ARENA_SERVER_ONE_LUNCHER")
        try:
            result = controller.start()
            write("gameplay-runtime-start" + suffix + ".json", result)
            if not result.get("ok") or controller.config.get("port") != GAMEPLAY_API_PORT or controller.config["database"].get("name") != GAMEPLAYDB:
                raise RuntimeError("Real managed gameplay START failed; see retained startup receipt")
            if resume:
                result = controller.restart()
                write("gameplay-runtime-restart-resume.json", result)
                if not result.get("ok"):
                    raise RuntimeError("Managed gameplay RESTART failed; preserve the original result")
            print(json.dumps({"phase": "GAMEPLAY_READY", "api_port": GAMEPLAY_API_PORT,
                              "database": GAMEPLAYDB, "input_method": "scripted normal ControlRuntime.start"}), flush=True)
            deadline = time.monotonic() + 1800
            while time.monotonic() < deadline and not stop_file.exists():
                if controller._process is None or controller._process.poll() is not None:
                    raise RuntimeError("Owned gameplay API exited during the test")
                time.sleep(0.25)
        finally:
            stopped = controller.stop()
            write("gameplay-runtime-stop" + suffix + ".json", stopped)
    return {"stopped": bool(stopped.get("ok")), "api_port": GAMEPLAY_API_PORT}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("init", "start", "run", "resume-fixture-setup", "provision-gui", "provision-overlay", "provision-overlay-next", "provision-gameplay", "prepare-gameplay", "serve-gameplay", "serve-gameplay-resume", "negative-preparation", "capture-gui-ready", "restore-gui-backup", "health-regressions", "stop", "state"))
    args = parser.parse_args()
    operations = {"init": initialize, "start": start, "run": run, "resume-fixture-setup": resume_fixture_setup,
                  "provision-gui": provision_gui, "provision-overlay": provision_overlay,
                  "provision-overlay-next": provision_overlay_next, "negative-preparation": negative_preparation,
                  "provision-gameplay": provision_gameplay,
                  "prepare-gameplay": prepare_gameplay,
                  "serve-gameplay": serve_gameplay,
                  "serve-gameplay-resume": lambda: serve_gameplay(resume=True),
                  "capture-gui-ready": capture_gui_ready, "restore-gui-backup": restore_gui_backup,
                  "health-regressions": health_regressions, "stop": stop, "state": state}
    print(json.dumps(operations[args.operation](), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
