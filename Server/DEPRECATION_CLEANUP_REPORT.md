# DEPRECATION_CLEANUP_REPORT — FastAPI `Query(regex=...)` → `pattern=...`

## 1. Files changed

| File |
|------|
| `app/routers/raid_boss.py` |

## 2. Exact replacements made

| Line (approx.) | Before | After |
|----------------|--------|-------|
| `get_access_ranking` | `Query("weekly", regex="^(weekly|monthly)$")` | `Query("weekly", pattern="^(weekly|monthly)$")` |
| `get_my_score` | `Query("weekly", regex="^(weekly|monthly)$")` | `Query("weekly", pattern="^(weekly|monthly)$")` |
| `add_access_points` | `Query("weekly", regex="^(weekly|monthly)$")` | `Query("weekly", pattern="^(weekly|monthly)$")` |

Same regex string `^(weekly|monthly)$`; only the keyword parameter name changed from deprecated `regex` to `pattern`.

## 3. Why behavior is unchanged

FastAPI/Pydantic document `pattern` as the supported replacement for `regex` on string constraints. The validation rule is still the same regular expression; defaults (`"weekly"`), parameter names (`cycle`), and other `Query` options (`le=50`, `...`) were not modified.

## 4. Retest command

From the server root (with your venv activated):

```powershell
cd D:\git\arena\Server
uvicorn app.main:app --reload
```

Confirm startup logs no longer show `FastAPIDeprecationWarning` for `regex` in `raid_boss.py` (or run the app test suite if you have one covering these routes).
