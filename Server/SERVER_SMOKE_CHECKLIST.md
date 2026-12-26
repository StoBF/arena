# SERVER_SMOKE_CHECKLIST.md

Evidence source: `app/main.py` router includes and the listed router modules (`app/routers/*.py`). Paths below are **exact** URL paths relative to the API base (e.g. `http://localhost:8000`).

---

## 1. Startup status summary

From `app/main.py` `lifespan`:

| Phase | Behavior |
|-------|----------|
| **PostgreSQL** | `wait_for_postgres_ready()` runs before app serves traffic. |
| **DB / SQLite** | `create_db_and_tables()` for SQLite; otherwise migrations expected for Postgres. |
| **Seeding** | `seed_resources` + `seed_armor` run in try/except; failure is logged, startup continues. |
| **Redis** | `redis_cache.connect()` if `REDIS_URL` is set. |
| **Auction** | `run_auction_sweep_once(session)` runs at startup (try/except; failure logged). |
| **Background tasks** | `delete_old_heroes_task`, `close_expired_auctions_task` started after startup. |

**Implication:** Uvicorn “started” plus auction sweep completing does **not** guarantee Redis is configured or that `/health` reports `redis: true` — verify with the health endpoint below.

**Active routers (subset, from `main.py`):** `/auth`, `/heroes`, `/auctions`, `/bids`, `/inventory`, `/equipment`, `/chat/*`, `/health`, `/server`, `/craft`, plus many others (battle, clan, raid_boss, etc.).

## Operational probes

`GET /health/live` is the liveness probe for restart decisions. It returns
`200` with `PROCESS_ALIVE` when the process can return diagnostics and does not
depend on PostgreSQL, Redis, or authority configuration.

`GET /health/ready` is the traffic-readiness probe. It returns `200` only when
PostgreSQL responds, the exact Alembic revision
`0026_replay_version_contract` is present, canonical authority configuration
is valid, configured Redis responds (or Redis is intentionally disabled), and
lifespan/background startup is complete. Failure returns `503` with a typed
`not_ready` body (`NOT_READY`) and stable check codes; success includes
`ready=true` and `READY`. It never runs migrations or exposes credentials. The
legacy `/health` endpoint remains a backward-compatible diagnostic summary and
must not be used as a traffic gate.

The production Docker Compose healthcheck calls `/health/ready` using Python's
standard library (the image does not require `curl`): interval 10 seconds,
timeout 5 seconds, 12 retries, and a 20-second start period.

---

## 2. First 10 endpoints to test manually

Use these in order when possible (token from login is required for most).

| # | Method | Path | Auth | Minimal payload / query | Expected success shape | Subsystem validated |
|---|--------|------|------|-------------------------|------------------------|---------------------|
| 1 | `GET` | `/health/` or `/health` | **No** | — | JSON: `status` (`"ok"` or `"error"`), `db` (bool), `redis` (bool) | DB connectivity + Redis cache probe (`app/routers/health.py`) |
| 2 | `POST` | `/auth/login` | **No** | `{"login":"email_or_username","password":"secret"}` (schema: `UserLogin` in `app/schemas/user.py`) | JSON: `access_token`, `refresh_token`, `token_type` | Login + JWT issuance (`app/routers/auth.py`) |
| 3 | `GET` | `/auth/me` | **Yes** — `Authorization: Bearer <access_token>` | — | JSON: `UserWithBalance` — `id`, `email`, `username`, `balance`, `reserved` | Auth dependency + user profile (`app/routers/auth.py`) |
| 4 | `GET` | `/heroes/` | **Yes** | Query optional: `limit`, `offset` (defaults in router) | JSON: paginated `items`, `total`, `limit`, `offset` (`HeroesPaginatedResponse`) | Hero list + cache path (`app/routers/hero.py`) |
| 5 | `POST` | `/heroes/generate` | **Yes** | `{"locale":"en"}` or `"pl"` / `"uk"`; optional `"seed": "<hex>"` (`HeroGenerateRequest`) | Single hero JSON (`HeroRead`) | Hero generation + persistence (`app/routers/hero.py`) |
| 6 | `GET` | `/inventory/` or `/inventory` | **Yes** | `hero_id` optional query (int) | JSON array of stash rows (`StashOut` list) | Stash / inventory (`app/routers/inventory.py`) |
| 7 | `GET` | `/equipment/` | **Yes** | — | JSON array of `EquipmentOut` | Equipment listing for user’s heroes (`app/routers/equipment.py`) |
| 8 | `GET` | `/auctions/lots` | **Yes** | Query optional: `limit`, `offset` | JSON: `items`, `total`, `limit`, `offset` (`AuctionLotsPaginatedResponse`) | Hero auction lots + Redis cache path (`app/routers/auction.py`) |
| 9 | `POST` | `/bids/` | **Yes** | **Either** `{"lot_id": <int>, "amount": "<decimal>"}` **or** `{"auction_id": <int>, "amount": "<decimal>"}` — exactly one of `lot_id` or `auction_id` per `BidCreate` | JSON: `BidOut` (bid id, amounts, target ids, timestamps) | Bidding service (`app/routers/bid.py`) |
| 10 | `GET` | `/chat/history` | **Yes** | Query **required:** `channel` = `general`, `trade`, or `private` (regex in router); optional `limit` (default 50), optional `user_id` | JSON array of `ChatMessageOut` (`id`, `channel`, `sender_id`, `recipient_id`, `text`, `created_at`) | Chat DB read path (`app/routers/chat.py`) |

**Auth header for rows 3–10:**  
`Authorization: Bearer <access_token>`  
(As implemented by `get_current_user` / `get_current_user_info` in `app/auth`.)

---

## 3. Not covered in the first 10 (still high priority)

| Area | Method | Path | Auth | Notes |
|------|--------|------|------|------|
| Server status | `GET` | `/server/status` | **No** | `ServerStatusOut`: `status`, `online_players` (`app/routers/server.py`). |
| Hero delete | `DELETE` | `/heroes/{hero_id}` | Yes | After `POST /heroes/generate`, use returned hero `id` (`app/routers/hero.py`). |
| Craft (catalog) | `GET` | `/craft/recipes` | **No** | Public recipe list (`app/routers/craft.py`). |
| Craft (start) | `POST` | `/craft/start` | Yes | `{"recipe_id": <int>}` (`CraftStartIn`) |

---

## 4. Retest command

```powershell
cd D:\git\arena\Server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Use `curl`, Postman, or OpenAPI at `/docs` for the calls above.
