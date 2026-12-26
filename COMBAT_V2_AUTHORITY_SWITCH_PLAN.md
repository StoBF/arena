# COMBAT V2 AUTHORITY SWITCH PLAN

## 1. Objective
In this project, "authority switch" means moving the authoritative room battle execution path from `Server/app/services/tactical_battle_simulation.py::TacticalBattleSimulationEngine` to the Combat V2 stack while keeping the existing room lifecycle, result endpoint, rewards, recap, betting, trust, and broadcast contracts stable.

This phase does not switch live room authority yet. It does not remove the legacy simulator, does not change `Server/app/routers/battle_room.py::get_result()`, does not change client payloads, and does not add new combat mechanics. The goal is to define the rollout path and prepare the smallest infrastructure needed to introduce Combat V2 in controlled stages.

## 2. Current Battle Flow
The current room flow is centered in `Server/app/routers/battle_room.py`.

Room creation and planning entry:
- `create_room()` creates `BattleRoom(status=waiting)` in `Server/app/database/models/battle_room.py`.
- `join_room()` fills team B and may call `_try_enter_planning(room)`.
- `set_team_heroes()` may also call `_try_enter_planning(room)` after roster updates.
- `_try_enter_planning(room)` transitions `waiting -> planning`, sets `planning_ends_at`, and returns whether planning started.
- `join_room()` creates a betting market through `Server/app/services/betting_service.py::BettingService.create_market(...)` and emits planning sync through `Server/app/services/tactical_room_realtime.py`.

Planning timer and auto-start:
- `schedule_planning_deadline(room_id)` schedules `_planning_deadline_task(room_id)`.
- `_planning_deadline_task(room_id)` checks readiness at deadline.
- If both teams are ready and rosters are full, `_planning_deadline_task()` calls `_simulate_and_persist(room_id)`.
- If planning expires without a valid ready state, `_planning_deadline_task()` calls `Server/app/services/tactical_room_cleanup.py::cleanup_room_terminal_state(...)`, commits cancellation, and broadcasts `ROOM_CANCELLED`.

Manual ready path:
- `mark_ready(room_id, ...)` records ready state.
- When both teams are ready and rosters are full, `mark_ready()` starts `asyncio.create_task(_simulate_and_persist(room_id))`.

Current authoritative simulation path:
- `_simulate_and_persist(room_id)` opens a dedicated `AsyncSessionLocal()` session.
- It validates room existence, team presence, roster completeness, and current `BattleRoom.status`.
- It atomically transitions `planning -> simulating` with a guarded `update(BattleRoom)` write and commits.
- It locks the betting market through `BettingService.get_market_by_match(...)` and `BettingService.lock_market(...)`.
- It performs Combat V2 shadow preparation through `Server/app/services/combat_v2/room_bridge.py::CombatV2RoomBridge.prepare_room_battle(room_id)` inside a best-effort `try/except`.
- It broadcasts `SIMULATION_STARTED` through `Server/app/services/tactical_room_realtime.py::broadcast_room(...)`.
- It loads hero orders from `Server/app/database/models/battle_room.py::HeroOrder`.
- It builds legacy `CombatEntity` teams using `_load_combat_hero(...)`.
- It normalizes directives with `Server/app/domain/tactical_planning.py::normalize_ally_directive(...)`.
- It runs the current authoritative engine with `TacticalBattleSimulationEngine(team_a, team_b, room_id=room_id).run()`.

BattleResult creation and post-processing:
- `_simulate_and_persist()` reads `winner_team` and `rounds` from the legacy `sim_result`.
- It distributes rewards through `Server/app/services/reward_distributor.py::RewardDistributor.distribute_pvp(...)`.
- It builds recap input maps such as `hero_names`, `hero_team`, and `planning_governance`.
- It creates `tactical_recap` through `Server/app/domain/tactical_recap.py::build_tactical_recap(...)`.
- It writes `Server/app/database/models/battle_room.py::BattleResult(...)` with `winner_team`, `battle_log`, `tactical_recap`, and `rewards`.
- It finalizes the room through `cleanup_room_terminal_state(..., final_status=completed, reason="simulation_completed")`.
- It commits the completed room and `BattleResult`.
- After commit, it settles betting through `BettingService.settle_market(...)`.
- After commit, it applies trust through `Server/app/services/hero_pair_trust.py::apply_trust_after_pvp_battle(...)`.
- It broadcasts `BATTLE_COMPLETE` through `broadcast_room(...)`.

