# Cursor workflow rules (contract-driven development)

This repository is **contract-driven**: the authoritative source of truth is the **server persistence + server runtime payloads**.
Cursor must not implement features/bugfixes based on UI heuristics or guessed enums.

## Project map (authoritative)

- **Server**: `arena/Server/app/`
  - **FastAPI entrypoint**: `arena/Server/app/main.py` (`app.main:app`)
  - **Routers**: `arena/Server/app/routers/`
  - **DB session/engine**: `arena/Server/app/database/session.py`
  - **SQLAlchemy models**: `arena/Server/app/database/models/`
  - **Alembic**: `arena/Server/alembic.ini` + `arena/Server/migrations/`
  - **DB URL source**: `DATABASE_URL` env var (also loaded from `arena/Server/app/.env`)
- **Client**: `arena/client/` (Godot; API usage typically in `arena/client/scripts/network/`)

## Runtime snapshot source-of-truth (server machine vs workspace)

This project runs on a real server machine where the server checkout typically lives at:

- `D:\Games\Server`

The runtime contract snapshot should be generated **on the server machine** against the **real PostgreSQL DB**, then copied into this Cursor workspace at:

- `docs/runtime_contract_snapshot.md`

## Canonical pre-change checklist (required)

Before changing **any** server or client code, Cursor must inspect and cite the following, in this order:

1. **SQLAlchemy models**
   - Find the relevant table/model(s) in `arena/Server/app/database/models/`.
2. **Alembic migrations**
   - Inspect `arena/Server/migrations/versions/` for the table/column history and any safety guards.
3. **Runtime contract snapshot**
   - Regenerate and read `docs/runtime_contract_snapshot.md` (see “How to regenerate” below).
4. **Relevant server router/service flow**
   - Trace the exact route handler(s) under `arena/Server/app/routers/` and any called services/domain modules.
5. **Relevant client payload/UI flow**
   - Locate client call sites that hit the route(s) and verify payload shaping/usage.

If any of these artifacts are missing or stale, Cursor must generate/refresh them before implementing code changes.

## Persistence contract is a gate (model/migration/DB must agree)

If **SQLAlchemy models**, **Alembic migrations**, and the **real PostgreSQL schema** differ:

- **Stop feature work immediately.**
- Fix the persistence contract first:
  - Update migrations (preferred) and/or models so they converge.
  - Regenerate `docs/runtime_contract_snapshot.md`.
  - Only then proceed with feature/bug work.

This project must not accumulate “it works locally” drift where app code assumes columns/enums that do not exist in the live DB.

## Hard rules (no guessing)

- **Never guess enum values.**
  - Always read them from:
    - The Python enum definitions in models (e.g. `BattleRoomMode`, `BattleRoomStatus`), and/or
    - The live Postgres enum types in `docs/runtime_contract_snapshot.md`.
- **Never infer room mode / team size from UI state** if the server provides an authoritative value.
  - Example: tactical rooms use an authoritative `battle_rooms.mode` and must not be inferred from roster length.
- **Treat server payloads and DB schema as authoritative.**
  - Client/UI must adapt to server contracts, not the reverse.
- **Prefer root fixes over symptom patches.**
  - Fix the data contract or server truth first; only then adjust UI.

## Tactical battle rooms (strict contract + historical failure modes)

Authoritative model: `battle_rooms` + tactical routers (`/battle/room/*`) in `arena/Server/app/routers/battle_room.py`.

- **Authoritative room mode / team size**
  - `battle_rooms.mode` is authoritative (e.g. `"1v1"`, `"5v5"`). Never infer from roster length or UI module state.
  - Any UI capacity, slot count, ready gating, and layout must be derived from `mode` (or server-provided `team_size` field).
- **No client-side heuristics**
  - Client must not “guess” mode, status, planning time remaining, or capacity.
  - Client must render planning state from **canonical planning payload** (prefer `GET /battle/room/{id}/planning`).
- **Lifecycle contract**
  - Create → Join → Assign heroes → Planning (timer) → Ready/Unready → Simulating → Completed (result) → Leave/Cancel.
  - Client must treat `status` transitions as authoritative and rehydrate state on transitions.
  - `planning_ends_at` / `planning_seconds_remaining` are authoritative for countdown logic.
