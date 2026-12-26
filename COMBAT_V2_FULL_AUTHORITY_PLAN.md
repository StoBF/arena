# COMBAT V2 FULL AUTHORITY PLAN

## 1. Objective
In this project, `full_authority` means `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)` uses Combat V2 as the only runtime battle engine for the room-facing completion path. The authoritative run becomes:

- `Server/app/services/combat_v2/room_bridge.py::CombatV2RoomBridge.prepare_room_battle(...)`
- `Server/app/services/combat_v2/simulation_persistence.py::CombatV2SimulationPersistenceService.run_and_persist(...)`
- `Server/app/services/combat_v2/result_projection.py::project_completed_battle_result(...)`

The room still writes a legacy-compatible `BattleResult` row and still serves `GET /battle/room/{id}/result` exactly as it does today. This mode does not remove legacy code yet. `Server/app/services/tactical_battle_simulation.py`, legacy `BattleResult`, `build_tactical_recap(...)`, reward distribution, trust application, betting settlement, and room broadcasts all remain in the repository until a later cleanup phase.

## 2. Current State Before Cutover
`authority_with_legacy_fallback` already proves the main pre-cutover path:

- `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)` can prepare Combat V2 state before any room-facing result write.
- It can run `CombatV2SimulationPersistenceService.run_and_persist(...)` from the prepared immutable snapshot.
- It can project Combat V2 output through `project_completed_battle_result(...)`.
- It can write a legacy-compatible `Server/app/database/models/battle_room.py::BattleResult` from projected Combat V2 output.
- It can continue the existing cleanup, reward, recap, betting, trust, and `BATTLE_COMPLETE` flow from projected data.
- If Combat V2 prepare, run, persistence, or projection fails before room completion commit, it can still execute the legacy simulator and complete the room.

Result projection and room-facing compatibility are already in place:

- `Server/app/services/combat_v2/result_projection.py` produces `winner_team`, projected `battle_log`, deterministic `rounds_done`, and stable `tactical_markers`.
- `Server/app/domain/tactical_recap.py::build_tactical_recap(...)` already accepts the projected `battle_log`.
- `Server/app/routers/battle_room.py::get_result(...)` still reads only `BattleResult` plus `BattleRoom`.
- Existing clients still receive the same `winner_team`, `battle_log`, `tactical_recap`, `rewards`, and room-status payloads.

## 3. Preconditions For Enabling Full Authority
Technical conditions:

- `Server/app/services/combat_v2/authority_mode.py` must explicitly support `full_authority`.
- `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)` must have a dedicated `full_authority` branch and must not fall through to `TacticalBattleSimulationEngine(...).run()`.
- Combat V2 prepared-state creation, completed persistence, and result projection must already pass targeted router integration tests under real room flow.
- `Server/app/services/combat_v2/result_projection.py` output must be stable enough for `build_tactical_recap(...)`, downstream `BattleResult` readers, and `get_result()`.
- Postgres-backed tests must pass for the full-authority path, not just SQLite, because the authoritative path depends on actual transaction behavior and JSONB persistence.
- Prepared/completed lifecycle guards must prove that one room run cannot silently produce multiple authoritative room-facing outcomes.

Operational conditions:

- `authority_with_legacy_fallback` must complete a burn-in window with acceptable failure and fallback rates.
- Structured logs must already show `room_id`, `battle_uuid`, mode, winner, tick count, event count, projection status, and failure reason.
- The rollback procedure must be rehearsed by changing only config values, not schema or code.
- The room allowlist must remain enabled for initial `full_authority` rollout.
- The on-call owner must have a runbook for switching the mode back to `authority_with_legacy_fallback`, `prepare_only`, or `disabled`.

## 4. Legacy Runtime Path To Disable
In `full_authority`, these legacy runtime calls must stop executing for the room simulation path:

- `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)`
  - The branch that executes `Server/app/services/tactical_battle_simulation.py::TacticalBattleSimulationEngine(team_a, team_b, room_id=room_id).run()`
  - The local fallback branch that currently runs the legacy engine after Combat V2 authority failure in `authority_with_legacy_fallback`
- `Server/app/services/combat_v2/dual_run_compare.py::CombatV2DualRunCompareService.run_for_room(...)`
  - This is a shadow-compare tool and should not run in `full_authority`

Legacy code that remains on disk but must not execute in `full_authority` room flow:

- `Server/app/services/tactical_battle_simulation.py::TacticalBattleSimulationEngine.run()`

## 5. Compatibility Layers That Must Remain
These layers must remain even after `full_authority` is enabled:

- `Server/app/database/models/battle_room.py::BattleResult` compatibility writes
- `Server/app/routers/battle_room.py::get_result(...)` compatibility behavior
- `Server/app/domain/tactical_recap.py::build_tactical_recap(...)`
- `Server/app/services/reward_distributor.py::RewardDistributor.distribute_pvp(...)`
- `Server/app/services/hero_pair_trust.py::apply_trust_after_pvp_battle(...)`
- `Server/app/services/betting_service.py::BettingService.lock_market(...)` and `BettingService.settle_market(...)`
- `Server/app/services/tactical_room_cleanup.py::cleanup_room_terminal_state(...)`
- `Server/app/services/tactical_room_realtime.py::broadcast_room(...)` for `SIMULATION_STARTED` and `BATTLE_COMPLETE`

These are still required because room-facing contracts and downstream services still depend on projected legacy-compatible data, not direct replay-manifest consumption.

## 6. Required battle_room.py Changes
`Server/app/routers/battle_room.py::_simulate_and_persist(room_id)` should treat `full_authority` as a sibling of `authority_with_legacy_fallback`, with the branch inserted at the same authoritative seam that already exists today: after room status is set to `simulating`, after Combat V2 prepare, after room teams/orders/directives are loaded, but before any call to `TacticalBattleSimulationEngine(...).run()` and before any `BattleResult` write.