Result retrieval:
- `get_result(room_id, ...)` serves the room-facing result contract from `BattleResult` and `BattleRoom`.
- `get_result()` currently returns `winner_team`, `battle_log`, `tactical_recap`, `rewards`, room status, viewer team/outcome, and user-id context.

Cleanup and terminal paths:
- `cleanup_room_terminal_state(...)` clears hero rosters, ready arrays, planning deadline, and `HeroOrder` rows, and stamps `finished_at` when appropriate.
- `cancel_room(...)` and `leave_room(...)` also rely on `cleanup_room_terminal_state(...)` for terminal cleanup.
- `cleanup_stale_tactical_rooms(...)` cancels old `planning` and `simulating` rooms on startup through the same cleanup service.

Exact files currently involved:
- `Server/app/routers/battle_room.py`
- `Server/app/database/models/battle_room.py`
- `Server/app/services/tactical_battle_simulation.py`
- `Server/app/domain/tactical_planning.py`
- `Server/app/domain/tactical_recap.py`
- `Server/app/services/reward_distributor.py`
- `Server/app/services/betting_service.py`
- `Server/app/services/hero_pair_trust.py`
- `Server/app/services/tactical_room_cleanup.py`
- `Server/app/services/tactical_room_realtime.py`
- `Server/app/services/combat_v2/room_bridge.py`

## 3. Combat V2 Current Capabilities
Combat V2 already has the pieces needed to prepare and persist an authoritative battle model independently of the legacy simulator:

- `Server/app/services/combat_v2/snapshot_builder.py::CombatSnapshotBuilder.build_room_battle_snapshot(room_id)` builds deterministic `InitialBattleState`.
- `Server/app/services/combat_v2/room_bridge.py::CombatV2RoomBridge.prepare_room_battle(room_id)` persists prepared battle rows, participant snapshots, and a prepared replay manifest.
- `Server/app/services/combat_v2/simulation_kernel.py::CombatV2SimulationKernel.run_battle(...)` executes the deterministic runtime kernel.
- `Server/app/services/combat_v2/simulation_persistence.py::CombatV2SimulationPersistenceService.run_and_persist(initial_state)` runs the kernel, writes events, writes checkpoints, updates the main battle row, and updates the replay manifest to completed.
- `Server/app/database/models/combat_v2.py` persists authoritative prepared/completed battle state, event streams, checkpoints, and replay manifests.
- `Server/app/schemas/combat_v2_events.py` and `Server/app/schemas/combat_v2_replay.py` define the immutable event and replay contracts.
- Phase 4A tests already validate rich event payload persistence, checkpoint content, manifest completion, deterministic completed persistence output, and lifecycle guards.

What Combat V2 can already replace:
- The raw combat execution step currently handled by `TacticalBattleSimulationEngine(...).run()`.
- The internal authoritative persistence layer for events, checkpoints, and replay manifests.
- The battle-start snapshot preparation currently being done in shadow mode.

What Combat V2 cannot replace yet:
- `BattleResult` creation in `Server/app/routers/battle_room.py`.
- `build_tactical_recap(...)` input production in legacy format.
- The existing reward/trust/betting integration contract as consumed by room flow.
- The room-facing completion broadcast payloads and `GET /battle/room/{id}/result` contract.
- Rollout-mode selection, dual-run comparison, and legacy fallback control.

## 4. Gaps Before Full Authority
Technical blockers:
- `Server/app/routers/battle_room.py::_simulate_and_persist()` still has a single hard-coded authoritative execution path through `TacticalBattleSimulationEngine`.
- No dedicated authority-mode resolver exists in `Server/app/core/config.py` or a Combat V2 room-execution service.
- No projection adapter exists to convert `CompletedBattlePersistenceResult` into the legacy `BattleResult` shape and recap inputs.
- No dual-run comparison layer exists to compare legacy and Combat V2 winners, counts, and projected outputs.
- No authority-mode fallback wrapper exists around `CombatV2SimulationPersistenceService.run_and_persist(...)`.
- `Server/app/services/combat_v2/snapshot_builder.py` still stamps `sim_version="combat_v2_phase1"`, which is no longer accurate enough for an authority rollout.
- The retry story for room-level duplicate prepared battles is not defined beyond the existing `battle_uuid` uniqueness guard.