- **No room mode mutation**
  - Leave/cancel must never mutate `battle_rooms.mode`. Mode is part of the room identity and must remain stable across refresh/leave.
- **Roster / readiness invariants**
  - Ready/simulate must validate roster size against `mode` on the server.
  - Client must not assume “1 hero means 1v1” or similar—only `mode` decides.
- **Cross-client sync requirements**
  - If another client can change the room (orders/directives/ready), the client must rehydrate authoritative state:
    - WS can be used for event-driven updates, but the client must support **polling + full refresh** (`GET /planning`) for reconciliation.
  - If WS drops or events are missed, the client must re-request authoritative planning payload.

## Raid boss / PvE rooms (authoritative lifecycle)

Raid/PvE is server-authoritative and must not be implemented via UI assumptions.

- **Authoritative room/boss state**
  - Treat raid room status, boss phase/state, timers, and participation eligibility as authoritative server fields.
- **Participation rules**
  - Client must not assume eligibility; always rely on server responses for “can join / can attack / cooldown remaining”.
- **Reward/drop contract**
  - Reward payloads and drop tables are server-owned; client must render exactly what server returns.
- **Cooldown/timer contract**
  - Any cooldowns, lockouts, or scheduled transitions must come from server timestamps/durations.
- **Boss lifecycle + cleanup**
  - Ensure lifecycle includes cleanup paths (expired rooms, finished bosses, abandoned sessions) driven by server tasks/sweeps.
- **No client assumptions without server truth**
  - If the server does not provide a field, do not invent it; add it server-side and update snapshot first.

## Heroes (availability + locking contract)

Hero availability is a contract across multiple systems (rooms, auctions, death, deletion).

- **Lock/unlock rules**
  - If a hero is engaged (battle room, raid, auction escrow, etc.), server must expose an authoritative “available/locked” state.
  - Client must not assume a hero is selectable based on UI context alone.
- **Availability across states**
  - Before feature work, inspect hero state columns (e.g. condition, dead/permadead flags, soft-delete flags, auction flags) and snapshot distinct values.
  - A hero must not be simultaneously “equipped/in battle/auctioned” unless explicitly allowed by server contract.
- **No feature work without hero state contract**
  - Any change that selects heroes, assigns heroes to rooms, or filters hero lists requires checking models + migrations + live DB schema first.

## Inventory / equipment (server-authoritative equipment state)

- **Active hero selection contract**
  - Active hero context must be explicit in server payloads (no UI-only selection that affects persistence).
- **Storage context vs player hub context**
  - Client must treat “inventory grid”, “stash”, “equipment slots”, and “escrow/auction” as distinct server-backed contexts.
- **Equipment is authoritative on the server**
  - Client must not infer equipped items from local caches; always reconcile with server equipment payload.
  - Prefer server-returned `item_instance_id` / template ids instead of inventing linking rules.

## Auctions (24h lifecycle + sweep governance)

- **24h lifecycle**
  - Auction timing, expiry, and status transitions are server-owned; client must display server truth.
- **Startup sweep requirements**
  - Server startup must sweep/close expired auctions; this is part of system correctness (not optional UX).
- **Fixed payload/field naming**
  - Auction payload fields must be stable and consistent across endpoints (no “status/status_code/state” drift).
- **No client guessing of status**
  - Never guess auction status values; read from server enums/DB snapshot.

## Persistence governance (enum/schema discipline)

- **Enum changes require full contract work**
  - Any enum change requires:
    - model update
    - migration (type change / new value) + backfill where applicable
    - regenerated runtime snapshot + runtime verification checklist
- **No mixed enum/string representations**
  - Do not mix ad-hoc strings in some tables with SQLAlchemy enums in others for the same concept.
  - Pick one canonical representation and migrate fully.
- **Gate remains absolute**
  - If model/migration/live DB disagree, stop feature work and fix persistence contract first.

## Sync governance (WS vs polling, rehydration rules)

- **Define authority**
  - WS is for *events*; REST is for *state* unless explicitly defined otherwise.
  - If a feature can be modified remotely (other player, server timers, sweeps), the client must be able to **rehydrate** the authoritative state via REST.
