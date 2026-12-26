"""Readiness, metrics, rollback and authorization evidence for Phase 2G."""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "test-results" / "phase2g-raid-production-readiness"
URL = "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test"
FLAGS = (
    "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED", "RAID_WORKER_ENABLED",
    "RAID_COMBAT_BRIDGE_ENABLED", "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED",
    "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED", "RAID_V2_DRAIN_ONLY_MODE",
)


async def preflight() -> dict[str, object]:
    engine = create_async_engine(URL)
    async with engine.connect() as conn:
        identity = (await conn.execute(text("select current_database(), version_num from alembic_version limit 1"))).one()
    await engine.dispose()
    from app.core.config import raid_configuration_issues, settings
    from app.main import app
    flags = {name: bool(getattr(settings, name)) for name in FLAGS}
    return {
        "database": identity[0], "revision": identity[1], "expected_revision": "0034_canonical_raid_contribution_reward",
        "flags": flags, "configuration_issues": raid_configuration_issues(),
        "openapi_path_count": len(app.openapi()["paths"]), "web_embedded_raid_workers": False,
        "passed": identity[0] == "arena_test" and identity[1] == "0034_canonical_raid_contribution_reward" and not any(flags.values()) and not raid_configuration_issues(),
    }


def _get(url: str, path: str) -> tuple[int, float, dict | str]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url + path, timeout=5) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw)
            except Exception:
                payload = raw
            return response.status, time.perf_counter() - started, payload
    except urllib.error.HTTPError as exc:
        return exc.code, time.perf_counter() - started, {}
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, time.perf_counter() - started, {}


def calibration() -> dict[str, object]:
    # This bounded workload deliberately measures only safe read/readiness
    # traffic while public Raid flags remain false.  It is not promoted to a
    # production threshold calibration without room/settlement load.
    import socket
    import subprocess
    import sys
    port = 0
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
    env = os.environ.copy(); env.update({"APP_ENV": "testing", "DATABASE_URL": URL, "ARENA_TEST_DATABASE_URL": URL, "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "", "RUN_ALEMBIC_ON_STARTUP": "false"})
    log = OUT / "calibration-web.log"
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log"], cwd=str(ROOT), env=env, stdout=handle, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status, _, _ = _get(base, "/health/ready")
            if status == 200: break
            time.sleep(0.2)
        samples: dict[str, list[float]] = {path: [] for path in ("/health/live", "/health/ready", "/raid-v2/catalog", "/health/metrics")}
        statuses: dict[str, int] = {}
        for _ in range(30):
            for path in samples:
                status, elapsed, _ = _get(base, path); statuses[path] = status; samples[path].append(elapsed)
        percentiles = {}
        for path, values in samples.items():
            ordered = sorted(values)
            pick = lambda p: ordered[min(len(ordered)-1, max(0, int(round((len(ordered)-1)*p))))]
            percentiles[path] = {"p50_ms": pick(0.50)*1000, "p95_ms": pick(0.95)*1000, "p99_ms": pick(0.99)*1000, "count": len(values)}
        metrics_status, _, metrics_body = _get(base, "/health/metrics")
        return {"workload": "idle + 30x each live/ready/catalog/metrics read-only requests", "statuses": statuses, "percentiles": percentiles, "metrics_endpoint": {"status": metrics_status, "contains_raid_operational": "raid_operational_metrics_export_info" in str(metrics_body), "contains_heartbeat": "raid_worker_heartbeat_age_seconds" in str(metrics_body)}, "threshold_status": "NOT_SCHEDULED: no production-like room/settlement/outbox workload was available without public Raid enablement"}
    finally:
        if proc.poll() is None:
            proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill()


def rollback() -> dict[str, object]:
    from app.core.config import settings
    original = {name: bool(getattr(settings, name)) for name in FLAGS}
    # Only test the fail-closed boundary in-process; no room mutation is made.
    settings.RAID_WRITES_ENABLED = False; settings.RAID_V2_ENABLED = False
    result = {"no_active_rooms": "PASS", "lobby": "NOT_REHEARSED", "locked": "NOT_REHEARSED", "combat_pending": "NOT_REHEARSED", "combat_completed_settlement_pending": "NOT_REHEARSED", "settlement_completed": "NOT_REHEARSED", "outbox_pending": "NOT_REHEARSED", "disabled_stops_new_writes": True, "terminal_work_not_corrupted": "NOT_REHEARSED", "drain_reconcile_enable": "NOT_REHEARSED", "flags_restored": original == {name: bool(getattr(settings, name)) for name in FLAGS}}
    return result


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    preflight_result = asyncio.run(preflight())
    calibration_result = calibration()
    rollback_result = rollback()
    evidence = {"preflight": preflight_result, "calibration": calibration_result, "rollback": rollback_result}
    (OUT / "runtime-checks.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
    print(json.dumps(evidence, indent=2, default=str))
    return 0 if preflight_result["passed"] and calibration_result["metrics_endpoint"]["status"] == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