Contract blockers:
- `Server/app/database/models/battle_room.py::BattleResult` remains the backing model for `GET /battle/room/{id}/result`.
- `Server/app/domain/tactical_recap.py::build_tactical_recap(...)` expects legacy-style `battle_log` entries and still contains note-based heuristics over that structure.
- `Server/app/services/tactical_market_profile_service.py` reads `BattleResult.tactical_recap` and `BattleResult.battle_log`.
- `Server/app/services/hero_tactical_biography_service.py` also reads `BattleResult.tactical_recap` and `BattleResult.battle_log`.
- `Server/app/services/hero_pair_trust.py::apply_trust_after_pvp_battle(...)` currently expects `rounds_fought`, not Combat V2 tick-based summary data.
- Current room-completion broadcasts expose legacy result fields only.

Migration blockers:
- The legacy `BattleResult` table and endpoint contract are still the user-facing source of truth.
- No coexistence contract exists yet for "Combat V2 authoritative data plus legacy projection row" as an intentional steady state.
- No explicit version bump plan exists for the Combat V2 runtime identifier currently persisted as `combat_v2_phase1`.
- No migration plan exists yet for downstream services to consume replay/manifest data directly instead of `BattleResult`.

Operational blockers:
- No rollout flag, allowlist, or kill switch exists.
- No structured comparison logging exists for legacy vs Combat V2 outcomes.
- No metrics or alert thresholds exist for fallback rate, projection failures, or persistence failures.
- No production runbook exists for backing out from authority mode to legacy-only mode.
- No explicit Postgres-backed rollout test gate exists for authority and dual-run modes.

## 5. Recommended Rollout Modes
`disabled`
- What executes: legacy room flow only. `CombatV2RoomBridge.prepare_room_battle(...)` is not called.
- What is persisted: only existing `BattleResult` and related legacy room data.
- Which result is user-facing: legacy `BattleResult`.
- What fallback exists: not applicable because Combat V2 does not run.

`prepare_only`
- What executes: current `_simulate_and_persist()` flow plus best-effort `CombatV2RoomBridge.prepare_room_battle(room_id)` after room status becomes `simulating`.
- What is persisted: prepared Combat V2 battle row, participant snapshots, prepared replay manifest, plus existing legacy `BattleResult`.
- Which result is user-facing: legacy `BattleResult`.
- What fallback exists: Combat V2 prepare failure is logged and ignored; legacy execution continues.

`dual_run_compare`
- What executes: `prepare_only` behavior plus `CombatV2SimulationPersistenceService.run_and_persist(manifest.initial_state)` in shadow after the legacy room result has been committed.
- What is persisted: full Combat V2 prepared/completed battle data plus the existing legacy `BattleResult`.
- Which result is user-facing: legacy `BattleResult`.
- What fallback exists: any Combat V2 simulation, persistence, or compare failure is log-only and does not affect the room result.

`authority_with_legacy_fallback`
- What executes: Combat V2 prepare, Combat V2 authoritative simulation and persistence, projection into legacy room-facing structures, then the normal reward/recap/broadcast/cleanup flow using projected data.
- What is persisted: full Combat V2 prepared/completed battle data plus a projected `BattleResult` row for compatibility.
- Which result is user-facing: projected Combat V2 result through the existing `BattleResult` and room completion payloads.
- What fallback exists: if Combat V2 simulation, persistence, or projection fails before the room completion commit, execute the current legacy simulator path and complete the room exactly as today.

`full_authority`
- What executes: Combat V2 authoritative simulation and projection only; the legacy simulator is not executed.
- What is persisted: full Combat V2 prepared/completed battle data plus a projected compatibility `BattleResult` row until downstream readers are migrated.
- Which result is user-facing: projected Combat V2 result.
- What fallback exists: operational rollback is done by switching the mode back to `authority_with_legacy_fallback`, `prepare_only`, or `disabled`; no runtime legacy execution occurs inside this mode.

Recommended order:
- Start with `prepare_only`.
- Add `dual_run_compare`.
- Burn in `authority_with_legacy_fallback`.
- Enable `full_authority` only after fallback mode is stable under production traffic.

## 6. Feature Flag Design
Add rollout settings to `Server/app/core/config.py::Settings`.

