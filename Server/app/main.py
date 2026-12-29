import os
# app.core.config owns the single installation dotenv and source precedence.
# An earlier implicit load_dotenv() here could load a different legacy file,
# make it look like process configuration, and split API/migration DB targets.

import logging
import urllib.parse
import asyncpg
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from app.core.log_config import setup_logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy.exc import SQLAlchemyError
import time
import json
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from app.core.redis_cache import redis_cache

from app.core.config import settings, validate_crafting_operational_settings
from app.services.combat_v2.authority_mode import resolve_combat_v2_authority_decision
from app.database.session import create_db_and_tables, AsyncSessionLocal, engine
from app.routers import auth, hero, auction, bid, announcement, inventory, equipment, chat
from app.routers import training
from app.tasks.cleanup import delete_old_heroes_task, cleanup_contact_previews_task
from app.tasks.auctions import close_expired_auctions_task, run_auction_sweep_once
from app.tasks.crafting import craft_completion_task, new_worker_state
from app.tasks.healing import close_finished_healing_task
from app.services.tactical_room_cleanup import cleanup_stale_tactical_rooms
from app.routers.health import router as health_router
from app.routers.control_center import router as control_center_router
from app.services.connection_presence import ConnectionPresence, WebSocketPresenceMiddleware
from app.services.control_center_startup import managed_startup, verify_existing_database
from app.routers.battle import router as battle_router
from app.routers.raid import router as raid_router
from app.routers.craft import router as craft_router
from app.routers.pvp import router as pvp_router
from app.routers.tournaments import router as tournaments_router
from app.routers.events import router as events_router
from app.routers.server import router as server_router
from app.routers.auctions_ws import router as auctions_ws_router
from app.routers.battle_room import router as battle_room_router
from app.routers.battle_rooms import router as battle_rooms_router
from app.routers.resources import router as resources_router
from app.routers.armor import router as armor_router
from app.routers.clan import router as clan_router
from app.routers.clan_ws import router as clan_ws_router
from app.routers.live_battle import router as live_battle_router
from app.routers.internal_combat_v2 import router as internal_combat_v2_router
from app.routers.combat_replays import router as combat_replays_router
from app.routers.raid_boss import (
    router as raid_boss_router,
    rooms_router as raid_rooms_router,
    coalition_router as raid_coalition_router,
    access_router as raid_access_router,
)
from app.routers.raid_lifecycle import router as raid_lifecycle_router
from app.routers.daily_quests import router as daily_quests_router
from app.routers.betting import router as betting_router
from app.routers.healing import router as healing_router
from app.routers.resurrection import router as resurrection_router
from app.routers.currency_shop import router as currency_shop_router
from app.routers.alliance import router as alliance_router
from app.routers.sponsorship import router as sponsorship_router

setup_logging()

tags_metadata = [
    {"name": "Auth", "description": "Authentication and user management."},
    {"name": "Heroes", "description": "Hero CRUD and management."},
    {"name": "Auction", "description": "Auction and bidding endpoints."},
    {"name": "Announcement", "description": "System announcements."},
    {"name": "Inventory", "description": "Inventory management."},
    {"name": "Equipment", "description": "Hero equipment management."},
    {"name": "Health", "description": "Healthcheck and monitoring."},
]

def _to_sync_db_url(async_url: str) -> str:
    """Convert an asyncpg/aiosqlite URL to the matching sync driver URL for Alembic."""
    return (
        async_url
        .replace("postgresql+asyncpg://", "postgresql+psycopg2://")
        .replace("sqlite+aiosqlite://", "sqlite://")
    )


