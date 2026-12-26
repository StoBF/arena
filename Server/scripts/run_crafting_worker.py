"""Dedicated crafting worker entry point.

Deploy this process as one independently supervised worker role rather than
coupling crafting throughput to the number of web/Uvicorn workers.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import settings, validate_crafting_operational_settings
from app.services.crafting_metrics import prometheus_text
from app.tasks.crafting import craft_completion_task, new_worker_state


async def main() -> None:
    # The worker role is explicit so an accidental production invocation with
    # an empty/ambiguous identity fails before it can claim queue rows.
    validate_crafting_operational_settings()
    if not settings.CRAFT_WORKER_ENABLED:
        raise RuntimeError("CRAFT_WORKER_ENABLED must be true for the dedicated worker role")
    state = new_worker_state(os.getenv("CRAFT_WORKER_ID") or settings.CRAFT_WORKER_ID)
    class MetricsHandler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path not in ("/metrics", "/health"):
                self.send_response(404)
                self.end_headers()
                return
            body = prometheus_text().encode("utf-8") if self.path == "/metrics" else b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    metrics_server = ThreadingHTTPServer((settings.CRAFT_METRICS_HOST, int(settings.CRAFT_METRICS_PORT)), MetricsHandler)
    metrics_thread = Thread(target=metrics_server.serve_forever, name="craft-metrics", daemon=True)
    metrics_thread.start()
    logging.info("[CRAFT] dedicated worker id=%s metrics=http://%s:%s/metrics", state["worker_id"], settings.CRAFT_METRICS_HOST, metrics_server.server_address[1])

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    def request_stop(*_args):
        loop.call_soon_threadsafe(stop.set)
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, request_stop)
        except (ValueError, OSError):
            pass
    worker_task = asyncio.create_task(craft_completion_task(worker_state=state))
    try:
        await stop.wait()
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        metrics_server.shutdown()
        metrics_server.server_close()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(main())
