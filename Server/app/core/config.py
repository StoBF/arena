from typing import List
import hashlib
import os
import socket
from pathlib import Path

from dotenv import load_dotenv


_SERVER_ROOT = Path(__file__).resolve().parents[2]


def _resolve_configuration_file() -> Path:
    """Select one installation configuration for API, probes and migrations."""
    explicit = os.environ.get("ARENA_ENV_FILE")
    if explicit:
        candidate = Path(explicit).expanduser()
        if not candidate.is_absolute():
            candidate = _SERVER_ROOT / candidate
        candidate = candidate.resolve()
        if not candidate.is_file():
            raise ValueError(f"Не знайдено вибраний файл конфігурації: {candidate}")
        return candidate
    # Preserve the application's existing file when an update leaves app.env
    # beside it. ARENA_ENV_FILE is the explicit way to choose another file.
    application = _SERVER_ROOT / "app" / ".env"
    installed = _SERVER_ROOT / "app.env"
    return application if application.is_file() else installed if installed.is_file() else application


_ENV_PATH = _resolve_configuration_file()
CONFIGURATION_FILE = _ENV_PATH


def configuration_file() -> Path:
    """Compatibility accessor for the file actually selected by our loader."""
    return CONFIGURATION_FILE
_DEFAULT_SQLITE_PATH = (_SERVER_ROOT / "data" / "hero_manager.db").resolve()
_DEFAULT_SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)

# Tests must select their environment before importing application modules.  In
# test mode the developer .env is deliberately ignored: it may point at a real
# database and must never influence a pytest process.
_PROCESS_ENV_KEYS = frozenset(os.environ.keys())
_BOOTSTRAP_APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
if _BOOTSTRAP_APP_ENV not in ("test", "testing"):
    load_dotenv(_ENV_PATH)


def _environment_key(*names: str) -> str | None:
    for name in names:
        if name in _PROCESS_ENV_KEYS and name in os.environ:
            return name
    return next((name for name in names if name in os.environ), None)


def configuration_source(*names: str) -> str:
    """Return the highest-precedence source used for a setting.

    Process environment is captured before dotenv loading, so a value loaded
    from ``app/.env`` cannot be misreported as an explicit process override.
    Runtime monkeypatches are intentionally reported separately by the
    authority resolver when it receives explicit values.
    """

    name = _environment_key(*names)
    if name in _PROCESS_ENV_KEYS:
        return "process_environment"
    if name is not None:
        return "dotenv"
    return "default"


def _environment_value(*names: str, default: str) -> str:
    """Resolve aliases without letting dotenv shadow an explicit process value.

    Keep the canonical name first within each source, while process settings
    take precedence over values loaded from the installation's dotenv file.
    """

    name = _environment_key(*names)
    return os.environ[name] if name is not None else default


def _api_port() -> int:
    raw = _environment_value("PORT", "APP_PORT", default="8081")
    try:
        port = int(raw)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        name = _environment_key("PORT", "APP_PORT") or "PORT"
        source = {"process_environment": "середовище процесу", "dotenv": str(_ENV_PATH),
                  "default": "типові налаштування"}[configuration_source("PORT", "APP_PORT")]
        # Raise outside the conversion handler so an accidental secret in the
        # supplied value cannot appear in a chained int() ValueError.
        raise ValueError(f"Некоректний порт API: {name} ({source}). "
                         "Вкажіть ціле число від 1 до 65535 у цьому джерелі та повторіть запуск.")
    return port


def _is_local_development_env(raw_env: str | None) -> bool:
    return str(raw_env or "").strip().lower() in ("development", "dev", "local", "test", "testing")


def _default_combat_v2_authority_mode_for_env(raw_env: str | None) -> str:
    return "full_authority" if _is_local_development_env(raw_env) else "disabled"


def _default_combat_v2_require_allowlist_for_env(raw_env: str | None) -> str:
    return "false" if _is_local_development_env(raw_env) else "true"


_APP_ENV = os.getenv("APP_ENV", "development")
_DEFAULT_COMBAT_V2_AUTHORITY_MODE = _default_combat_v2_authority_mode_for_env(_APP_ENV)
_DEFAULT_COMBAT_V2_REQUIRE_ALLOWLIST = _default_combat_v2_require_allowlist_for_env(_APP_ENV)


def _env_bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_positive(name: str, default: int) -> int:
    """A mistyped limit must stop the start, not silently switch the limit off."""
    raw = os.getenv(name, str(default)).strip()
    if not raw.isdecimal() or int(raw) < 1:
        raise ValueError(f"Некоректне налаштування {name}: вкажіть ціле число від 1.")
    return int(raw)


