"""Bounded PostgreSQL scheduling hints, never queue or execution authority.

One dedicated connection stays outside transactions. Every successful LISTEN
causes a fresh reconciliation hint, including reconnect. Callers must retain
their independent periodic fallback: notification delivery is not durable.
"""
from __future__ import annotations

import asyncio
import inspect
import os
import time
from collections.abc import Callable

import asyncpg

from .contract import ExecutionError
from .database import DatabaseTarget, validate_database_url

CHANNEL = "arena_execution_schedule_v1"
REQUIRED_SCHEMA_REVISION = "0045_execution_notifications"
# These additive presentation/generation migrations leave the committed
# scheduling contract unchanged. Unknown heads remain fail-closed.
SUPPORTED_SCHEMA_REVISIONS = frozenset({REQUIRED_SCHEMA_REVISION, "0046_sponsorship_domain",
    "0047_hero_generation_operations", "0048_hero_market_commands", "0049_mvp_raid_single_boss", "0050_raid_sponsorship_context", "0051_room_snapshot_version", "0052_durable_battle_messages", "0053_recipe_widget_policy", "0054_bounded_arena_scheduling", "0055_fixed_coin_betting", "0056_sponsor_board_bindings", "0057_chat_contacts", "0061_stage1_finality", "0062_dodge_lesson", "0063_hero_hp_recovery"})


def _milliseconds(value):
    if type(value) is not int or not 1 <= value <= 60000:
        raise ExecutionError("INVALID_EXECUTION_LISTENER_CONFIG", "milliseconds must be integer1..60000")
    return value


def _directory(value):
    return os.path.normcase(os.path.normpath(value))


