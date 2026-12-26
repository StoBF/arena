"""Transaction boundary for replayable SQL commands (not worker I/O)."""
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


async def run_command(db: AsyncSession, execute, lookup, *, intent):
    """Retry only an acknowledged transaction abort; never repeat an unknown commit.

    Both callbacks receive a session. lookup is read-only and MUST validate actor,
    action, intent and payload. The request's authentication transaction has ended.
    """
    if db.in_transaction():
        raise RuntimeError("The command must own its transaction")
    for attempt in range(3):
        try:
            async with db.begin():
                result = await execute(db)
            return result
        except (DBAPIError, OSError) as exc:
            original = getattr(exc, "orig", exc)
            state = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
            if state in {"40001", "40P01", "55P03"}:
                if attempt < 2:
                    db.expire_all()
                    continue
                raise HTTPException(503, detail={"code": "COMMAND_RETRY_EXHAUSTED",
                                                "intent": intent}) from exc
            if not (isinstance(original, OSError) or getattr(exc, "connection_invalidated", False)
                    or str(state).startswith("08")):
                raise
            # The server may have committed even if the driver lost its response.
            # Do not run any compensation; use an independent unit of work.
            try:
                async with AsyncSession(bind=db.bind) as fresh:
                    prior = await lookup(fresh)
                    if prior is not None:
                        return prior
            except (DBAPIError, OSError) as read_error:
                raise HTTPException(503, detail={"code": "COMMAND_OUTCOME_UNKNOWN",
                                                "intent": intent}) from read_error
            raise HTTPException(503, detail={"code": "COMMAND_OUTCOME_UNKNOWN",
                                            "intent": intent}) from exc
