"""Bounded advertising diagnostics without disclosing configuration or paths."""
import asyncio
import subprocess
import tempfile
from pathlib import Path
from functools import lru_cache

from sqlalchemy import inspect
from starlette.concurrency import run_in_threadpool

from app.services.sponsor_asset_storage import AssetError, decoder_python, storage_root, decoder_probe_png, png_bounds, decoder_failure_details
from app.services.sponsor_boards import MAX_ROTATION_CREATIVES, ROTATION_INTERVAL_MS


@lru_cache(maxsize=8)
def _decoder_ready(executable, modified):
    del modified
    try:
        entry = Path(__file__).with_name("sponsor_asset_storage.py")
        result = subprocess.run([executable, "-I", str(entry), "--decode"], input=decoder_probe_png(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        return result.returncode == 0 and png_bounds(result.stdout) == (4, 1)
    except subprocess.TimeoutExpired as exc:
        raise AssetError("SPONSOR_UPLOAD_DECODER_TIMEOUT", 503) from exc
    except OSError as exc:
        raise AssetError("SPONSOR_UPLOAD_DECODER_UNAVAILABLE", 503) from exc
    except AssetError:
        return False


def _local_readiness():
    causes = []
    storage_ok = decoder_ok = False
    try:
        root = storage_root(required=True)
        root.mkdir(parents=True, exist_ok=True)
        # An actual bounded create/delete detects ACL and read-only volumes.
        with tempfile.TemporaryFile(dir=root):
            pass
        storage_ok = True
    except (OSError, AssetError) as exc:
        causes.append({"code": getattr(exc, "code", "SPONSOR_UPLOAD_STORAGE_FAILED"),
            "message": "Сховище рекламних зображень недоступне для запису.",
            "action": "Перевірте SPONSOR_ASSET_DIRECTORY та права запису облікового запису сервера."})
    try:
        executable = decoder_python()
        decoder_ok = _decoder_ready(str(executable), executable.stat().st_mtime_ns)
        if not decoder_ok:
            raise AssetError("SPONSOR_UPLOAD_DECODER_UNAVAILABLE", 503)
    except (OSError, AssetError) as exc:
        code = getattr(exc, "code", "SPONSOR_UPLOAD_DECODER_UNAVAILABLE")
        causes.append({"code": code, **decoder_failure_details(code)})
    return storage_ok, decoder_ok, causes


async def advertising_readiness(db):
    storage_ok, decoder_ok, causes = await run_in_threadpool(_local_readiness)
    schema_ok = False
    required = {"sponsors", "sponsor_campaigns", "sponsor_creatives", "sponsor_placements",
        "sponsor_admin_actions", "sponsor_board_bindings", "sponsor_context_bindings",
        "sponsor_presentations", "sponsor_displays", "sponsor_daily_aggregates"}
    try:
        async def tables():
            connection = await db.connection()
            return await connection.run_sync(lambda conn: set(inspect(conn).get_table_names()))
        schema_ok = required <= await asyncio.wait_for(tables(), timeout=3)
        if not schema_ok:
            causes.append({"code": "SPONSOR_SCHEMA_UNAVAILABLE",
                "message": "У базі немає потрібної схеми реклами та фізичних табло.",
                "action": "Перевірте версію схеми (потрібна 0056 або новіша); виконайте окрему перевірену міграцію після резервної копії."})
    except Exception:
        await db.rollback()
        causes.append({"code": "SPONSOR_DATABASE_UNAVAILABLE",
            "message": "API не може перевірити рекламну схему у налаштованій базі.",
            "action": "Перевірте стан бази даних і першу помилку підключення в журналі API."})
    return {"available": schema_ok, "upload_available": schema_ok and storage_ok and decoder_ok,
        "schema_available": schema_ok, "storage_available": storage_ok, "decoder_available": decoder_ok,
        "admin_url": "/sponsorship/admin", "authentication": "current_database_admin_required", "causes": causes,
        "formats": ["image/png"], "max_upload_bytes": 262144, "max_width": 1024, "max_height": 256,
        "aspect_ratio": "4:1", "rotation": {"rule": "battle_clock_v1", "interval_ms": ROTATION_INTERVAL_MS,
            "max_creatives_per_locale": MAX_ROTATION_CREATIVES}}
