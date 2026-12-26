# STARTUP_FIX_REPORT — `get_db` import error

## 1. Root cause

`app/routers/live_battle.py` imported **`get_db`** from `app.database.session`, but **`session.py` never defined or exported `get_db`**. The project’s async SQLAlchemy dependency is implemented as **`get_session`** (with alias `get_async_session = get_session`). Every other router uses `Depends(get_session)`. `live_battle.py` was the only file using the non-existent `get_db` name, causing **`ImportError: cannot import name 'get_db'`** when `app.main` loaded the router.

## 2. Files changed

| File |
|------|
| `app/routers/live_battle.py` |

## 3. Exact imports / functions changed

| Location | Before | After |
|----------|--------|-------|
| Import line | `from app.database.session import get_db` | `from app.database.session import get_session` |
| `create_battle` | `Depends(get_db)` | `Depends(get_session)` |
| `start_battle` | `Depends(get_db)` | `Depends(get_session)` |
| `stop_battle` | `Depends(get_db)` | `Depends(get_session)` |

No changes to `app/database/session.py` — it already exposes the correct dependency.

## 4. Why this matches the canonical session pattern

`app/database/session.py` defines:

```python
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
```

Routers such as `healing.py`, `currency_shop.py`, `hero.py`, and `auction.py` use:

`db: AsyncSession = Depends(get_session)`.

Aligning `live_battle.py` with **`get_session`** is the minimal, evidence-based fix and avoids duplicating session factories or introducing a second public name for the same generator.

## 5. Remaining startup risks

- **Environment:** Missing `DATABASE_URL`, Redis, or other settings can still fail startup after imports succeed — unrelated to this fix.
- **Other import errors:** If another module fails on import, the stack trace will differ; this change only removes the `get_db` import failure.
- **Runtime DB errors:** Endpoints still require a working DB engine and migrations as before.

## 6. Exact command to retest server startup

From the server root directory (`arena/Server` in this repo; use your own path if deployed elsewhere):

```powershell
cd D:\git\arena\Server
python -c "import app.main; print('import ok')"
```

Then start the API as you normally do, for example:

```powershell
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

(Use the same Python interpreter and env vars as production.)

## Other `get_db` usages

**None** in this codebase after the fix — repository-wide search showed only `live_battle.py` referenced `get_db`.