class Settings:
    # Reads DATABASE_URL from environment; falls back to a persistent on-disk SQLite DB.
    # In-memory SQLite loses all data on process restart, so never use it as the default.
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///%s" % _DEFAULT_SQLITE_PATH.as_posix())
    # JWT secret must be provided via environment in production-like environments.
    # In development we allow a local secret ONLY when explicitly enabled.
    APP_ENV: str = _APP_ENV
    # Optional first-party custom PNG storage; empty keeps uploads disabled.
    SPONSOR_ASSET_DIRECTORY: str = os.getenv("SPONSOR_ASSET_DIRECTORY", "")
    SPONSOR_IMAGE_DECODER_PYTHON: str = os.getenv("SPONSOR_IMAGE_DECODER_PYTHON", "")
    # Explicit launcher-owned DEV capability. Empty is the production/default policy.
    MVP_PVP_REWARD_PROFILE: str = os.getenv("MVP_PVP_REWARD_PROFILE", "")
    MVP_PVP_REWARD_MATERIAL_TEMPLATE_ID: int = int(os.getenv("MVP_PVP_REWARD_MATERIAL_TEMPLATE_ID", "0"))
    MVP_PVP_REWARD_OWNED_DATA_DIRECTORY: str = os.getenv("MVP_PVP_REWARD_OWNED_DATA_DIRECTORY", "")
    MVP_PVP_REWARD_ACTIVATION_ID: str = os.getenv("MVP_PVP_REWARD_ACTIVATION_ID", "")
    ALLOW_DEV_JWT_SECRET_FALLBACK: bool = os.getenv("ALLOW_DEV_JWT_SECRET_FALLBACK", "false").lower() in ("1", "true", "yes")
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "")
    JWT_ALGORITHM: str = "HS256"
    
    # Token expiration times (separate for access and refresh)
    JWT_ACCESS_TOKEN_MINUTES: int = 20  # Short-lived access token
    JWT_REFRESH_TOKEN_DAYS: int = 7    # Long-lived refresh token
    JWT_EXPIRATION_MINUTES: int = 20   # Kept for backwards compatibility
    
    # Token rotation
    TOKEN_ROTATION_ENABLED: bool = True  # Enable token rotation for security
    
    ALLOWED_ORIGINS: str = "*"
    REDIS_URL: str = os.getenv("REDIS_URL", "")
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = _api_port()

    # Diagnostic HTTP tracing (logs request/response headers + bodies, with redaction).
    # Enable only for debugging: can be noisy and may log sensitive payload fields.
    HTTP_TRACE: bool = os.getenv("HTTP_TRACE", "false").lower() in ("1", "true", "yes")
    # Body logging is disabled by default; requires explicit opt-in.
    HTTP_TRACE_BODIES: bool = os.getenv("HTTP_TRACE_BODIES", "false").lower() in ("1", "true", "yes")

    # HP lost in PvP and raids stays lost and returns with time. Off: every
    # battle starts at full HP and the medical centre restores HP for free.
    HERO_HP_PERSISTENCE_ENABLED: bool = _env_bool("HERO_HP_PERSISTENCE_ENABLED", "false")

    # Tactical battle room: planning phase length before auto-start (seconds).
    AUTOMATIC_DUEL_EXECUTION_ENABLED: bool = _env_bool("AUTOMATIC_DUEL_EXECUTION_ENABLED", "true")
    # Admission only: switching back to legacy never changes an existing job.
    ARENA_TACTICAL_POLICY: str = os.getenv("ARENA_TACTICAL_POLICY", "legacy").strip()
    # Independent pilots. A lesson does not enable its use in a real match.
    ARENA_TRAINING_ENABLED: bool = _env_bool("ARENA_TRAINING_ENABLED", "false")
    ARENA_LEARNED_DODGE_ENABLED: bool = _env_bool("ARENA_LEARNED_DODGE_ENABLED", "false")
    TRAINING_QUEUE_LIMIT: int = int(os.getenv("TRAINING_QUEUE_LIMIT", "8"))
    TRAINING_MASTERY_CAP: int = int(os.getenv("TRAINING_MASTERY_CAP", "10"))
    TRAINING_DUEL_XP: int = int(os.getenv("TRAINING_DUEL_XP", "1"))
    AUTOMATIC_DUEL_MAX_QUEUED: int = int(os.getenv("AUTOMATIC_DUEL_MAX_QUEUED", "32"))
    BATTLE_EXECUTION_MAX_RUNNING: int = int(os.getenv("BATTLE_EXECUTION_MAX_RUNNING", "2"))
    BATTLE_EXECUTION_MAX_HEAVY: int = int(os.getenv("BATTLE_EXECUTION_MAX_HEAVY", "1"))
    BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS: int = int(os.getenv("BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS", "100"))
    BATTLE_EXECUTION_LEASE_SECONDS: int = int(os.getenv("BATTLE_EXECUTION_LEASE_SECONDS", "120"))
    BATTLE_EXECUTION_MAX_RUNTIME_SECONDS: int = int(os.getenv("BATTLE_EXECUTION_MAX_RUNTIME_SECONDS", "1800"))
    BOUNDED_RAID_EXECUTION_ENABLED: bool = _env_bool("BOUNDED_RAID_EXECUTION_ENABLED", "true")
    BATTLE_PLANNING_SECONDS: int = int(os.getenv("BATTLE_PLANNING_SECONDS", "120"))
    # Tactical room startup recovery: planning/simulating rooms older than this are force-cancelled.
    TACTICAL_ROOM_STALE_MINUTES: int = int(os.getenv("TACTICAL_ROOM_STALE_MINUTES", "15"))
    # Combat V2 authority rollout control-plane.
    # Supported modes: disabled, prepare_only, dual_run_compare,
    # authority_with_legacy_fallback, full_authority.
    # Local/dev defaults now exercise the production replay path by default.
    # Production-like environments keep the previous opt-in safety default.
    COMBAT_V2_AUTHORITY_MODE: str = os.getenv(
        "COMBAT_V2_AUTHORITY_MODE",
        _DEFAULT_COMBAT_V2_AUTHORITY_MODE,
    )
    COMBAT_V2_ROOM_ALLOWLIST: str = os.getenv("COMBAT_V2_ROOM_ALLOWLIST", "")
    COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY: bool = os.getenv(
        "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY",
        _DEFAULT_COMBAT_V2_REQUIRE_ALLOWLIST,
    ).lower() in ("1", "true", "yes")
    COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED: bool = os.getenv(
        "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED",
        "false",
    ).lower() in ("1", "true", "yes")
    COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY: bool = os.getenv(
        "COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY",
        "true",
    ).lower() in ("1", "true", "yes")
    COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY: bool = os.getenv(
        "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY",
        "true",
    ).lower() in ("1", "true", "yes")
    # When true, full_authority room simulations persist decision traces under Server/data/debug/combat_v2_traces/.
    COMBAT_V2_DECISION_TRACE: bool = os.getenv(
        "COMBAT_V2_DECISION_TRACE",
        "false",
    ).lower() in ("1", "true", "yes")
    # Traversal applies only to newly built frozen Signal 1v1 snapshots;
    # existing battles retain their declared capability. Set false to disable.
    COMBAT_V2_ARENA_TRAVERSAL_ENABLED: bool = os.getenv(
        "COMBAT_V2_ARENA_TRAVERSAL_ENABLED", "true"
    ).lower() in ("1", "true", "yes")
    # Developer-only compact replay/debug JSON export. Disabled by default and
    # intentionally separate from authoritative replay persistence.
    COMBAT_V2_REPLAY_DEBUG_EXPORT: bool = os.getenv(
        "COMBAT_V2_REPLAY_DEBUG_EXPORT",
        "false",
    ).lower() in ("1", "true", "yes")
    # Developer-only full Combat V2 battle trace export. Disabled by default.
    COMBAT_V2_TRACE_EXPORT_ENABLED: bool = os.getenv(
        "COMBAT_V2_TRACE_EXPORT_ENABLED",
        "false",
    ).lower() in ("1", "true", "yes")
    COMBAT_V2_TRACE_EXPORT_DIR: str = os.getenv(
        "COMBAT_V2_TRACE_EXPORT_DIR",
        "Server/logs/combat_replays",
    )

    # Cookie/auth behavior
    COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
    COOKIE_SAMESITE: str = os.getenv("COOKIE_SAMESITE", "lax")

    # Startup DB readiness retries (helps when PostgreSQL is recovering after unclean shutdown)
    DB_CONNECT_RETRIES: int = int(os.getenv("DB_CONNECT_RETRIES", "30"))
    DB_CONNECT_RETRY_DELAY_SECONDS: float = float(os.getenv("DB_CONNECT_RETRY_DELAY_SECONDS", "2"))

    # Alembic migrations:
    # Many deployments run migrations externally (entrypoint script/CI/CD) before starting Uvicorn.
    # In that case, running Alembic again inside FastAPI lifespan can hang startup (locks / env mismatch).
    RUN_ALEMBIC_ON_STARTUP: bool = os.getenv("RUN_ALEMBIC_ON_STARTUP", "false").lower() in ("1", "true", "yes")
    ALEMBIC_STARTUP_TIMEOUT_SECONDS: float = float(os.getenv("ALEMBIC_STARTUP_TIMEOUT_SECONDS", "60"))

    # Canonical crafting operational controls.  These settings affect polling,
    # leases and retry safety only; they do not alter recipe/economy policy.
    CRAFT_WORKER_ENABLED: bool = _env_bool("CRAFT_WORKER_ENABLED", "true")
    CRAFT_COMPLETION_POLL_INTERVAL_SECONDS: float = float(os.getenv("CRAFT_COMPLETION_POLL_INTERVAL_SECONDS", "5"))
    CRAFT_COMPLETION_BATCH_SIZE: int = int(os.getenv("CRAFT_COMPLETION_BATCH_SIZE", "25"))
    CRAFT_OUTBOX_POLL_INTERVAL_SECONDS: float = float(os.getenv("CRAFT_OUTBOX_POLL_INTERVAL_SECONDS", "5"))
    CRAFT_OUTBOX_BATCH_SIZE: int = int(os.getenv("CRAFT_OUTBOX_BATCH_SIZE", "100"))
    CRAFT_WORKER_ID: str = os.getenv("CRAFT_WORKER_ID", f"craft-{socket.gethostname()}-{os.getpid()}")
    CRAFT_MAX_ATTEMPTS: int = int(os.getenv("CRAFT_MAX_ATTEMPTS", "5"))
    CRAFT_RETRY_BASE_SECONDS: float = float(os.getenv("CRAFT_RETRY_BASE_SECONDS", "5"))
    CRAFT_RETRY_MAX_SECONDS: float = float(os.getenv("CRAFT_RETRY_MAX_SECONDS", "300"))
    CRAFT_RETRY_JITTER_SECONDS: float = float(os.getenv("CRAFT_RETRY_JITTER_SECONDS", "1"))
    CRAFT_OUTBOX_MAX_ATTEMPTS: int = int(os.getenv("CRAFT_OUTBOX_MAX_ATTEMPTS", "10"))
    CRAFT_OUTBOX_RETRY_BASE_SECONDS: float = float(os.getenv("CRAFT_OUTBOX_RETRY_BASE_SECONDS", "5"))
    CRAFT_OUTBOX_RETRY_MAX_SECONDS: float = float(os.getenv("CRAFT_OUTBOX_RETRY_MAX_SECONDS", "300"))
    CRAFT_OUTBOX_LEASE_SECONDS: float = float(os.getenv("CRAFT_OUTBOX_LEASE_SECONDS", "30"))
    CRAFT_PUBLISH_TIMEOUT_SECONDS: float = float(os.getenv("CRAFT_PUBLISH_TIMEOUT_SECONDS", "5"))
    CRAFT_CLAIM_LEASE_SECONDS: float = float(os.getenv("CRAFT_CLAIM_LEASE_SECONDS", "60"))
    CRAFT_WORKER_HEARTBEAT_TIMEOUT_SECONDS: float = float(os.getenv("CRAFT_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "30"))
    CRAFT_WORKER_BATCH_DEADLINE_SECONDS: float = float(os.getenv("CRAFT_WORKER_BATCH_DEADLINE_SECONDS", "120"))
    CRAFT_METRICS_HOST: str = os.getenv("CRAFT_METRICS_HOST", "127.0.0.1")
    CRAFT_METRICS_PORT: int = int(os.getenv("CRAFT_METRICS_PORT", "9108"))

    # Explicit owned-disposable nonfatal Raid; ordinary/public defaults stay closed.
    MVP_RAID_PROFILE: str = os.getenv("MVP_RAID_PROFILE", "")
    MVP_RAID_MATERIAL_TEMPLATE_ID: int = int(os.getenv("MVP_RAID_MATERIAL_TEMPLATE_ID", "0"))
    MVP_RAID_OWNED_DATA_DIRECTORY: str = os.getenv("MVP_RAID_OWNED_DATA_DIRECTORY", "")
    MVP_RAID_ACTIVATION_ID: str = os.getenv("MVP_RAID_ACTIVATION_ID", "")

    # Beta safety freeze. The client uses none of these routes, and each group
    # has a known hole (free items, missing login or missing role checks).
    # While a switch is off its routes are not registered at all. Fix the
    # permission checks before enabling one; the values are read at startup.
    CLANS_ENABLED: bool = _env_bool("CLANS_ENABLED", "false")
    EVENTS_ENABLED: bool = _env_bool("EVENTS_ENABLED", "false")
    TOURNAMENTS_ENABLED: bool = _env_bool("TOURNAMENTS_ENABLED", "false")
    ANNOUNCEMENT_CREATE_ENABLED: bool = _env_bool("ANNOUNCEMENT_CREATE_ENABLED", "false")
    ANNOUNCEMENT_DELETE_ENABLED: bool = _env_bool("ANNOUNCEMENT_DELETE_ENABLED", "false")
    SYSTEM_CHAT_WS_ENABLED: bool = _env_bool("SYSTEM_CHAT_WS_ENABLED", "false")
    # Each open /ws/auctions connection holds its own Redis subscription, without
    # any limit on connections, and a disabled account can still open one.
    AUCTION_WS_ENABLED: bool = _env_bool("AUCTION_WS_ENABLED", "false")

    # Limits per player (account, not address) in any PLAYER_ACTION_WINDOW_SECONDS.
    # The game sends one action per click and locks the button until the answer,
    # so a person stays well below one action a second. See app.core.action_limits.
    PLAYER_ACTION_WINDOW_SECONDS: int = _env_positive("PLAYER_ACTION_WINDOW_SECONDS", 10)
    PLAYER_BIDS_PER_WINDOW: int = _env_positive("PLAYER_BIDS_PER_WINDOW", 10)
    # Creating, buying out, closing and cancelling lots together.
    PLAYER_LOT_ACTIONS_PER_WINDOW: int = _env_positive("PLAYER_LOT_ACTIONS_PER_WINDOW", 10)
    # Coin bets on battles.
    PLAYER_COIN_BETS_PER_WINDOW: int = _env_positive("PLAYER_COIN_BETS_PER_WINDOW", 10)

    # Raid safety freeze.  All raid mutation surfaces are fail-closed until a
    # separately approved canonical authority is deployed.  These switches
    # are intentionally independent so an administrator cannot accidentally
    # enable gameplay writes by enabling a worker (or vice versa).
    RAID_WRITES_ENABLED: bool = _env_bool("RAID_WRITES_ENABLED", "false")
    RAID_V2_ENABLED: bool = _env_bool("RAID_V2_ENABLED", "false")
    # A drain-only transition stops new player mutations while retaining the
    # independently supervised authority needed to settle already committed
    # work.  It is inert unless the normal V2/write gates are enabled and is
    # false by default, so it cannot open the feature on its own.
    RAID_V2_DRAIN_ONLY_MODE: bool = _env_bool("RAID_V2_DRAIN_ONLY_MODE", "false")
    RAID_ADMIN_ENABLED: bool = _env_bool("RAID_ADMIN_ENABLED", "false")
    RAID_WORKER_ENABLED: bool = _env_bool("RAID_WORKER_ENABLED", "false")
    RAID_WORKER_ID: str = os.getenv("RAID_WORKER_ID", f"raid-{socket.gethostname()}-{os.getpid()}")
    RAID_WORKER_BATCH_SIZE: int = int(os.getenv("RAID_WORKER_BATCH_SIZE", "25"))
    RAID_WORKER_LEASE_SECONDS: float = float(os.getenv("RAID_WORKER_LEASE_SECONDS", "60"))
    RAID_WORKER_HEARTBEAT_TIMEOUT_SECONDS: float = float(os.getenv("RAID_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "30"))
    RAID_WORKER_POLL_INTERVAL_SECONDS: float = float(os.getenv("RAID_WORKER_POLL_INTERVAL_SECONDS", "5"))
    # Combat bridge is a separately supervised authority.  It is intentionally
    # independent from the lifecycle worker and disabled unless every raid
    # write gate is explicitly enabled by a guarded deployment/test.
    RAID_COMBAT_BRIDGE_ENABLED: bool = _env_bool("RAID_COMBAT_BRIDGE_ENABLED", "false")
    RAID_COMBAT_BRIDGE_WORKER_ENABLED: bool = _env_bool("RAID_COMBAT_BRIDGE_WORKER_ENABLED", "false")
    RAID_COMBAT_BRIDGE_WORKER_ID: str = os.getenv("RAID_COMBAT_BRIDGE_WORKER_ID", f"raid-combat-{socket.gethostname()}-{os.getpid()}")
    RAID_COMBAT_BRIDGE_WORKER_BATCH_SIZE: int = int(os.getenv("RAID_COMBAT_BRIDGE_WORKER_BATCH_SIZE", "10"))
    RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS: float = float(os.getenv("RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS", "60"))
    RAID_COMBAT_BRIDGE_WORKER_HEARTBEAT_TIMEOUT_SECONDS: float = float(os.getenv("RAID_COMBAT_BRIDGE_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "30"))
    RAID_COMBAT_BRIDGE_WORKER_POLL_INTERVAL_SECONDS: float = float(os.getenv("RAID_COMBAT_BRIDGE_WORKER_POLL_INTERVAL_SECONDS", "5"))
    RAID_COMBAT_BRIDGE_MAX_ATTEMPTS: int = int(os.getenv("RAID_COMBAT_BRIDGE_MAX_ATTEMPTS", "3"))
    # Phase 2E settlement/projection controls are independently guarded.  A
    # worker cannot activate reward mutation by enabling only the combat
    # bridge or lifecycle worker.
    RAID_SETTLEMENT_ENABLED: bool = _env_bool("RAID_SETTLEMENT_ENABLED", "false")
    RAID_SETTLEMENT_WORKER_ENABLED: bool = _env_bool("RAID_SETTLEMENT_WORKER_ENABLED", "false")
    RAID_SETTLEMENT_WORKER_ID: str = os.getenv("RAID_SETTLEMENT_WORKER_ID", f"raid-settlement-{socket.gethostname()}-{os.getpid()}")
    RAID_SETTLEMENT_WORKER_BATCH_SIZE: int = int(os.getenv("RAID_SETTLEMENT_WORKER_BATCH_SIZE", "10"))
    RAID_SETTLEMENT_WORKER_LEASE_SECONDS: float = float(os.getenv("RAID_SETTLEMENT_WORKER_LEASE_SECONDS", "60"))
    RAID_SETTLEMENT_WORKER_HEARTBEAT_TIMEOUT_SECONDS: float = float(os.getenv("RAID_SETTLEMENT_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "30"))
    RAID_SETTLEMENT_WORKER_POLL_INTERVAL_SECONDS: float = float(os.getenv("RAID_SETTLEMENT_WORKER_POLL_INTERVAL_SECONDS", "5"))
    RAID_SETTLEMENT_MAX_ATTEMPTS: int = int(os.getenv("RAID_SETTLEMENT_MAX_ATTEMPTS", "3"))
    RAID_SETTLEMENT_RETRY_BASE_SECONDS: float = float(os.getenv("RAID_SETTLEMENT_RETRY_BASE_SECONDS", "5"))
    RAID_SETTLEMENT_RETRY_MAX_SECONDS: float = float(os.getenv("RAID_SETTLEMENT_RETRY_MAX_SECONDS", "300"))
    RAID_OUTBOX_WORKER_ENABLED: bool = _env_bool("RAID_OUTBOX_WORKER_ENABLED", "false")
    RAID_OUTBOX_WORKER_ID: str = os.getenv("RAID_OUTBOX_WORKER_ID", f"raid-outbox-{socket.gethostname()}-{os.getpid()}")
    RAID_OUTBOX_LEASE_SECONDS: float = float(os.getenv("RAID_OUTBOX_LEASE_SECONDS", "60"))
    RAID_OUTBOX_MAX_ATTEMPTS: int = int(os.getenv("RAID_OUTBOX_MAX_ATTEMPTS", "10"))
    RAID_PREPARING_TIMEOUT_MINUTES: float = float(os.getenv("RAID_PREPARING_TIMEOUT_MINUTES", "30"))
    RAID_EMPTY_ROOM_TIMEOUT_MINUTES: float = float(os.getenv("RAID_EMPTY_ROOM_TIMEOUT_MINUTES", "2"))
    RAID_READY_TIMEOUT_MINUTES: float = float(os.getenv("RAID_READY_TIMEOUT_MINUTES", "5"))
    RAID_COUNTDOWN_SECONDS: float = float(os.getenv("RAID_COUNTDOWN_SECONDS", "30"))

    EMAIL_HOST: str = "smtp.example.com"
    EMAIL_PORT: int = 587
    EMAIL_FROM: str = "noreply@example.com"
    EMAIL_HOST_USER: str = ""
    EMAIL_HOST_PASSWORD: str = ""
    EMAIL_USE_TLS: bool = True

    @property
    def allowed_origins_list(self) -> List[str]:
        if self.ALLOWED_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

settings = Settings()


def raid_configuration_issues() -> list[str]:
    """Return safety configuration violations; callers must fail closed.

    A partially enabled control plane is never considered ready.  Keeping
    this as a pure function lets health checks and fresh-process audits use it
    without opening a database connection.
    """
    issues: list[str] = []
    if settings.RAID_V2_ENABLED and not settings.RAID_WRITES_ENABLED:
        issues.append("RAID_V2_ENABLED requires RAID_WRITES_ENABLED")
    if settings.RAID_ADMIN_ENABLED and not settings.RAID_V2_ENABLED:
        issues.append("RAID_ADMIN_ENABLED requires RAID_V2_ENABLED")
    if settings.RAID_WORKER_ENABLED and not settings.RAID_V2_ENABLED:
        issues.append("RAID_WORKER_ENABLED requires RAID_V2_ENABLED")
    if settings.RAID_WORKER_ENABLED:
        for name in (
            "RAID_WORKER_BATCH_SIZE", "RAID_WORKER_LEASE_SECONDS",
            "RAID_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "RAID_WORKER_POLL_INTERVAL_SECONDS",
        ):
            if getattr(settings, name) <= 0:
                issues.append(f"{name} must be positive when RAID_WORKER_ENABLED")
    if settings.RAID_COMBAT_BRIDGE_ENABLED and not settings.RAID_V2_ENABLED:
        issues.append("RAID_COMBAT_BRIDGE_ENABLED requires RAID_V2_ENABLED")
    if settings.RAID_COMBAT_BRIDGE_ENABLED and not settings.RAID_WRITES_ENABLED:
        issues.append("RAID_COMBAT_BRIDGE_ENABLED requires RAID_WRITES_ENABLED")
    if settings.RAID_COMBAT_BRIDGE_WORKER_ENABLED and not settings.RAID_COMBAT_BRIDGE_ENABLED:
        issues.append("RAID_COMBAT_BRIDGE_WORKER_ENABLED requires RAID_COMBAT_BRIDGE_ENABLED")
    if settings.RAID_COMBAT_BRIDGE_WORKER_ENABLED:
        for name in (
            "RAID_COMBAT_BRIDGE_WORKER_BATCH_SIZE", "RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS",
            "RAID_COMBAT_BRIDGE_WORKER_HEARTBEAT_TIMEOUT_SECONDS",
            "RAID_COMBAT_BRIDGE_WORKER_POLL_INTERVAL_SECONDS", "RAID_COMBAT_BRIDGE_MAX_ATTEMPTS",
        ):
            if getattr(settings, name) <= 0:
                issues.append(f"{name} must be positive when RAID_COMBAT_BRIDGE_WORKER_ENABLED")
    if settings.RAID_SETTLEMENT_ENABLED and not settings.RAID_COMBAT_BRIDGE_ENABLED:
        issues.append("RAID_SETTLEMENT_ENABLED requires RAID_COMBAT_BRIDGE_ENABLED")
    if settings.RAID_SETTLEMENT_ENABLED and not settings.RAID_WRITES_ENABLED:
        issues.append("RAID_SETTLEMENT_ENABLED requires RAID_WRITES_ENABLED")
    if settings.RAID_SETTLEMENT_WORKER_ENABLED and not settings.RAID_SETTLEMENT_ENABLED:
        issues.append("RAID_SETTLEMENT_WORKER_ENABLED requires RAID_SETTLEMENT_ENABLED")
    if settings.RAID_OUTBOX_WORKER_ENABLED and not settings.RAID_SETTLEMENT_ENABLED:
        issues.append("RAID_OUTBOX_WORKER_ENABLED requires RAID_SETTLEMENT_ENABLED")
    if settings.RAID_SETTLEMENT_WORKER_ENABLED:
        for name in (
            "RAID_SETTLEMENT_WORKER_BATCH_SIZE", "RAID_SETTLEMENT_WORKER_LEASE_SECONDS",
            "RAID_SETTLEMENT_WORKER_HEARTBEAT_TIMEOUT_SECONDS",
            "RAID_SETTLEMENT_WORKER_POLL_INTERVAL_SECONDS", "RAID_SETTLEMENT_MAX_ATTEMPTS",
            "RAID_SETTLEMENT_RETRY_BASE_SECONDS", "RAID_SETTLEMENT_RETRY_MAX_SECONDS",
        ):
            if getattr(settings, name) <= 0:
                issues.append(f"{name} must be positive when RAID_SETTLEMENT_WORKER_ENABLED")
    if settings.RAID_OUTBOX_WORKER_ENABLED:
        for name in ("RAID_OUTBOX_LEASE_SECONDS", "RAID_OUTBOX_MAX_ATTEMPTS"):
            if getattr(settings, name) <= 0:
                issues.append(f"{name} must be positive when RAID_OUTBOX_WORKER_ENABLED")
    for name in (
        "RAID_PREPARING_TIMEOUT_MINUTES", "RAID_EMPTY_ROOM_TIMEOUT_MINUTES",
        "RAID_READY_TIMEOUT_MINUTES", "RAID_COUNTDOWN_SECONDS",
    ):
        if getattr(settings, name) <= 0:
            issues.append(f"{name} must be positive")
    return issues


def validate_crafting_operational_settings() -> None:
    """Fail closed for invalid worker/retry/lease configuration."""
    positive = {
        "CRAFT_COMPLETION_POLL_INTERVAL_SECONDS": settings.CRAFT_COMPLETION_POLL_INTERVAL_SECONDS,
        "CRAFT_COMPLETION_BATCH_SIZE": settings.CRAFT_COMPLETION_BATCH_SIZE,
        "CRAFT_OUTBOX_POLL_INTERVAL_SECONDS": settings.CRAFT_OUTBOX_POLL_INTERVAL_SECONDS,
        "CRAFT_OUTBOX_BATCH_SIZE": settings.CRAFT_OUTBOX_BATCH_SIZE,
        "CRAFT_MAX_ATTEMPTS": settings.CRAFT_MAX_ATTEMPTS,
        "CRAFT_RETRY_BASE_SECONDS": settings.CRAFT_RETRY_BASE_SECONDS,
        "CRAFT_RETRY_MAX_SECONDS": settings.CRAFT_RETRY_MAX_SECONDS,
        "CRAFT_RETRY_JITTER_SECONDS": settings.CRAFT_RETRY_JITTER_SECONDS,
        "CRAFT_OUTBOX_MAX_ATTEMPTS": settings.CRAFT_OUTBOX_MAX_ATTEMPTS,
        "CRAFT_OUTBOX_RETRY_BASE_SECONDS": settings.CRAFT_OUTBOX_RETRY_BASE_SECONDS,
        "CRAFT_OUTBOX_RETRY_MAX_SECONDS": settings.CRAFT_OUTBOX_RETRY_MAX_SECONDS,
        "CRAFT_OUTBOX_LEASE_SECONDS": settings.CRAFT_OUTBOX_LEASE_SECONDS,
        "CRAFT_PUBLISH_TIMEOUT_SECONDS": settings.CRAFT_PUBLISH_TIMEOUT_SECONDS,
        "CRAFT_CLAIM_LEASE_SECONDS": settings.CRAFT_CLAIM_LEASE_SECONDS,
        "CRAFT_WORKER_HEARTBEAT_TIMEOUT_SECONDS": settings.CRAFT_WORKER_HEARTBEAT_TIMEOUT_SECONDS,
        "CRAFT_WORKER_BATCH_DEADLINE_SECONDS": settings.CRAFT_WORKER_BATCH_DEADLINE_SECONDS,
        "CRAFT_METRICS_PORT": settings.CRAFT_METRICS_PORT,
    }
    invalid = [name for name, value in positive.items() if float(value) <= 0]
    if float(settings.CRAFT_RETRY_MAX_SECONDS) < float(settings.CRAFT_RETRY_BASE_SECONDS):
        invalid.append("CRAFT_RETRY_MAX_SECONDS")
    if float(settings.CRAFT_OUTBOX_RETRY_MAX_SECONDS) < float(settings.CRAFT_OUTBOX_RETRY_BASE_SECONDS):
        invalid.append("CRAFT_OUTBOX_RETRY_MAX_SECONDS")
    if not str(settings.CRAFT_WORKER_ID).strip():
        invalid.append("CRAFT_WORKER_ID")
    if int(settings.CRAFT_METRICS_PORT) < 0 or int(settings.CRAFT_METRICS_PORT) > 65535:
        invalid.append("CRAFT_METRICS_PORT")
    if invalid:
        raise RuntimeError("Invalid crafting operational settings: " + ", ".join(sorted(set(invalid))))


def _database_name(database_url: str) -> str:
    """Return the URL database name without logging credentials."""
    from urllib.parse import urlparse

    return urlparse(database_url.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/")


def validate_test_database_url(database_url: str | None = None) -> None:
    """Abort test processes unless their database name visibly contains `_test`."""
    if str(settings.APP_ENV).strip().lower() not in ("test", "testing"):
        return
    url = str(database_url or settings.DATABASE_URL).strip()
    name = _database_name(url)
    if "_test" not in name.lower():
        raise RuntimeError(
            "Refusing test database connection: database name must contain '_test' "
            f"(received database={name or '<missing>'!r})."
        )


validate_test_database_url()


# SHA-256 of signing keys that were published in the repository. Store only the
# digest here, never the key. Such a key is refused in every environment.
_REVOKED_JWT_SECRET_SHA256 = frozenset({
    "29c1c075ba2ac0a3f16f4ca9486343758ad6e5af52c72fca11943317e3c51c71",
})


def _reject_revoked_jwt_secret(secret: str) -> None:
    if hashlib.sha256(secret.encode("utf-8")).hexdigest() not in _REVOKED_JWT_SECRET_SHA256:
        return
    if configuration_source("JWT_SECRET_KEY") == "process_environment":
        place = "у змінній середовища Windows JWT_SECRET_KEY (вона важливіша за файл .env)"
    else:
        place = f"у рядку JWT_SECRET_KEY файлу {CONFIGURATION_FILE}"
    raise RuntimeError(
        "Сервер не запущено: стоїть старий ключ входу, який уже не є таємним. "
        f"Що робити: створіть новий випадковий ключ і замініть ним старий {place}, "
        "потім запустіть сервер знову. Кроки описані в Server/docs/SECRET_ROTATION_UK.md."
    )


def _validate_jwt_secret() -> None:
    env = str(settings.APP_ENV or "").strip().lower()
    secret = str(settings.JWT_SECRET_KEY or "").strip()
    insecure = {
        "supersecretkey",
        "changeme",
        "change-me",
        "password",
        "secret",
        "jwtsecret",
        "dev",
        "development",
        "test",
        "testing",
    }
    _reject_revoked_jwt_secret(secret)
    if not secret:
        if env in ("development", "dev") and settings.ALLOW_DEV_JWT_SECRET_FALLBACK:
            # Explicit dev-only fallback; still non-empty so the server boots.
            settings.JWT_SECRET_KEY = "dev-only-unsafe-secret"
            return
        raise RuntimeError("JWT_SECRET_KEY must be set via environment for non-dev runs.")
    if secret.lower() in insecure:
        if env in ("development", "dev") and settings.ALLOW_DEV_JWT_SECRET_FALLBACK:
            return
        raise RuntimeError("JWT_SECRET_KEY is insecure placeholder; set a strong secret via environment.")


_validate_jwt_secret()