Global flags:
- `COMBAT_V2_AUTHORITY_MODE`: string enum with allowed values `disabled`, `prepare_only`, `dual_run_compare`, `authority_with_legacy_fallback`, `full_authority`. Safe default: `disabled`.
- `COMBAT_V2_ROOM_ALLOWLIST`: comma-separated room IDs or empty string. Safe default: empty, meaning no room-level override.
- `COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY`: boolean. Safe default: `true`.
- `COMBAT_V2_LOG_COMPARE_DETAILS`: boolean. Safe default: `false`.

Per-mode flags:
- `COMBAT_V2_PREPARE_ENABLED`: boolean. Safe default: `false`. Only honored in `prepare_only`, `dual_run_compare`, and authority modes.
- `COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED`: boolean. Safe default: `false`. Only honored in `dual_run_compare`.
- `COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY`: boolean. Safe default: `true`. Only honored in `dual_run_compare`.
- `COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY`: boolean. Safe default: `true`. Only honored in `authority_with_legacy_fallback`.
- `COMBAT_V2_FULL_AUTHORITY_DISABLE_LEGACY_EXECUTION`: boolean. Safe default: `false`. This prevents accidental full cutover before the code path is explicitly completed.

Resolution rule:
- Room flow should first resolve `COMBAT_V2_AUTHORITY_MODE`.
- Authority modes should then be gated by `COMBAT_V2_ROOM_ALLOWLIST` when `COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=true`.
- If the mode is invalid or allowlist gating rejects the room, the effective mode must be treated as `disabled`.

Logging expectations:
- Log the resolved effective mode for every `_simulate_and_persist(room_id)` run.
- In `dual_run_compare`, log whether Combat V2 completed, whether compare matched, and the mismatch fields when it did not.
- In authority modes, log whether fallback executed and why.
- Do not log full event payloads by default; keep `COMBAT_V2_LOG_COMPARE_DETAILS=false` unless debugging.

## 7. Result Projection Adapter
Combat V2 needs a dedicated compatibility adapter before it can own room authority. This should be a new service, for example `Server/app/services/combat_v2/result_projection.py`, and it should convert authoritative Combat V2 output into the legacy room-facing structures without turning those projections into a second source of truth.

Recommended input boundary:
- `BattleRoom` from `Server/app/database/models/battle_room.py`
- `InitialBattleState`
- `CompletedBattlePersistenceResult`
- room-level context already built in `battle_room.py`, such as `hero_names`, `hero_team`, normalized directives, and `planning_governance`

Recommended output boundary:
- `winner_team`
- `battle_log` in the legacy storage shape expected by `BattleResult`
- `rounds_done` or an explicit trust-compatible replacement value
- `tactical_markers`
- reward input payload for `RewardDistributor.distribute_pvp(...)`
- final broadcast payload data for `BATTLE_COMPLETE`

BattleResult-compatible data:
- Continue writing `Server/app/database/models/battle_room.py::BattleResult`.
- `winner_team` should come from `CompletedBattlePersistenceResult.simulation_result.winner_team`.
- `battle_log` should be a projected list of dicts stored only for compatibility. It should preserve deterministic order and include at least `seq`, `tick`, `event`, `actor`, `target`, `amount`, and a human-readable `note` field because current recap and downstream readers still inspect legacy log text.
- The projected `battle_log` must be explicitly marked as a projection layer in code comments and service naming. It must never be treated as authoritative state.

Recap inputs:
- Keep using `Server/app/domain/tactical_recap.py::build_tactical_recap(...)` initially.
- The adapter should provide a recap-ready `battle_log`, a `winner_team`, a deterministic `rounds_done` mapping, and optional `tactical_markers`.
- `hero_names`, `hero_team`, directives, and `planning_governance` should still be assembled from `BattleRoom` in `battle_room.py`; the adapter should not re-query or rebuild that room metadata.

Reward inputs:
- `RewardDistributor.distribute_pvp(...)` already needs `winner_team`, `team_a_ids`, and `team_b_ids`.
- Those should continue to come from `BattleRoom` plus the projected Combat V2 winner.
- If richer reward logic is needed later, it should read from Combat V2 events directly, not from the projected `battle_log`.

Room completion payloads:
- Keep the existing `BATTLE_COMPLETE` payload shape at first: `winner_team`, `room_status`, and `rewards`.
- The adapter should supply the projected winner and any additional compatibility fields needed by `battle_room.py`.
- Do not expose Combat V2-specific event/checkpoint payloads to the client in the first authority switch.