def _run_alembic_upgrade() -> None:
    """Run ``alembic upgrade head`` synchronously.

    Called from the async lifespan via ``run_in_executor`` so sync Alembic
    code never blocks the event loop.

    Critical: the Alembic config is given the *same* DATABASE_URL that the
    FastAPI application uses (converted to a sync driver).  We do NOT rely on
    env.py's own load_dotenv / os.getenv path because that path can silently
    fall back to the SQLite default when the environment variable is scoped
    only to the async worker threads.
    """
    from pathlib import Path
    from alembic.config import Config as AlembicConfig
    from alembic import command as alembic_command

    # Locate alembic.ini relative to this file: Server/app/main.py → Server/alembic.ini
    ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    if not ini_path.exists():
        logging.warning("[ALEMBIC] alembic.ini not found at %s — skipping auto-upgrade", ini_path)
        return

    # Derive the sync URL from the *application's* DATABASE_URL so we are
    # guaranteed to target the same database the FastAPI app connects to.
    # This prevents the "migration runs against SQLite while app uses Postgres"
    # split-brain failure that occurs when env.py falls back to its SQLite default.
    sync_url = _to_sync_db_url(settings.DATABASE_URL)
    logging.info("[ALEMBIC] running upgrade head against: %s",
                 sync_url.split("@")[-1] if "@" in sync_url else sync_url)  # hide credentials

    cfg = AlembicConfig(str(ini_path))
    # Pin script_location to an absolute path so it resolves correctly
    # regardless of the working directory at process start.
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    # *** Explicitly set the database URL on the config object ***
    # env.py also calls config.set_main_option("sqlalchemy.url", ...) but that
    # relies on os.getenv which can fail silently.  Setting it here first and
    # marking it so env.py won't overwrite it ensures Alembic always uses the
    # same URL as the application.
    cfg.set_main_option("sqlalchemy.url", sync_url)

    try:
        alembic_command.upgrade(cfg, "head")
        logging.info("[ALEMBIC] upgrade head completed successfully")
    except Exception:
        logging.exception("[ALEMBIC] upgrade head failed — server will continue but DB may be out of sync")


def _combat_v2_replay_generation_status() -> str:
    decision = resolve_combat_v2_authority_decision()
    if decision.effective_mode.value == "dual_run_compare" and not settings.COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED:
        return "compare_only_no_completed_replay"
    return decision.effective_mode.value


