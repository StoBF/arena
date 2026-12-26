"""Black-box SCC readiness routing checks, including FastAPI's non-flat include tree.

Use a separate interpreter for the real Arena readiness service. No app lifespan,
ambient database, credentials, mocks or generated success responses.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
BACKEND = SCRIPTS.parents[1] / "Server"


async def exercise():
    sys.path[:0] = [str(SCRIPTS), str(BACKEND)]
    import fastapi
    import starlette
    import uvicorn
    from fastapi import APIRouter, FastAPI
    from server_control import runner
    from server_control.runtime import ControlRuntime

    # Exercise the exact gate that rejected non-flat routers, not just
    # standalone test apps. Keep runner's logging changes inside this child.
    sys.argv = [str(runner.__file__), "--check-imports"]
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        runner.main()
    receipt = json.loads(output.getvalue().splitlines()[-1])
    from app.main import app
    from app.routers.health import readiness, router

    direct = FastAPI()
    direct.add_api_route("/health/ready", readiness)
    included = FastAPI()
    included.include_router(router)
    nested = FastAPI()
    child = APIRouter()
    child.add_api_route("/ready", readiness)
    parent = APIRouter()
    parent.include_router(child, prefix="/health")
    nested.include_router(parent)
    hidden = FastAPI(openapi_url=None)
    hidden.include_router(router, include_in_schema=False)
    mounted = FastAPI()
    subapp = FastAPI()
    subapp.add_api_route("/ready", readiness, include_in_schema=False)
    mounted.mount("/health", subapp)
    wrong = FastAPI()
    wrong.include_router(router, prefix="/v2")
    post_only = FastAPI()
    post_only.add_api_route("/health/ready", readiness, methods=["POST"])
    slash = FastAPI()
    slash.add_api_route("/health/ready/", readiness)
    cases = {"installed": app, "direct": direct, "included": included, "nested": nested, "hidden": hidden,
             "mounted": mounted, "missing": FastAPI(), "wrong_prefix": wrong,
             "wrong_method": post_only, "redirect": slash}
    results = {}
    control = ControlRuntime(Path.cwd())
    for name, app in cases.items():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            control.config = {"base_url": f"http://127.0.0.1:{port}"}
            server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False,
                                                   log_config=None, loop="asyncio"))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Uvicorn exited before startup")
                    await asyncio.sleep(.01)
                response, ready = await asyncio.to_thread(control._observe_readiness, timeout=8)
                results[name] = [response["status_code"], control._checks["readiness_route"]["status"],
                                 ready, (response.get("data") or {}).get("code")]
            finally:
                server.should_exit = True
                await task
    print(json.dumps({"fastapi": fastapi.__version__, "starlette": starlette.__version__,
                      "import": receipt, "cases": results}))


class DispatchTests(unittest.TestCase):
    def test_exact_http_dispatch_without_lifespan(self):
        with tempfile.TemporaryDirectory() as work, socket.socket() as closed:
            # Reserve a port without listening. The real health service must
            # fail its DB check rather than opening the developer's database.
            closed.bind(("127.0.0.1", 0))
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("ARENA_", "PG", "DATABASE_", "JWT_", "REDIS_", "MVP_"))}
            settings = Path(work) / "isolated.env"
            settings.touch()
            env.update(APP_ENV="local", ARENA_ENV_FILE=str(settings), REDIS_URL="",
                       ARENA_CONTROL_MANAGED="true", RUN_ALEMBIC_ON_STARTUP="false",
                       JWT_SECRET_KEY=secrets.token_urlsafe(34), HTTP_TRACE_BODIES="false",
                       DATABASE_URL=f"postgresql+asyncpg://scc@127.0.0.1:{closed.getsockname()[1]}/scc_route_test")
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--routes"],
                                    cwd=work, env=env, capture_output=True, timeout=115, check=True)
            data = json.loads(result.stdout.decode().splitlines()[-1])
        receipt = data.pop("import")
        self.assertTrue(receipt["ok"])
        self.assertFalse(receipt["lifespan_started"])
        self.assertEqual(Path(receipt["module_path"]), BACKEND / "app/main.py")
        print(data)
        for name in ("installed", "direct", "included", "nested", "hidden", "mounted"):
            with self.subTest(case=name):
                self.assertEqual(data["cases"][name], [503, "ok", False, "NOT_READY"])
        for name, expected in (("missing", 404), ("wrong_prefix", 404), ("wrong_method", 405), ("redirect", 307)):
            with self.subTest(case=name):
                self.assertEqual(data["cases"][name][:3], [expected, "error", False])


if __name__ == "__main__":
    if "--routes" in sys.argv:
        asyncio.run(exercise())
    else:
        unittest.main()
