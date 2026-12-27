"""One isolated process per lease. No database or policy default is inferred."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
import sys
import time

from .execution_timing import collection, span, start_sql


async def run_attempt(config, *, lifecycle_hook=None):
    # Default child bootstrap acquires this before importing any application
    # module. Keep the same lifetime for trusted in-process/test entry points:
    # source handles outlive execution, staging and the real terminal COMMIT.
    from .source_fence import SourceFence
    guard = SourceFence()
    try:
        with span("worker_lifetime_fence"):
            guard.acquire()
        return await _run_attempt(config, lifecycle_hook=lifecycle_hook)
    finally:
        guard.close()


async def _run_attempt(config, *, lifecycle_hook=None):
    with span("worker_attempt_dependencies"):
        from .contract import ExecutionError, ExecutionPolicy
        from .database import DatabaseTarget, session_factory, verify_database
        from .execution import InfrastructureAbort, execute
        from .store import ExecutionStore, Lease

    policy = ExecutionPolicy(**config["policy"])
    if not policy.enabled:
        raise ExecutionError("EXECUTION_DISABLED")
    target = DatabaseTarget(**config["database_target"])
    with span("worker_engine_setup"):
        engine, sessions = session_factory(config["database_url"], target)
    lease = Lease(**config["lease"])
    stop = asyncio.Event()
    lease_lost = asyncio.Event()
    loop = asyncio.get_running_loop()
    metrics = {}

    async def notify(phase, detail=None):
        if lifecycle_hook:
            await lifecycle_hook(phase, detail)

    async def operation(name, *args, **kwargs):
        phase = {"start": "worker_start_transaction", "load_payload": "worker_payload_transaction",
                 "load_prefix": "worker_prior_transaction", "heartbeat": "worker_heartbeat_transaction",
                 "prefix": "worker_prefix_transaction", "stage": "worker_stage_transaction",
                 "fail": "worker_fail_transaction"}.get(name)
        with span(phase):
            async with sessions() as session:
                with ExitStack() as observations:
                    if name == "start":
                        observations.enter_context(start_sql(engine))
                    async with session.begin():
                        result = await getattr(ExecutionStore(session, policy), name)(lease, *args, **kwargs)
                        if name == "start":
                            # Observe the real transaction exit, including deferred
                            # fences, without taking COMMIT away from session.begin().
                            observations.enter_context(span("start_commit"))
                        return result

    async def renew():
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=policy.heartbeat_seconds)
                return
            except asyncio.TimeoutError:
                try:
                    # Renewal can wait behind our own prefix transaction. The
                    # cadence is not its deadline; PostgreSQL still rejects any
                    # renewal or commit after the original lease has expired.
                    await asyncio.wait_for(operation("heartbeat"), timeout=policy.lease_seconds)
                except Exception:
                    # An unconfirmed lease is never treated as authority. The
                    # dispatcher still observes/kills the isolated process.
                    lease_lost.set()
                    # This function is a child-process entry point. Stop stale
                    # CPU execution even if the combat thread has not reached
                    # its next prefix callback. PostgreSQL rolls back open work.
                    os._exit(75)

    def prefix(events):
        if lease_lost.is_set():
            raise InfrastructureAbort("EXECUTION_LEASE_LOST")
        future = asyncio.run_coroutine_threadsafe(operation("prefix", events), loop)
        future.result(timeout=policy.lease_seconds)

    heartbeat = None
    try:
        with span("worker_database_verify"):
            async with sessions() as session:
                await verify_database(session, target)
        await notify("before_start")
        await operation("start")
        payload = await operation("load_payload")
        prior = await operation("load_prefix")
        heartbeat = asyncio.create_task(renew())
        await notify("running")

        def observer(phase, detail):
            if lease_lost.is_set():
                raise InfrastructureAbort("EXECUTION_LEASE_LOST")
            if lifecycle_hook:
                asyncio.run_coroutine_threadsafe(notify(phase, detail), loop).result(timeout=policy.max_runtime_seconds)

        with span("worker_execute_await"):
            artifact, metrics = await asyncio.to_thread(execute, payload, secret=lease.secret,
                prior_prefix=prior, on_prefix=prefix, prefix_interval_ticks=policy.prefix_interval_ticks,
                observer=observer)
        if lease_lost.is_set():
            raise InfrastructureAbort("EXECUTION_LEASE_LOST")
        await notify("before_stage")
        started = time.perf_counter()
        await operation("stage", artifact)
        metrics["stage_wall"] = time.perf_counter() - started
        await notify("result_ready")
        # Finalization owns the job row until COMMIT. A concurrent renewal would
        # wait behind our own lock and could falsely kill a healthy worker.
        # Refresh once, stop renewal, then rely on the deferred DB-time guard.
        stop.set()
        await heartbeat
        await operation("heartbeat")
        async with sessions() as session:
            with span("worker_finalization_transaction"):
                async with session.begin():
                    with span("worker_finalize_body"):
                        job = await ExecutionStore(session, policy).finalize(lease)
                    await notify("before_commit")
                    with span("worker_confirm_finalization"):
                        await ExecutionStore(session, policy).confirm_finalization(lease)
            # Notification/acknowledgement is strictly after the real COMMIT.
            await notify("after_commit")
            result = {"job_id": lease.job_id, "state": job.state, "generation": lease.generation,
                      "metrics": metrics, "committed": True}
        await notify("acknowledged", result)
        return result
    except (Exception, InfrastructureAbort) as exc:
        code = getattr(exc, "code", str(exc) if isinstance(exc, InfrastructureAbort) else "EXECUTION_WORKER_FAILURE")
        # Another attempt under changed code or a diverging prefix cannot give the
        # same battle, so it is cancelled instead of retried.
        hopeless = code in {"EXECUTION_SOURCE_MISMATCH", "EXECUTION_PREFIX_MISMATCH"}
        try:
            await operation("fail", code, retryable=not hopeless)
        except Exception:
            # A stale attempt cannot change the durable fate. Reaper owns it.
            pass
        await notify("failed", {"code": code})
        return {"job_id": lease.job_id, "state": "attempt_failed", "error_code": code,
                "error_type": type(exc).__name__, "committed": False}
    finally:
        stop.set()
        if heartbeat:
            await heartbeat
        with span("worker_engine_dispose"):
            await engine.dispose()


def main(config=None):
    # Read once from a private inherited pipe. Never expose attempt secrets or
    # database credentials in process arguments, public status, or logs.
    if config is None:
        config = json.loads(sys.stdin.readline())
    startup_timing = getattr(sys, "_arena_execution_startup_timing", None)
    if hasattr(sys, "_arena_execution_startup_timing"):
        del sys._arena_execution_startup_timing
    with collection(startup_timing) as timing:
        with span("worker_main_dependencies"):
            from .database import DatabaseTarget, validate_database_url
            validate_database_url(config["database_url"], DatabaseTarget(**config["database_target"]))
        # This CLI is the isolated opt-in runner. Existing config deliberately skips
        # dotenv in testing mode; no production flag or parent environment changes.
        os.environ.update(APP_ENV="testing", DATABASE_URL=config["database_url"],
                          JWT_SECRET_KEY="isolated-execution-no-http-auth", REDIS_URL="",
                          RUN_ALEMBIC_ON_STARTUP="false", CRAFT_WORKER_ENABLED="false",
                          COMBAT_V2_TRACE_EXPORT_ENABLED="false")
        result = asyncio.run(run_attempt(config))
        if timing is not None:
            result.setdefault("metrics", {})["timing"] = timing.export()
    print(json.dumps(result, separators=(",", ":")), flush=True)
    return 0 if result["committed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