def _log_combat_v2_config() -> None:
    decision = resolve_combat_v2_authority_decision()
    logging.info(
        "combat_v2.config requested_mode=%s effective_mode=%s reason=%s valid=%s "
        "require_allowlist=%s allowlist_entry_count=%s fallback_allowed=%s replay_generation=%s app_env=%s source=%s",
        decision.requested_mode,
        decision.effective_mode.value,
        decision.reason_code.value,
        decision.configuration_valid,
        str(decision.allowlist_required).lower(),
        decision.allowlist_entry_count,
        str(decision.fallback_allowed).lower(),
        _combat_v2_replay_generation_status(),
        decision.environment,
        decision.configuration_source,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    managed = managed_startup()
    app.state.control_started_at = time.monotonic()
    # Operational state is owned by this FastAPI app instance.  It is reset on
    # every lifespan entry so test apps and multiple workers cannot inherit a
    # stale readiness result from another process.
    app.state.startup_complete = False
    app.state.shutdown_in_progress = False
    app.state.startup_checks = {
        "database_initialization": False,
        "seed_bootstrap": False,
        "auction_initialization": False,
        "stale_room_initialization": False,
        "background_tasks": False,
        "startup_failure": False,
        "crafting_configuration": False,
    }
    app.state.crafting_worker_state = new_worker_state()
    try:
        validate_crafting_operational_settings()
        app.state.startup_checks["crafting_configuration"] = True
    except Exception:
        app.state.startup_checks["startup_failure"] = True
        logging.exception("[CRAFT] invalid operational worker configuration")
    _log_combat_v2_config()
    database_ready = True
    try:
        if managed:
            # The desktop has already authenticated, backed up and upgraded
            # through its single serialized preparation owner. Lifespan only
            # admits the verified schema; it never races that owner.
            await verify_existing_database(engine, settings.DATABASE_URL)
        else:
            await wait_for_postgres_ready()
            await create_database_if_not_exists()
            await create_db_and_tables()
        app.state.startup_checks["database_initialization"] = True
    except Exception:
        # Keep the process alive for diagnostics.  /health/live remains useful
        # for restart decisions while /health/ready returns 503 until the DB
        # probe recovers.  No request path is admitted by this state.
        database_ready = False
        app.state.startup_checks["startup_failure"] = True
        logging.exception("[STARTUP] database initialization failed; serving diagnostics only")

    # Apply any pending Alembic migrations before accepting traffic (optional).
    # IMPORTANT: In production, migrations are typically run externally before Uvicorn starts.
    # Running Alembic again here can hang startup due to locks or environment mismatch.
    if not managed and settings.RUN_ALEMBIC_ON_STARTUP and database_ready:
        loop = asyncio.get_event_loop()
        try:
            await asyncio.wait_for(
                loop.run_in_executor(None, _run_alembic_upgrade),
                timeout=max(5.0, float(settings.ALEMBIC_STARTUP_TIMEOUT_SECONDS)),
            )
        except asyncio.TimeoutError:
            app.state.startup_checks["startup_failure"] = True
            logging.error(
                "[ALEMBIC] startup upgrade timed out after %ss; continuing startup without waiting",
                settings.ALEMBIC_STARTUP_TIMEOUT_SECONDS,
            )
        except Exception:
            app.state.startup_checks["startup_failure"] = True
            logging.exception("[ALEMBIC] startup upgrade failed; continuing startup")
    else:
        logging.info(
            "[ALEMBIC] lifespan upgrade skipped (enabled=%s database_ready=%s; managed preparation owns migrations)",
            settings.RUN_ALEMBIC_ON_STARTUP,
            database_ready,
        )

    # Seed reference data (resources, armor items, set bonuses)
    try:
        if not database_ready:
            raise RuntimeError("database initialization unavailable")
        if not managed:
            from app.database.seeds.resources_seed import seed_resources
            from app.database.seeds.armor_seed import seed_armor
            async with AsyncSessionLocal() as _seed_session:
                await seed_resources(_seed_session)
                await seed_armor(_seed_session)
        app.state.startup_checks["seed_bootstrap"] = True
    except Exception:
        logging.exception("[SEED] startup seed failed; continuing")

    if settings.REDIS_URL and database_ready:
        try:
            await redis_cache.connect()
        except Exception:
            app.state.startup_checks["startup_failure"] = True
            logging.exception("[REDIS] startup connection failed; serving diagnostics only")

    try:
        if not database_ready:
            raise RuntimeError("database initialization unavailable")
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await run_auction_sweep_once(session)
        app.state.startup_checks["auction_initialization"] = True
    except Exception:
        logging.exception("[AUCTION] startup sweep failed; continuing application startup")

    try:
        if not database_ready:
            raise RuntimeError("database initialization unavailable")
        async with AsyncSessionLocal() as session:
            async with session.begin():
                result = await cleanup_stale_tactical_rooms(
                    session,
                    stale_minutes=settings.TACTICAL_ROOM_STALE_MINUTES,
                )
                logging.info(
                    "[ROOM CLEANUP] startup stale tactical sweep cleaned=%s checked=%s threshold_minutes=%s",
                    result.get("cleaned", 0),
                    result.get("checked", 0),
                    settings.TACTICAL_ROOM_STALE_MINUTES,
                )
        app.state.startup_checks["stale_room_initialization"] = True
    except Exception:
        logging.exception("[ROOM CLEANUP] startup stale tactical sweep failed; continuing application startup")

    execution_stack = AsyncExitStack()
    if database_ready:
        try:
            from app.services.battle_execution.application import automatic_duel_runtime
            await execution_stack.enter_async_context(automatic_duel_runtime(app, settings))
            app.state.startup_checks["automatic_duel_execution"] = True
        except Exception:
            app.state.startup_checks["automatic_duel_execution"] = False
            app.state.startup_checks["startup_failure"] = True
            logging.exception("[DUEL] durable execution startup failed")
    cleanup_task = asyncio.create_task(delete_old_heroes_task()) if database_ready else None
    contact_cleanup_task = asyncio.create_task(cleanup_contact_previews_task()) if database_ready else None
    auctions_task = asyncio.create_task(close_expired_auctions_task()) if database_ready else None
    healing_task = asyncio.create_task(close_finished_healing_task()) if database_ready else None
    crafting_task = asyncio.create_task(craft_completion_task(worker_state=app.state.crafting_worker_state)) if (
        database_ready and app.state.startup_checks["crafting_configuration"] and settings.CRAFT_WORKER_ENABLED
    ) else None
    app.state.cleanup_task = cleanup_task
    app.state.contact_cleanup_task = contact_cleanup_task
    app.state.auctions_task = auctions_task
    app.state.healing_task = healing_task
    app.state.crafting_task = crafting_task
    app.state.startup_checks["background_tasks"] = bool(
        database_ready and cleanup_task is not None and auctions_task is not None
        and (crafting_task is not None or not settings.CRAFT_WORKER_ENABLED)
    )
    app.state.startup_complete = True

    try:
        yield
    finally:
        app.state.shutdown_in_progress = True
        app.state.startup_complete = False
        app.state.startup_checks["background_tasks"] = False
        for task in (cleanup_task, contact_cleanup_task, auctions_task, healing_task, crafting_task):
            if task is None:
                continue
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        await execution_stack.aclose()
        await engine.dispose()

        if settings.REDIS_URL:
            await redis_cache.close()


app = FastAPI(title="Hero Manager API", openapi_tags=tags_metadata, lifespan=lifespan)
app.state.control_presence = ConnectionPresence()
app.add_middleware(WebSocketPresenceMiddleware, registry=app.state.control_presence)

# Rate limiter
limiter = Limiter(key_func=get_remote_address, default_limits=["10/second"])
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS middleware (адаптовано для Godot та браузерів)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,  # Виправлено: використовуємо список з конфігу
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Diagnostic middleware: log EVERY incoming request/response ──
# Enabled via HTTP_TRACE=true to avoid noisy logs by default.
if settings.HTTP_TRACE:
    # NOTE: Redact auth cookies/headers; never log bodies unless HTTP_TRACE_BODIES=true.
    _TRACE_HTTP_LIMIT = 4000
    _SENSITIVE_HEADER_KEYS = {"authorization", "cookie", "set-cookie"}
    _SENSITIVE_JSON_KEYS = {
        "password",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "jwt",
        "jwt_secret",
        "jwt_secret_key",
    }

    def _redact_headers(headers: dict) -> dict:
        out = {}
        for k, v in headers.items():
            lk = str(k).lower()
            if lk in _SENSITIVE_HEADER_KEYS:
                out[k] = "<redacted>"
            else:
                out[k] = v
        return out

    def _redact_json(value):
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if str(k).lower() in _SENSITIVE_JSON_KEYS:
                    out[k] = "<redacted>"
                else:
                    out[k] = _redact_json(v)
            return out
        if isinstance(value, list):
            return [_redact_json(v) for v in value]
        return value

    @app.middleware("http")
    async def trace_http(request: Request, call_next):
        t0 = time.perf_counter()
        # Metadata-only by default.
        try:
            body_bytes = b""
            if settings.HTTP_TRACE_BODIES:
                body_bytes = await request.body()

                async def _receive():
                    return {"type": "http.request", "body": body_bytes, "more_body": False}

                request._receive = _receive  # type: ignore[attr-defined]

            logging.info(
                "[HTTP REQUEST] %s %s headers=%s",
                request.method,
                request.url.path,
                _redact_headers(dict(request.headers)),
            )
            if settings.HTTP_TRACE_BODIES and body_bytes:
                preview = body_bytes.decode("utf-8", errors="replace")
                if len(preview) > _TRACE_HTTP_LIMIT:
                    preview = preview[:_TRACE_HTTP_LIMIT] + "…"
                # Best-effort JSON redaction
                if request.headers.get("content-type", "").startswith("application/json"):
                    try:
                        preview_obj = json.loads(preview)
                        preview = json.dumps(_redact_json(preview_obj), ensure_ascii=True)
                    except Exception:
                        pass
                logging.info("[HTTP REQUEST BODY] %s", preview)

            response = await call_next(request)
            dt_ms = int((time.perf_counter() - t0) * 1000)
            logging.info(
                "[HTTP RESPONSE] %s %s -> %d (%dms) headers=%s",
                request.method,
                request.url.path,
                response.status_code,
                dt_ms,
                _redact_headers(dict(response.headers)),
            )

            # Only capture and log bodies when explicitly enabled.
            if not settings.HTTP_TRACE_BODIES:
                return response

            # Avoid breaking streaming behavior: only capture if we have a body iterator.
            resp_body = b""
            async for chunk in response.body_iterator:
                resp_body += chunk

            resp_preview = resp_body.decode("utf-8", errors="replace")
            if len(resp_preview) > _TRACE_HTTP_LIMIT:
                resp_preview = resp_preview[:_TRACE_HTTP_LIMIT] + "…"
            ctype = (response.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                try:
                    resp_obj = json.loads(resp_preview)
                    resp_preview = json.dumps(_redact_json(resp_obj), ensure_ascii=True)
                except Exception:
                    pass
            logging.info("[HTTP RESPONSE BODY] %s", resp_preview)

            # Rebuild response because body_iterator was consumed
            return Response(
                content=resp_body,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=response.media_type,
            )
        except Exception:
            logging.exception("[HTTP TRACE] middleware failed")
            return await call_next(request)

# Обробники виключень
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    logging.error(f"HTTP error occurred: {exc.detail}")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )

from app.domain.management_health import ManagementHealthError

@app.exception_handler(ManagementHealthError)
async def management_health_exception_handler(request: Request, exc: ManagementHealthError):
    return JSONResponse(status_code=409, content={"detail": {
        "code": exc.code, "field": exc.field,
        "message": "Hero health data requires review; no automatic repair was applied.",
    }})

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    logging.error(f"Validation error: {exc.errors()}")
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder({"detail": exc.errors()}),
    )