class SchedulingListener:
    def __init__(self, *, database_url: str, database_target: DatabaseTarget,
                 on_wakeup: Callable[[str], None], reconnect_min_ms: int = 250,
                 reconnect_max_ms: int = 5000, connect_timeout_ms: int = 5000,
                 close_timeout_ms: int = 1000, expected_data_directory: str | None = None):
        try:
            parsed = validate_database_url(database_url, database_target)
        except ExecutionError:
            raise
        except Exception as exc:
            raise ExecutionError("EXECUTION_DATABASE_NOT_AUTHORIZED", "invalid explicit target URL") from exc
        if (not callable(on_wakeup) or inspect.iscoroutinefunction(on_wakeup)
                or inspect.iscoroutinefunction(getattr(on_wakeup, "__call__", None))):
            raise ExecutionError("INVALID_EXECUTION_LISTENER_CONFIG", "synchronous wakeup callback required")
        self.reconnect_min_ms = _milliseconds(reconnect_min_ms)
        self.reconnect_max_ms = _milliseconds(reconnect_max_ms)
        self.connect_timeout_ms = _milliseconds(connect_timeout_ms)
        self.close_timeout_ms = _milliseconds(close_timeout_ms)
        if self.reconnect_min_ms > self.reconnect_max_ms:
            raise ExecutionError("INVALID_EXECUTION_LISTENER_CONFIG", "reconnect minimum exceeds maximum")
        if expected_data_directory is not None and (
            type(expected_data_directory) is not str or not expected_data_directory
            or "\x00" in expected_data_directory or not os.path.isabs(expected_data_directory)
        ):
            raise ExecutionError("INVALID_EXECUTION_LISTENER_CONFIG", "absolute expected data directory required")
        self._target = database_target
        self._expected_directory = _directory(expected_data_directory) if expected_data_directory is not None else None
        # Explicit values, including an empty password, avoid PGPASSWORD or
        # passfile credential fallback. No application settings/.env are read.
        self._connect_kwargs = dict(host=parsed.host, port=parsed.port or 5432,
            database=parsed.database, user=parsed.username, password=parsed.password or "",
            timeout=self.connect_timeout_ms / 1000,
            command_timeout=self.connect_timeout_ms / 1000,
            server_settings={"application_name": "arena_execution_schedule_listener"})
        self._on_wakeup = on_wakeup
        self._task = None
        self._connection = None
        self._stop = asyncio.Event()
        self._disconnected = asyncio.Event()
        self._wakeup_handle = None
        self._wakeup_reason = None
        self._closed = False
        self._connected = False
        self._metrics = dict(connect_attempts=0, connections=0, reconnects=0,
            disconnects=0, connection_errors=0, connect_wall_ns=0,
            notifications_received=0, notifications_rejected=0,
            wakeups_delivered=0, wakeups_coalesced=0, callback_errors=0,
            callback_thread_cpu_ns=0, data_directory_verified=False, last_error=None)
        self._sql = {name: dict(calls=0, errors=0, wall_ns=0)
                     for name in ("identity", "schema", "listen")}

    async def start(self):
        """Start a single background connector without delaying supervision."""
        if self._closed:
            raise ExecutionError("EXECUTION_LISTENER_CLOSED")
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="arena-execution-listener")

    def snapshot(self):
        return {**self._metrics, "connected": self._connected, "closed": self._closed,
                "data_directory_binding_requested": self._expected_directory is not None,
                "pending_local_callback": self._wakeup_handle is not None,
                "sql": {name: dict(values) for name, values in self._sql.items()},
                "metrics_scope": "Client SQL invocations/wall; handshake separate. Callback CPU is synchronous only. No SQL per notification."}

    def _schedule(self, reason):
        if self._closed:
            return
        if self._wakeup_handle is not None:
            self._metrics["wakeups_coalesced"] += 1
            return
        self._wakeup_reason = reason
        self._wakeup_handle = asyncio.get_running_loop().call_soon(self._deliver)

    def _deliver(self):
        self._wakeup_handle = None
        reason, self._wakeup_reason = self._wakeup_reason, None
        if self._closed:
            return
        started = time.thread_time_ns()
        try:
            self._on_wakeup(reason)
            self._metrics["wakeups_delivered"] += 1
        except Exception:
            # Failed hints cannot grant authority. The independent fallback
            # remains mandatory; do not retain callback text or private values.
            self._metrics["callback_errors"] += 1
            self._metrics["last_error"] = "EXECUTION_LISTENER_CALLBACK_FAILED"
        finally:
            self._metrics["callback_thread_cpu_ns"] += time.thread_time_ns() - started

    def _notification(self, connection, pid, channel, payload):
        started = time.thread_time_ns()
        try:
            if self._closed or connection is not self._connection:
                return
            if channel != CHANNEL or payload != "":
                self._metrics["notifications_rejected"] += 1
                return
            self._metrics["notifications_received"] += 1
            # No payload/producer PID is interpreted as a job or credential.
            self._schedule("notification")
        finally:
            self._metrics["callback_thread_cpu_ns"] += time.thread_time_ns() - started

    def _terminated(self, connection):
        if self._closed or connection is not self._connection:
            return
        self._connected = False
        self._metrics["disconnects"] += 1
        self._metrics["last_error"] = "EXECUTION_LISTENER_DISCONNECTED"
        self._disconnected.set()
        self._schedule("listener_disconnected")

    async def _query(self, name, operation):
        metrics = self._sql[name]
        metrics["calls"] += 1
        started = time.perf_counter_ns()
        try:
            return await operation
        except BaseException:
            metrics["errors"] += 1
            raise
        finally:
            metrics["wall_ns"] += time.perf_counter_ns() - started

    async def _verify(self, connection):
        sql = "SELECT current_database(), current_user, inet_server_port()"
        if self._expected_directory is not None:
            sql += ", current_setting('data_directory')"
        row = await self._query("identity", connection.fetchrow(sql))
        if tuple(row[:3]) != (self._target.database, self._target.username, self._target.port):
            raise ExecutionError("EXECUTION_DATABASE_NOT_AUTHORIZED", "listener server identity differs")
        if self._expected_directory is not None:
            if _directory(row[3]) != self._expected_directory:
                raise ExecutionError("EXECUTION_DATABASE_NOT_AUTHORIZED", "listener data directory differs")
            self._metrics["data_directory_verified"] = True
        rows = await self._query("schema", connection.fetch("SELECT version_num FROM public.alembic_version"))
        if len(rows) != 1 or rows[0][0] not in SUPPORTED_SCHEMA_REVISIONS:
            raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "committed scheduling notification contract required")

    async def _close_connection(self, connection):
        if connection is None:
            return
        connection.remove_termination_listener(self._terminated)
        try:
            await connection.close(timeout=self.close_timeout_ms / 1000)
        except (Exception, asyncio.CancelledError):
            connection.terminate()

    async def _run(self):
        delay_ms = self.reconnect_min_ms
        try:
            while not self._stop.is_set():
                connection = None
                self._disconnected.clear()
                self._metrics["data_directory_verified"] = False
                try:
                    self._metrics["connect_attempts"] += 1
                    started = time.perf_counter_ns()
                    try:
                        connection = await asyncpg.connect(**self._connect_kwargs)
                    finally:
                        self._metrics["connect_wall_ns"] += time.perf_counter_ns() - started
                    self._connection = connection
                    connection.add_termination_listener(self._terminated)
                    await self._verify(connection)
                    # Standalone connection: LISTEN is committed before READY.
                    await self._query("listen", connection.add_listener(CHANNEL, self._notification))
                    if connection.is_closed():
                        raise ExecutionError("EXECUTION_LISTENER_DISCONNECTED")
                    self._connected = True
                    self._metrics["connections"] += 1
                    self._metrics["reconnects"] = self._metrics["connections"] - 1
                    self._metrics["last_error"] = None
                    delay_ms = self.reconnect_min_ms
                    self._schedule("listener_ready")
                    await self._disconnected.wait()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._metrics["connection_errors"] += 1
                    self._metrics["last_error"] = getattr(exc, "code", type(exc).__name__)
                finally:
                    self._connected = False
                    self._connection = None
                    await self._close_connection(connection)
                if not self._stop.is_set():
                    try:
                        await asyncio.wait_for(self._stop.wait(), delay_ms / 1000)
                    except asyncio.TimeoutError:
                        pass
                    delay_ms = min(self.reconnect_max_ms, delay_ms * 2)
        finally:
            self._connected = False

    async def close(self):
        """Ignore further hints, cancel reconnect and bound connection cleanup."""
        self._closed = True
        self._stop.set()
        self._disconnected.set()
        if self._wakeup_handle is not None:
            self._wakeup_handle.cancel()
            self._wakeup_handle = None
            self._wakeup_reason = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
