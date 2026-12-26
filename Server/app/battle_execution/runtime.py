"""Explicit lifespan installation for an isolated/staging API application.

Nothing imports or starts this runtime from the production main module.
Callers supply both the database capability and the opt-in policy. Schema
installation is a separate operation; this runtime never runs migrations.
"""
import asyncio
from contextlib import asynccontextmanager

from .dispatcher import Dispatcher
from .planning import publish_execution_status, publish_planning_notifications, sweep_due_planning
from .publication import OutboxPublisher


@asynccontextmanager
async def execution_runtime(app, *, database_url, database_target, policy, worker_command=None,
                            scheduling_policy=None, expected_data_directory=None):
    dispatcher = Dispatcher(database_url=database_url, database_target=database_target, policy=policy,
                            planning_sweep=sweep_due_planning,
                            planning_publisher=publish_planning_notifications, worker_command=worker_command,
                            scheduling_policy=scheduling_policy, expected_data_directory=expected_data_directory)
    await dispatcher.verify()
    dispatcher.outbox_publisher = OutboxPublisher(dispatcher.sessions, policy, publish_execution_status)
    app.state.battle_execution_policy = policy
    app.state.battle_execution_dispatcher = dispatcher
    app.state.battle_execution_last_error = None
    stopping = asyncio.Event()
    published = {}

    async def publish_progress():
        from sqlalchemy import select
        from app.database.models.combat_execution import CombatExecutionJob
        from .store import ACTIVE, PENDING, ExecutionStore
        # Read only already committed state. Terminal delivery uses the durable
        # outbox; progress is lossy and reconciled by authenticated GET.
        async with dispatcher.sessions() as session:
            jobs = (await session.scalars(select(CombatExecutionJob).where(
                CombatExecutionJob.state.in_((*ACTIVE, *PENDING, "RECOVERY_BLOCKED")),
                CombatExecutionJob.room_id.is_not(None)).order_by(CombatExecutionJob.created_at)
                .limit(policy.max_queued + policy.max_running))).all()
            statuses = [await ExecutionStore(session, policy)._status(job) for job in jobs]
        live = {status["job_id"] for status in statuses}
        for key in set(published) - live:
            published.pop(key)
        for status in statuses:
            semantic = (status["state"], status["error_code"], status["replay_available"])
            if published.get(status["job_id"]) != semantic:
                await publish_execution_status(status)
                published[status["job_id"]] = semantic

    dispatcher.progress_publisher = publish_progress

    async def run():
        while not stopping.is_set():
            try:
                await dispatcher.tick()
                if dispatcher.scheduler is None:
                    await publish_progress()
                app.state.battle_execution_last_error = (dispatcher.scheduler.last_error
                    if dispatcher.scheduler is not None else None)
            except Exception as exc:
                # Accepted work remains durable; failure never switches to an
                # in-process battle or an unbounded fallback task.
                app.state.battle_execution_last_error = getattr(exc, "code", type(exc).__name__)
            if dispatcher.scheduler is not None:
                await dispatcher.wait_for_work()
            else:
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=0.25)
                except asyncio.TimeoutError:
                    pass

    task = asyncio.create_task(run())
    try:
        yield dispatcher
    finally:
        stopping.set()
        dispatcher.wakeup("shutdown")
        await task
        await dispatcher.shutdown()
        del app.state.battle_execution_policy