@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError):
    # IMPORTANT: by default we do not leak DB details to clients.
    # For debugging, set EXPOSE_SQL_ERRORS=true to include the exception text in the response.
    logging.exception("Database error")
    expose = str(os.getenv("EXPOSE_SQL_ERRORS", "false")).lower() in ("1", "true", "yes")
    return JSONResponse(
        status_code=500,
        content={"detail": "Database error", "error": str(exc)} if expose else {"detail": "Database error"},
    )

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logging.exception("Unhandled error occurred")
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )

# Підключення маршрутів
app.include_router(auth.router, prefix="/auth", tags=["Auth"])
app.include_router(hero.router)
app.include_router(training.router)
app.include_router(auction.router)
app.include_router(bid.router)
app.include_router(announcement.router)
app.include_router(inventory.router)
app.include_router(equipment.router)
app.include_router(chat.router, tags=["Chat"])

# Створення бази, якщо відсутня
async def create_database_if_not_exists():
    # Skip database creation for SQLite (used in testing)
    if settings.DATABASE_URL.startswith("sqlite"):
        return
    url = settings.DATABASE_URL
    if url.startswith("postgresql+asyncpg://"):
        url_asyncpg = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    else:
        url_asyncpg = url
    parsed = urllib.parse.urlparse(url_asyncpg)
    db_name = parsed.path.lstrip("/")
    default_db = "postgres"

    conn = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        host=parsed.hostname,
        port=parsed.port or 5432,
        database=default_db,
        timeout=5,
    )
    exists = await conn.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1", db_name
    )
    if not exists:
        await conn.execute(f'CREATE DATABASE "{db_name}"')
    await conn.close()