What still happens in `full_authority`:

- resolve effective mode at the start of `_simulate_and_persist(room_id)`
- transition room `planning -> simulating`
- lock the betting market
- run `CombatV2RoomBridge.prepare_room_battle(room_id)` in the same prepare location as today
- broadcast `SIMULATION_STARTED`
- load hero orders, team entities, directives, hero names, hero-team map, and planning governance
- run `CombatV2SimulationPersistenceService.run_and_persist(initial_state)`
- run `project_completed_battle_result(...)`
- write `BattleResult` from projected output
- build tactical recap from projected output
- run `cleanup_room_terminal_state(...)`
- commit the room completion
- settle betting
- apply trust
- broadcast `BATTLE_COMPLETE`

What no longer happens in `full_authority`:

- no call to `TacticalBattleSimulationEngine(...).run()`
- no runtime fallback to the legacy simulator inside the same room execution
- no `dual_run_compare` execution

## 7. Failure Policy
Allowed to fail without aborting room completion:

- best-effort logging after the room completion commit
- post-commit betting settlement failure
- post-commit trust application failure
- post-commit broadcast failure, if the current room flow already treats it as non-authoritative

Must abort room completion in `full_authority`:

- missing or invalid prepared manifest / missing `initial_state`
- Combat V2 runtime failure
- Combat V2 completed persistence failure
- Combat V2 projection failure
- failure to write the projected `BattleResult`
- failure to finalize room terminal cleanup and commit

Policy:

- In `full_authority`, there is no in-request runtime fallback to `TacticalBattleSimulationEngine`.
- If Combat V2 fails before the room-facing commit, `_simulate_and_persist(room_id)` must raise and leave the room incomplete rather than silently inventing a room result.
- The authoritative room-facing result must be all-or-nothing: either Combat V2 completed result plus projected `BattleResult` commits successfully, or the room does not complete.

Operational rollback path:

- Switch `COMBAT_V2_AUTHORITY_MODE` away from `full_authority`
- Keep all Combat V2 persisted data intact for diagnosis
- Let subsequent rooms execute under `authority_with_legacy_fallback`, `prepare_only`, or `disabled`

## 8. Kill Switch / Rollback Plan
Rollback must be config-only and non-destructive:

- Primary rollback: set `COMBAT_V2_AUTHORITY_MODE=authority_with_legacy_fallback`
- Secondary rollback: set `COMBAT_V2_AUTHORITY_MODE=prepare_only`
- Emergency rollback: set `COMBAT_V2_AUTHORITY_MODE=disabled`

Safety controls that should remain active during rollout:

- `COMBAT_V2_ROOM_ALLOWLIST`
- `COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=true`

No rollback step should require:

- schema changes
- deleting Combat V2 rows
- deleting `BattleResult` rows
- removing legacy code

## 9. Testing Plan
Before enabling `full_authority`, add tests for:

- mode resolver accepts `full_authority` only when allowlist rules permit it
- `_simulate_and_persist(room_id)` in `full_authority` prepares Combat V2 state in the existing prepare location
- `_simulate_and_persist(room_id)` in `full_authority` does not call `TacticalBattleSimulationEngine(...).run()`
- projected `BattleResult` written in `full_authority` matches the expected legacy-compatible shape
- `get_result()` response shape remains unchanged on `full_authority` success
- rewards, recap, cleanup, betting settlement, trust application, and `BATTLE_COMPLETE` still execute on `full_authority` success
- Combat V2 prepare failure aborts the room instead of silently completing
- Combat V2 runtime failure aborts the room instead of silently completing
- Combat V2 persistence failure aborts the room instead of silently completing
- projection failure aborts the room instead of silently completing
- failed `full_authority` room does not write a fake `BattleResult`
- failed `full_authority` room does not clear rosters or orders as if it had completed

After enabling `full_authority` for allowlisted traffic, verify operationally:

- zero legacy runtime execution for allowlisted full-authority rooms
- stable `BattleResult` compatibility rows
- acceptable room failure rate
- acceptable replay-manifest completion rate
- rollback by mode change works immediately for new rooms

## 10. Minimal Implementation Slice
The smallest safe first implementation slice for `full_authority` is:

1. Extend `Server/app/services/combat_v2/authority_mode.py` to recognize `full_authority`.
2. Update `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)` so `full_authority` reuses the existing authoritative Combat V2 seam already used by `authority_with_legacy_fallback`.
3. In that new branch, remove only the runtime fallback to the legacy simulator.
4. Keep all post-projection compatibility writes and post-commit room flow unchanged.
5. Add focused tests proving:
   - legacy runtime is not executed
   - projected `BattleResult` is still written
   - room success path still performs recap, rewards, cleanup, betting, trust, and broadcasts
   - authoritative pre-commit failures abort instead of silently succeeding

## 11. Final Recommendation
What file should be changed first:

- `Server/app/services/combat_v2/authority_mode.py`

What should remain untouched:

- `Server/app/services/tactical_battle_simulation.py`
- `Server/app/routers/battle_room.py::get_result(...)`
- client code
- replay endpoints
- `BattleResult` model shape
- downstream services that still read `BattleResult`

Success criteria before enabling `full_authority` for any real room traffic:

- allowlisted `full_authority` rooms never execute `TacticalBattleSimulationEngine.run()`
- projected `BattleResult` remains compatible with `get_result()` and downstream readers
- authoritative success still completes rewards, recap, cleanup, trust, betting, and broadcasts
- authoritative pre-commit failures abort cleanly and never produce a fake room success
- the operational rollback to `authority_with_legacy_fallback` is verified and documented