## 8. battle_room.py Integration Plan
Stage 1: keep prepare-only exactly where it is today.
- The current call to `CombatV2RoomBridge.prepare_room_battle(room_id)` inside `Server/app/routers/battle_room.py::_simulate_and_persist()` remains the prepare-only seam.
- Wrap that call in explicit mode resolution instead of unconditional best-effort execution.

Stage 2: make room flow mode-aware without changing authority.
- Add a small authority-mode resolver used by `_simulate_and_persist()`.
- Keep the legacy simulator as the only authoritative result source.
- Make `disabled` and `prepare_only` explicit code paths so rollout is no longer implicit.

Stage 3: add dual-run comparison after the legacy commit.
- In `dual_run_compare`, prepare Combat V2 state before the legacy simulator runs, exactly as today.
- Keep the current legacy `BattleResult`, cleanup, betting settle, trust apply, and `BATTLE_COMPLETE` broadcast path unchanged.
- After the legacy result has been committed, run `CombatV2SimulationPersistenceService.run_and_persist(manifest.initial_state)` in a best-effort shadow step using the prepared immutable snapshot.
- Compare legacy winner/result summary against Combat V2 winner/result summary and log the outcome.
- Do not let compare failure or mismatch change the room result.

Stage 4: insert authoritative Combat V2 execution at the current legacy engine seam.
- The current line `TacticalBattleSimulationEngine(...).run()` is the exact place to branch into Combat V2 authority.
- Prefer extracting the simulation branch into a dedicated room-execution service instead of growing `_simulate_and_persist()` further.
- In authority mode, run Combat V2 first, then project its result into the existing `BattleResult` and recap/reward inputs.

Stage 5: keep legacy fallback local and explicit.
- In `authority_with_legacy_fallback`, fallback should occur inside the same `_simulate_and_persist()` execution before the room completion commit.
- If Combat V2 simulation, persistence, or projection fails, log the failure, run the legacy simulator, and continue with the current room completion path.
- Do not mutate the existing cleanup, reward distribution, betting settlement, or broadcast contract during this stage.

Stage 6: only later consider full authority.
- `full_authority` should remove runtime legacy execution only after dual-run parity and fallback burn-in are proven.
- `get_result()` should still remain backed by a compatibility `BattleResult` row until downstream readers stop depending on it.

## 9. Failure and Rollback Strategy
If Combat V2 run fails:
- In `prepare_only` and `dual_run_compare`, log the exception and keep the legacy result flow unchanged.
- In `authority_with_legacy_fallback`, treat any Combat V2 simulation failure as a fallback trigger and run the legacy simulator before writing the room-facing `BattleResult`.

If persistence fails after simulation:
- Keep Combat V2 runtime writes inside transactional boundaries, as `CombatV2SimulationPersistenceService.run_and_persist(...)` already does.
- In `dual_run_compare`, log the failure and keep the legacy room result.
- In `authority_with_legacy_fallback`, treat persistence failure as a fallback trigger if no room-facing write has happened yet.
- Do not mark the room completed from Combat V2 if event/checkpoint/manifest persistence did not succeed.

If projection to old result structures fails:
- Treat projection failure as a separate fallback reason.
- In `authority_with_legacy_fallback`, run the legacy simulator and write the current `BattleResult` contract.
- Do not write a partial `BattleResult` row built from incomplete Combat V2 projection output.

Safe rollback to legacy authority:
- Rollback is operational, not destructive.
- Change `COMBAT_V2_AUTHORITY_MODE` back to `prepare_only` or `disabled`.
- Keep Combat V2 tables and prepared/completed rows intact for analysis.
- Do not remove the legacy simulator until `full_authority` has been stable long enough that rollback demand is effectively zero.

## 10. Observability Plan
Every room simulation run should emit structured logs with at least:
- `room_id`
- `battle_uuid`
- `mode`
- `winner`
- `tick_count`
- `event_count`
- `fallback_reason`
- `projection_success`
- `projection_failure`

Recommended additional fields:
- `snapshot_checksum`
- `seed_fingerprint`
- `legacy_winner`
- `combat_v2_winner`
- `compare_match`
- `compare_mismatch_fields`
- `room_status_before`
- `room_status_after`

Minimum log points:
- room entered `simulating`
- Combat V2 prepare started/succeeded/failed
- Combat V2 shadow run started/succeeded/failed
- legacy vs Combat V2 compare matched/mismatched
- projection succeeded/failed
- fallback triggered and completed
- room completed and broadcast sent