async def wait_for_postgres_ready() -> None:
    """
    Wait until PostgreSQL is ready to accept connections.
    This handles crash-recovery windows after unclean shutdowns.
    """
    if settings.DATABASE_URL.startswith("sqlite"):
        return

    url = settings.DATABASE_URL
    if url.startswith("postgresql+asyncpg://"):
        check_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    else:
        check_url = url

    parsed = urllib.parse.urlparse(check_url)
    # Probe maintenance DB so readiness succeeds even before app DB is created.
    probe_db = "postgres"

    last_error: Exception | None = None
    for attempt in range(1, settings.DB_CONNECT_RETRIES + 1):
        try:
            conn = await asyncpg.connect(
                user=parsed.username,
                password=parsed.password,
                host=parsed.hostname,
                port=parsed.port or 5432,
                database=probe_db,
                timeout=5,
            )
            await conn.fetchval("SELECT 1")
            await conn.close()
            logging.info("[DB] PostgreSQL is ready (attempt %d)", attempt)
            return
        except Exception as exc:
            last_error = exc
            logging.warning(
                "[DB] PostgreSQL not ready yet (attempt %d/%d): %s",
                attempt,
                settings.DB_CONNECT_RETRIES,
                exc,
            )
            await asyncio.sleep(settings.DB_CONNECT_RETRY_DELAY_SECONDS)

    raise RuntimeError(f"PostgreSQL did not become ready in time: {last_error}")

