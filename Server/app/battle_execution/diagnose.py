"""Read-only support export: python -m app.services.battle_execution.diagnose --room 80."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path


async def diagnose(*, room_id=None, battle_uuid=None):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine
    from app.core.config import settings
    from .contract import source_identity

    if (room_id is None) == (battle_uuid is None):
        raise ValueError("Choose room or battle")
    parsed = make_url(settings.DATABASE_URL)
    if parsed.drivername != "postgresql+asyncpg":
        raise ValueError("PostgreSQL diagnostic required")
    engine = create_async_engine(settings.DATABASE_URL, pool_size=1, max_overflow=0,
                                 connect_args={"timeout": 5})
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            await connection.execute(text("SET LOCAL statement_timeout='5000ms'"))
            revision = (await connection.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            condition = "j.room_id = :identity" if room_id is not None else "j.battle_uuid = :identity"
            jobs = (await connection.execute(text("""
                SELECT j.job_id,j.battle_uuid,j.room_id,j.state,j.attempt_count,j.generation,
                       j.last_error,j.source_sha256,j.created_at,j.started_at,j.finished_at,
                       b.status AS battle_status,b.summary_json->>'end_reason' AS end_reason,
                       b.summary_json->'notes' AS battle_notes
                FROM combat_execution_jobs j
                JOIN combat_v2_battles b ON b.id=j.battle_id WHERE """ + condition),
                {"identity": room_id if room_id is not None else battle_uuid})).mappings().all()
            exported = []
            for job in jobs:
                attempts = (await connection.execute(text("""
                    SELECT generation,state,error_code,started_at,finished_at
                    FROM combat_execution_attempts WHERE job_id=:job_id ORDER BY generation
                """), {"job_id": job["job_id"]})).mappings().all()
                exported.append({**dict(job), "attempts": [dict(row) for row in attempts]})
        return {"read_only": True, "revision": revision,
                "deployed_source_sha256": source_identity()["sha256"], "jobs": exported,
                "scope": "Execution identity/status/error codes only; no credentials, input payloads or attempt secrets"}
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--room", type=int)
    identity.add_argument("--battle")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = asyncio.run(diagnose(room_id=args.room, battle_uuid=args.battle))
        encoded = json.dumps(result, default=str, indent=2)
        if args.output:
            args.output.write_text(encoded, encoding="utf8")
        else:
            print(encoded)
        return 0
    except Exception as exc:
        # Driver/SQL exception text may contain credentials or private SQL data.
        print(json.dumps({"diagnostic_failed": type(exc).__name__, "read_only": True}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