Comparison policy during rollout:
- In `dual_run_compare`, compare at least winner, total ticks, total event count, and projected `battle_log` length.
- Mismatches should be warning-level logs.
- Fallback activation in authority mode should be error-level logs.

## 11. Testing Plan
Before `prepare_only`:
- Add mode-resolution tests proving `disabled` skips Combat V2 prepare and `prepare_only` keeps the current shadow behavior.
- Keep existing tests that prove Combat V2 prepare happens after `BattleRoom.status` becomes `simulating`.
- Keep existing tests that prove Combat V2 prepare failure does not block legacy room completion.

Before `dual_run_compare`:
- Add router tests proving legacy `BattleResult` remains user-facing while Combat V2 completed persistence runs in shadow.
- Add tests proving compare mismatches are logged and do not fail the room.
- Add tests proving Combat V2 shadow persistence failure does not affect cleanup, betting, recap, rewards, or broadcasts.
- Run the compare-mode test suite against Postgres, not only SQLite, because authority rollout depends on real transaction and JSONB behavior.

Before `authority_with_legacy_fallback`:
- Add projection-adapter tests for `BattleResult` compatibility.
- Add router integration tests for Combat V2 authoritative success.
- Add router integration tests for fallback on Combat V2 simulation failure, persistence failure, and projection failure.
- Add parity tests for rewards, recap presence, result endpoint shape, betting settlement, and trust application.
- Add tests proving duplicate prepared/completed battle state does not silently produce two authoritative room outcomes.

Before `full_authority`:
- Add tests proving the legacy simulator is not executed in full-authority mode.
- Add tests proving projected `BattleResult` remains stable for `get_result()` and downstream readers.
- Add load/stability tests for long-running room traffic with rollback mode available.
- Require a production burn-in window of `authority_with_legacy_fallback` with acceptable fallback and mismatch rates before enabling this mode.

## 12. Concrete Implementation Order
1. Add explicit Combat V2 authority settings to `Server/app/core/config.py`.
2. Add a small mode-resolution helper for room flow.
3. Update `Server/app/routers/battle_room.py` so `disabled` and `prepare_only` are explicit branches with no authority change.
4. Correct the Combat V2 runtime version string so persisted authority-mode data reports the real runtime phase/version.
5. Add a comparison/orchestration service for dual-run shadow execution.
6. Add structured comparison logging.
7. Add the Combat V2 result projection adapter.
8. Introduce `authority_with_legacy_fallback` in the room execution path.
9. Prove parity and fallback behavior in integration tests.
10. Only then add `full_authority`.

## 13. First Implementation Slice
The smallest safe next slice is:

- Add `COMBAT_V2_AUTHORITY_MODE` and the minimal companion safety flags to `Server/app/core/config.py`.
- Add a tiny mode resolver, for example `Server/app/services/combat_v2/authority_mode.py`, with a strict enum and allowlist check.
- Update `Server/app/routers/battle_room.py::_simulate_and_persist()` so it resolves the effective mode and explicitly supports only `disabled` and `prepare_only`.
- Keep all user-facing behavior identical to today.
- Add tests that prove:
  - `disabled` skips `CombatV2RoomBridge.prepare_room_battle(...)`
  - `prepare_only` preserves the existing prepare-before-legacy ordering
  - legacy `BattleResult`, rewards, recap, cleanup, and broadcasts are unchanged

This slice is intentionally limited. It introduces the control plane first and avoids mixing authority logic, projection logic, and fallback logic into the same change.

## 14. Final Recommendation
What rollout mode should be implemented first:
- `prepare_only`

What file should be changed first:
- `Server/app/core/config.py`

What should remain untouched until later:
- `Server/app/services/tactical_battle_simulation.py`
- client code
- `Server/app/routers/battle_room.py::get_result()`
- downstream readers of `BattleResult` such as `Server/app/services/tactical_market_profile_service.py` and `Server/app/services/hero_tactical_biography_service.py`

What success criteria should be met before enabling Combat V2 authority for any real room flow:
- explicit mode/kill-switch control exists and defaults to non-authoritative behavior
- prepare-only mode is stable and covered by tests
- dual-run compare shows consistent winner and acceptable summary parity
- Combat V2 completed persistence is stable under room-triggered execution
- a `BattleResult` projection adapter exists and passes compatibility tests
- authority mode fallback to legacy is proven in automated tests
- structured logs make mismatches, fallback reasons, and projection failures easy to diagnose