# Add health router
app.include_router(health_router)
app.include_router(control_center_router)

# Add domain routers
app.include_router(battle_router)
app.include_router(raid_router)
app.include_router(craft_router)
app.include_router(pvp_router)
app.include_router(server_router)
app.include_router(battle_room_router)
app.include_router(battle_rooms_router)
app.include_router(resources_router)
app.include_router(armor_router)
app.include_router(live_battle_router)
app.include_router(internal_combat_v2_router)
app.include_router(combat_replays_router)
app.include_router(raid_boss_router)
app.include_router(raid_rooms_router)
app.include_router(raid_coalition_router)
app.include_router(raid_access_router)
app.include_router(raid_lifecycle_router)

# Game Systems v1
app.include_router(daily_quests_router)
app.include_router(betting_router)
from app.routers.fixed_betting import router as fixed_betting_router
app.include_router(fixed_betting_router)
app.include_router(healing_router)
app.include_router(resurrection_router)
app.include_router(currency_shop_router)
app.include_router(alliance_router)
app.include_router(sponsorship_router)


def include_optional_routers(target: FastAPI, options=settings) -> None:
    """Register routes frozen for the beta only when explicitly enabled.

    A disabled route does not exist for anyone, with or without a login. The
    code stays in place; see the switches in app.core.config.
    """
    if options.CLANS_ENABLED:
        target.include_router(clan_router)
        target.include_router(clan_ws_router)
    if options.EVENTS_ENABLED:
        target.include_router(events_router)
    if options.TOURNAMENTS_ENABLED:
        target.include_router(tournaments_router)
    if options.ANNOUNCEMENT_CREATE_ENABLED:
        target.include_router(announcement.create_router)
    if options.ANNOUNCEMENT_DELETE_ENABLED:
        target.include_router(announcement.delete_router)
    if options.SYSTEM_CHAT_WS_ENABLED:
        target.include_router(chat.system_ws_router, tags=["Chat"])
    if options.AUCTION_WS_ENABLED:
        target.include_router(auctions_ws_router, tags=["Auction WS"])


include_optional_routers(app)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",  # Виправлено: для запуску з кореня
        host=settings.HOST,
        port=settings.PORT,
        reload=True,
    )
