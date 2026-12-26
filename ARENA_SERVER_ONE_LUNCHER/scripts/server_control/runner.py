"""Exact repository app runner; stdin EOF/stop requests a normal ASGI shutdown."""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import logging.config
import os
from pathlib import Path
import sys
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from server_control.installation import confirm_backend
BACKEND = confirm_backend(ROOT, os.environ.get("ARENA_CONTROL_BACKEND_ROOT"))
sys.path.insert(0, str(BACKEND))


def main():
    start_cpu = time.process_time()
    if os.environ.get("ARENA_CONTROL_MANAGED") != "true":
        raise RuntimeError("Start this runner through ARENA SERVER CONTROL CENTER")
    if os.environ.get("RUN_ALEMBIC_ON_STARTUP") != "false":
        raise RuntimeError("Managed lifespan migrations must be disabled: the controller owns database preparation")
    from server_control.runtime import sanitize
    from app.core.log_redaction import sanitize_log_text

    class Redaction(logging.Filter):
        def filter(self, record):
            record.msg = sanitize(sanitize_log_text(record.getMessage()))
            record.args = ()
            if record.exc_info:
                # Tracebacks can embed SQL parameters, private worker inputs,
                # connection credentials or request bodies. Keep the type only.
                record.msg += " [" + record.exc_info[0].__name__ + "; sensitive traceback omitted]"
                record.exc_info = None
                record.exc_text = None
            return True

    # Retain the app logging setup but redirect managed output away from the
    # historical server.log, and filter before every managed handler writes.
    original = logging.config.dictConfig
    def configure(configuration):
        configuration = copy.deepcopy(configuration)
        for handler in configuration.get("handlers", {}).values():
            if handler.get("filename"):
                handler.pop("filename", None)
                handler.pop("encoding", None)
                handler.pop("errors", None)
                handler.pop("mode", None)
                handler["class"] = "logging.NullHandler"
        original(configuration)
        for logger in [logging.getLogger()] + [item for item in logging.Logger.manager.loggerDict.values() if isinstance(item, logging.Logger)]:
            for handler in logger.handlers:
                handler.addFilter(Redaction())
    logging.config.dictConfig = configure
    if os.getenv("ARENA_CONTROL_PROFILE") == "existing-demo":
        # This existing wrapper owns the production-shaped durable execution
        # contract and source-fenced workers. Its configure verifies the exact
        # disposable cluster. No copying of gameplay/worker implementation.
        from demo_api import app
    else:
        from app.main import app
    from app.core.config import settings
    if "--check-imports" in sys.argv:
        import fastapi
        import starlette
        if not isinstance(app, fastapi.FastAPI):
            raise RuntimeError("Installed app.main:app is not FastAPI")
        # Included routers need not be flattened. Do not execute health
        # dependencies before the controller verifies PostgreSQL ownership.
        # ControlRuntime checks the exact GET on the server it starts/reuses.
        module = "demo_api" if os.getenv("ARENA_CONTROL_PROFILE") == "existing-demo" else "app.main"
        origin = Path(sys.modules[module].__file__).resolve()
        if module == "app.main" and origin != (BACKEND / "app/main.py").resolve():
            raise RuntimeError(f"Imported app.main outside the selected backend: {origin}")
        print(json.dumps({"ok": True, "backend_root": str(BACKEND),
                          "entrypoint": module + ":app", "module_path": str(origin),
                          "python": sys.executable, "python_version": sys.version.split()[0],
                          "fastapi": fastapi.__version__, "starlette": starlette.__version__,
                          "lifespan_started": False, "probe_pid": os.getpid(),
                          "import_cpu_s": round(time.process_time() - start_cpu, 3)}), flush=True)
        return
    import uvicorn

    configuration = uvicorn.Config(app, host=settings.HOST, port=settings.PORT,
        lifespan="on", access_log=False, timeout_graceful_shutdown=30,
        log_config=None)
    server = uvicorn.Server(configuration)
    stop_requested = threading.Event()
    def read_commands():
        try:
            for line in sys.stdin:
                if line.strip() == "stop":
                    stop_requested.set()
                    return
        finally:
            stop_requested.set()  # Parent vanished: do not leave an orphan.
    threading.Thread(target=read_commands, name="arena-parent-control", daemon=True).start()

    async def serve():
        async def watch():
            while not server.should_exit:
                stop_file = os.environ.get("ARENA_CONTROL_STOP_FILE")
                if stop_file:
                    try:
                        import hmac
                        if hmac.compare_digest(Path(stop_file).read_text(encoding="utf-8"), os.environ["ARENA_CONTROL_TOKEN"]):
                            stop_requested.set()
                    except (OSError, UnicodeError):
                        pass
                if stop_requested.is_set():
                    server.should_exit = True
                    return
                await asyncio.sleep(.2)
        watcher = asyncio.create_task(watch())
        try:
            await server.serve()
        finally:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
    asyncio.run(serve())


if __name__ == "__main__":
    if "--check-imports" in sys.argv:
        try:
            main()
        except Exception as error:
            from server_control.runtime import sanitize
            print(json.dumps({"ok": False, "code": "BACKEND_IMPORT_FAILED", "error_type": type(error).__name__,
                              "missing_module": error.name if isinstance(error, ModuleNotFoundError) else None,
                              "error": sanitize(f"{type(error).__name__}: {error}")}), flush=True)
            sys.exit(2)
    else:
        main()
