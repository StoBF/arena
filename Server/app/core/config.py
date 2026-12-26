from typing import List
import os
from pathlib import Path

from dotenv import load_dotenv


_SERVER_ROOT = Path(__file__).resolve().parents[2]
_ENV_PATH = _SERVER_ROOT / "app" / ".env"
_DEFAULT_SQLITE_PATH = (_SERVER_ROOT / "data" / "hero_manager.db").resolve()
_DEFAULT_SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)

load_dotenv(_ENV_PATH)


def _is_local_development_env(raw_env: str | None) -> bool:
    return str(raw_env or "").strip().lower() in ("development", "dev", "local", "test", "testing")


def _default_combat_v2_authority_mode_for_env(raw_env: str | None) -> str:
    return "full_authority" if _is_local_development_env(raw_env) else "disabled"


def _default_combat_v2_require_allowlist_for_env(raw_env: str | None) -> str:
    return "false" if _is_local_development_env(raw_env) else "true"


_APP_ENV = os.getenv("APP_ENV", "development")
_DEFAULT_COMBAT_V2_AUTHORITY_MODE = _default_combat_v2_authority_mode_for_env(_APP_ENV)
_DEFAULT_COMBAT_V2_REQUIRE_ALLOWLIST = _default_combat_v2_require_allowlist_for_env(_APP_ENV)


class Settings:
    # Reads DATABASE_URL from environment; falls back to a persistent on-disk SQLite DB.
    # In-memory SQLite loses all data on process restart, so never use it as the default.
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///%s" % _DEFAULT_SQLITE_PATH.as_posix())
    # JWT secret must be provided via environment in production-like environments.
    # In development we allow a local secret ONLY when explicitly enabled.
    APP_ENV: str = _APP_ENV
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
    PORT: int = int(os.getenv("PORT", os.getenv("APP_PORT", "8081")))

    # Diagnostic HTTP tracing (logs request/response headers + bodies, with redaction).
    # Enable only for debugging: can be noisy and may log sensitive payload fields.
    HTTP_TRACE: bool = os.getenv("HTTP_TRACE", "false").lower() in ("1", "true", "yes")
    # Body logging is disabled by default; requires explicit opt-in.
    HTTP_TRACE_BODIES: bool = os.getenv("HTTP_TRACE_BODIES", "false").lower() in ("1", "true", "yes")

    # Tactical battle room: planning phase length before auto-start (seconds).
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
