"""A bounded local supervisor rehearsal for the isolated Phase 2H clone.

It supervises real long-lived role processes (including two web, two Combat
and two settlement replicas), observes their PIDs/liveness externally, restarts
a deliberately interrupted Combat replica, and measures graceful CTRL_BREAK
drain.  It is a local rehearsal supervisor, not a replacement for deployment
Compose in a production environment.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx


SERVER = Path(__file__).resolve().parents[1]
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
DATABASE_URL = "postgresql+asyncpg://arena_raid_rehearsal:phase2h-local-trust@127.0.0.1:55433/arena_raid_inflight_restore_test"
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as handle:
        handle.bind(("127.0.0.1", 0))
        return int(handle.getsockname()[1])


def _env(role: str, identity: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "APP_ENV": "testing", "DATABASE_URL": DATABASE_URL, "ARENA_TEST_DATABASE_URL": DATABASE_URL,
        "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false", "RAID_WRITES_ENABLED": "true", "RAID_V2_ENABLED": "true",
        "RAID_WORKER_ENABLED": "true", "RAID_COMBAT_BRIDGE_ENABLED": "true", "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true",
        "RAID_SETTLEMENT_ENABLED": "true", "RAID_SETTLEMENT_WORKER_ENABLED": "true", "RAID_OUTBOX_WORKER_ENABLED": "true",
        "RAID_WORKER_ID": identity, "RAID_COMBAT_BRIDGE_WORKER_ID": identity,
        "RAID_SETTLEMENT_WORKER_ID": identity, "RAID_OUTBOX_WORKER_ID": identity,
        "RAID_WORKER_POLL_INTERVAL_SECONDS": "0.2", "RAID_COMBAT_BRIDGE_WORKER_POLL_INTERVAL_SECONDS": "0.2",
        "RAID_SETTLEMENT_WORKER_POLL_INTERVAL_SECONDS": "0.2", "COMBAT_V2_AUTHORITY_MODE": "full_authority",
        "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "false", "COMBAT_V2_ROOM_ALLOWLIST": "", "PYTHONUNBUFFERED": "1",
    })
    if role != "web":
        env["RAID_WORKER_READY_FILE"] = str(RESULTS / f"supervisor-{identity}.ready")
    return env


@dataclass
class ManagedRole:
    role: str
    identity: str
    command: list[str]
    port: int | None = None
    process: subprocess.Popen[str] | None = None
    starts: list[int] = field(default_factory=list)
    log: Path | None = None

    def start(self) -> int:
        RESULTS.mkdir(parents=True, exist_ok=True)
        self.log = RESULTS / f"supervisor-{self.identity}-{len(self.starts) + 1}.log"
        marker = RESULTS / f"supervisor-{self.identity}.ready"
        marker.unlink(missing_ok=True)
        self.process = subprocess.Popen(self.command, cwd=SERVER, env=_env(self.role, self.identity), stdout=self.log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT, creationflags=CREATE_NEW_PROCESS_GROUP)
        self.starts.append(self.process.pid)
        return self.process.pid

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def ready(self) -> bool:
        if self.role == "web":
            return self.alive()
        marker = RESULTS / f"supervisor-{self.identity}.ready"
        # On Windows subprocess may report the PID of a bootstrap process
        # while Python reports the console child PID.  Existence of a marker
        # created *after* handler installation, combined with `alive()`, is
        # the portable supervisor handshake; equating the two PIDs is not.
        return marker.is_file() and self.alive()

    def drain(self) -> dict[str, object]:
        if self.process is None:
            return {"identity": self.identity, "drained": True, "duration_ms": 0.0, "method": "not_started"}
        began = time.perf_counter()
        method = "CTRL_BREAK_EVENT"
        try:
            self.process.send_signal(signal.CTRL_BREAK_EVENT)
        except (AttributeError, OSError):
            method = "SIGTERM"
            self.process.send_signal(signal.SIGTERM)
        try:
            code = self.process.wait(timeout=15)
            return {"identity": self.identity, "pid": self.process.pid, "drained": True, "duration_ms": (time.perf_counter() - began) * 1000, "exit_code": code, "method": method}
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
            return {"identity": self.identity, "pid": self.process.pid, "drained": False, "duration_ms": (time.perf_counter() - began) * 1000, "exit_code": self.process.returncode, "method": method, "fallback": "kill"}


async def _wait_web(port: int) -> bool:
    async with httpx.AsyncClient(timeout=2.0) as client:
        for _ in range(60):
            try:
                response = await client.get(f"http://127.0.0.1:{port}/health/ready")
                if response.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
    return False


async def _wait_workers_ready(roles: list[ManagedRole]) -> bool:
    for _ in range(100):
        if all(role.ready() for role in roles if role.role != "web"):
            return True
        if any(not role.alive() for role in roles if role.role != "web"):
            return False
        await asyncio.sleep(0.1)
    return False


async def main() -> int:
    RESULTS.mkdir(parents=True, exist_ok=True)
    if not DATABASE_URL.rsplit("/", 1)[-1].endswith("_test"):
        raise SystemExit("supervisor database guard failed")
    web_ports = (_free_port(), _free_port())
    roles = [
        ManagedRole("web", "phase2h-web-1", [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(web_ports[0])], web_ports[0]),
        ManagedRole("web", "phase2h-web-2", [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(web_ports[1])], web_ports[1]),
        ManagedRole("lifecycle", "phase2h-lifecycle-1", [str(PYTHON), "scripts/raid_lifecycle_worker.py", "--worker-id", "phase2h-lifecycle-1"]),
        ManagedRole("combat", "phase2h-combat-1", [str(PYTHON), "scripts/raid_combat_bridge_worker.py", "--worker-id", "phase2h-combat-1"]),
        ManagedRole("combat", "phase2h-combat-2", [str(PYTHON), "scripts/raid_combat_bridge_worker.py", "--worker-id", "phase2h-combat-2"]),
        ManagedRole("settlement", "phase2h-settlement-1", [str(PYTHON), "scripts/raid_settlement_worker.py", "--worker-id", "phase2h-settlement-1"]),
        ManagedRole("settlement", "phase2h-settlement-2", [str(PYTHON), "scripts/raid_settlement_worker.py", "--worker-id", "phase2h-settlement-2"]),
        ManagedRole("outbox", "phase2h-outbox-1", [str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--worker-id", "phase2h-outbox-1"]),
    ]
    for role in roles:
        role.start()
    web_ready = [await _wait_web(port) for port in web_ports]
    workers_ready = await _wait_workers_ready(roles)
    heartbeat_samples = [{"at_utc": datetime.now(timezone.utc).isoformat(), "alive": {role.identity: role.alive() for role in roles}}]
    interrupted = next(role for role in roles if role.identity == "phase2h-combat-1")
    pre_restart_pid = interrupted.process.pid if interrupted.process else None
    interruption = interrupted.drain()
    restarted_pid = interrupted.start()
    restart_ready = await _wait_workers_ready(roles)
    heartbeat_samples.append({"at_utc": datetime.now(timezone.utc).isoformat(), "alive": {role.identity: role.alive() for role in roles}})
    drains = [role.drain() for role in roles]
    worker_drains = [row for role, row in zip(roles, drains) if role.role != "web"]
    passed = (
        all(web_ready)
        and workers_ready and restart_ready
        and all(all(sample["alive"].values()) for sample in heartbeat_samples)
        and interruption["drained"] and interruption.get("exit_code") == 0
        and restarted_pid != pre_restart_pid
        and all(row["drained"] and row.get("exit_code") == 0 and "fallback" not in row for row in worker_drains)
    )
    evidence = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "runtime": "Phase 2H local Python process supervisor on Windows (Docker CLI unavailable)",
        "database": DATABASE_URL.rsplit("/", 1)[-1], "web_replicas": 2, "lifecycle_replicas": 1,
        "combat_replicas": 2, "settlement_replicas": 2, "outbox_replicas": 1,
        "roles": [{"role": role.role, "identity": role.identity, "pid_history": role.starts, "log": str(role.log)} for role in roles],
        "web_ready": web_ready, "external_heartbeat_samples": heartbeat_samples,
        "workers_ready_before_interrupt": workers_ready, "restarted_worker_ready_before_final_drain": restart_ready,
        "controlled_combat_restart": {"before_pid": pre_restart_pid, "drain": interruption, "restart_pid": restarted_pid, "stable_identity": interrupted.identity},
        "drains": drains, "passed": passed,
    }
    output = RESULTS / "supervised-worker-rehearsal.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