- **Reconciliation**
  - On reconnect, missed events, or any suspicious state, client must request authoritative state and overwrite local projections.
  - Never “merge heuristically” when the server has canonical fields.

## Bugfix classification (required)

When fixing a bug, Cursor must explicitly classify it as one (or more) of:

- **Client bug**: UI state, payload shaping, deserialization, event ordering, caching.
- **Server bug**: router/service/domain logic, validation, auth, lifecycle.
- **DB contract bug**: schema mismatch, missing/incorrect constraints, bad enum values/types.
- **Sync bug**: client/server disagree on payload shape or timing; stale data; websocket vs REST divergence.
- **Lifecycle bug**: startup/seed/migration timing, background tasks, race conditions.

If the bug touches persistence or payload shape, Cursor must regenerate the runtime contract snapshot first.

## API route discipline

- Before changing **API routes**:
  - Enumerate server routes (from runtime snapshot).
  - Find and verify **all** client call sites hitting those routes.
  - Ensure backward compatibility or update all call sites in the same change.
- Before changing **client payload handling**:
  - Verify the **server response shape** (router output / pydantic models / runtime snapshot).
  - Never “patch until it stops crashing” without confirming the contract.

## Runtime verification checklist (required after changes)

Every change must end with a concrete verification checklist, grounded in runtime contracts. Example checklist items:

- Regenerate `docs/runtime_contract_snapshot.md` and confirm:
  - Alembic revision matches expectation
  - Enum values contain the required entries
  - Key tables/columns exist with correct types
- Hit the relevant FastAPI route(s) and validate:
  - Response JSON shape and required fields
  - Error conditions (4xx/5xx) and messages
- Validate client call site(s):
  - Request payload matches server input expectations
  - Client UI state updates reflect authoritative server fields (no heuristic inference)

## How to regenerate the runtime contract snapshot (developers)

### Recommended (Windows)

Run:

- `scripts\\generate_runtime_contract.bat`
  - On the server machine (recommended): `scripts\\generate_runtime_contract.bat "D:\\Games\\Server"`

### Python (cross-platform)

Run from repo root:

- `python scripts/generate_runtime_contract.py`

The generator will write/update:

- `docs/runtime_contract_snapshot.md`

## Standard workflow before every feature/bugfix (required)

1. **Generate a fresh runtime snapshot on the server machine**
   - Run on server machine: `scripts\\generate_runtime_contract.bat "D:\\Games\\Server"`
   - This produces: `D:\\Games\\Server\\docs\\runtime_contract_snapshot.md` (default)
2. **Copy snapshot into Cursor workspace**
   - Copy from server machine → this repo: `docs/runtime_contract_snapshot.md`
3. **Read rules + snapshot before work**
   - Read `docs/CURSOR_WORKFLOW_RULES.md` + `docs/runtime_contract_snapshot.md`
4. **Only then change code**
   - Implement changes with persistence-first governance and a runtime verification checklist.

## Standard prompt template (paste into Cursor before each task)

Use this template to force contract-first behavior:

> You are working in a contract-driven repo. Before changing any code, inspect and cite:
> - SQLAlchemy models for the relevant tables
> - Alembic migrations touching those tables
> - `docs/runtime_contract_snapshot.md` (assume it was generated from the live server DB)
> - Server router/service flow for the affected endpoints
> - All client call sites for those endpoints
>
> If models/migrations/live DB differ, stop and fix persistence contract first.
> Never guess enum values. Treat server payload + DB schema as authoritative.
>
> Task: <describe the feature/bugfix here>

## Environment assumptions (contract generator)

- **DB connection**:
  - Uses `DATABASE_URL` if set, otherwise reads `arena/Server/app/.env` (same as server).
  - For Postgres, expects a URL like `postgresql+asyncpg://...` (it will convert to a sync driver for inspection).
- **Secrets safety**:
  - The snapshot **must not** dump user rows, emails, tokens, JWT secrets, or any free-text PII.
  - Only schema, enum types/values, and limited distinct samples from known safe columns are included.
- **FastAPI route listing**:
  - Imports `app.main:app`. If JWT env vars are missing, the generator sets a safe dev-only fallback **in-process** for introspection only.

