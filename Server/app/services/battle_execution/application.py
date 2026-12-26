"""Install the durable automatic-duel worker against the configured PostgreSQL.

The database URL is the application's canonical connection; no alternate
credentials, schema creation or database discovery is performed here.
"""
from contextlib import asynccontextmanager
import asyncio
import logging
from sqlalchemy.engine import make_url
from .contract import ExecutionPolicy
from .database import DatabaseTarget
from .runtime import execution_runtime
from .scheduling import SchedulingPolicy

@asynccontextmanager
async def automatic_duel_runtime(app, settings):
    if not settings.AUTOMATIC_DUEL_EXECUTION_ENABLED:
        yield
        return
    parsed = make_url(settings.DATABASE_URL)
    if parsed.drivername != "postgresql+asyncpg":
        raise RuntimeError("AUTOMATIC_DUEL_REQUIRES_POSTGRESQL")
    target = DatabaseTarget(parsed.host or "", parsed.port or 5432,
        parsed.database or "", parsed.username or "")
    policy = ExecutionPolicy(enabled=True, max_running=settings.BATTLE_EXECUTION_MAX_RUNNING,
        max_heavy=settings.BATTLE_EXECUTION_MAX_HEAVY,
        max_queued=settings.AUTOMATIC_DUEL_MAX_QUEUED,
        lease_seconds=settings.BATTLE_EXECUTION_LEASE_SECONDS, heartbeat_seconds=5,
        prefix_interval_ticks=settings.BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS,
        max_runtime_seconds=settings.BATTLE_EXECUTION_MAX_RUNTIME_SECONDS)
    logging.getLogger(__name__).info("execution.runtime_starting event_loop=%s max_running=%s",
                                    type(asyncio.get_running_loop()).__name__, policy.max_running)
    # Other modes retain their existing tactical/authority rollout.
    app.state.battle_execution_automatic_duels_only = False
    try:
        async with execution_runtime(app, database_url=settings.DATABASE_URL,
                database_target=target, policy=policy,
                scheduling_policy=SchedulingPolicy(enabled=True)):
            yield
    finally:
        app.state.battle_execution_automatic_duels_only = False
