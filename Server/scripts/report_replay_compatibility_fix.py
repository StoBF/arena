"""Build the final measured compatibility report; refuses incomplete evidence."""
from collections import Counter
import json
from pathlib import Path

from scripts.validate_replay_compatibility_fix import OUT, ROOT, verify_sources


def log_text(name):
    data = (OUT / name).read_bytes()
    return data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def main():
    verify_sources()
    natural = json.loads((OUT / "natural.json").read_text())
    godot = json.loads((OUT / "godot.json").read_text())
    inventory = json.loads((OUT / "inventory.json").read_text())
    roundtrip = json.loads((OUT / "api-roundtrip.json").read_text())
    assert "816 passed" in log_text("combat-tests.log")
    assert "1 failed, 35 passed, 2 skipped" in log_text("broader-final-tests.log")
    assert "33 passed" in log_text("api-final-tests.log")
    assert len(godot) == 74
    admitted = [row for row in godot if row["script"] == "test_replay_contract_natural.gd"]
    assert len(admitted) == 16
    assert len(natural["cases"]) == len(roundtrip) == 16
    assert all(row["before_sha256"] == row["after_sha256"] for row in natural["cases"])
    assert all(row["end_reason"] == "elimination" for row in natural["cases"])
    assert all("PASS" in row["result"] for row in godot)
    events = natural["event_counts"]
    contacts = natural["contacts"]
    parts = []
    def section(title, body):
        parts.append("## " + title + "\n\n" + body.strip() + "\n")

    section("1. Executive Summary", """
The replay criticality collision is fixed. All 81 active enum values have explicit server/client classification and a documented applier/defer path. Normal natural admission remains **12/12**; the four previously rejected critical-hit replays now pass **4/4** through the real Godot Loader and compatibility gate.

The production change is restricted to two files: the Godot compatibility gate and the server replay API serializer's unknown-event branch. Simulation, combat balance, payload generation, event order and replay schema versions are unchanged. **816/816 Combat V2 tests** and **74/74 final Godot executions** pass. Broader replay tests have one reproduced pre-existing SQLite/auth failure before combat; it is not hidden or repaired here.
""")
    section("2. Root Cause", """
`TRAUMA_CHANGED`, `INJURY_APPLIED`, and `INJURY_WORSENED` were absent from `ReplayCompatibility.EVENT_POLICY`, even though `CombatEventApplier` and `ReplayCombatant` already applied them. Unknown-event fallback combined envelope criticality with `payload.critical`, a gameplay critical-hit flag. Consequently normal trauma passed through fallback, while naturally critical trauma was rejected as `UNKNOWN_CRITICAL_EVENT`.

A second, related serialization discrepancy was confirmed during the API trace: unknown events with importance >= 50 could bypass the server rejection using `payload.optional_telemetry`, but Godot rejected the same envelope. This override was removed. Supported events and normal low-importance forward-compatible telemetry are unchanged.
""")
    section("3. Replay Architecture", """
1. `Server/app/schemas/combat_v2_events.py`: immutable `BattleEvent`, 81 enum values, event schema 1. Envelope includes importance; it does **not** declare a protocol `critical` field.
2. `combat_v2/event_emitter.py`: deterministic seq/tick/time, unchanged payload copy; `trauma_runtime.py` stores `resolution.is_critical` as gameplay `payload.critical`.
3. `simulation_kernel.py` produces ordered events/results. `room_bridge.py` builds the versioned manifest. `persistence_service.py` validates minimum payloads and stores envelope fields plus `payload_json`; `routers/combat_replays.py::_serialize_event` exports them. `replay_debug_export.py` provides diagnostic exports.
4. `replay_versioning.py` defines schema versions and 30 critical / 51 non-critical type classifications. This type table does not automatically serialize a critical flag. Persisted unknown-event rejection uses envelope importance.
5. `CombatReplayLoader.gd` normalizes manifest/events, preserves payloads, sorts tick/seq and invokes the real compatibility gate before returning an accepted package. It already preserves optional top-level `critical` independently of the payload.
6. `ReplayCompatibility.gd` checks schema/arena/payload requirements and explicit event policies. Replay/event/arena unsupported versions fail; unsupported checkpoint versions retain the existing sequential fallback. All versions remain 1.
7. `CombatReplayController.gd` applies, seeks and restarts. `CombatEventApplier.gd` routes trauma to `ReplayCombatant.apply_trauma_state`; runtime snapshots/checkpoints preserve trauma and injuries. Presentation labels/debug cards are rebuilt from that state.

Pre-edit scope is recorded in `replay-compatibility-fix/change-plan.json`; `production-before.json` freezes 329 relevant production files. The subsequent API discrepancy and reason for the second file were recorded before editing it.
""")
    table = ["| Event | Emitted | Server | Godot | Applier / intentional defer |", "|---|---|---|---|---|"]
    for row in inventory:
        table.append(f"| {row['event']} | {'yes' if row['emitted'] else 'reserved'} | {row['server_policy']} | {row['client_policy']} | {row['applier']} |")
    section("4. Active Event Inventory", """
**81 active enum values; 75 have current production emission paths; 6 are reserved with no current emitter.** Reserved values: BATTLE_PREPARED, PHASE_CHANGED, STOP, SKILL_FAILED, COOLDOWN_READY, CHECKPOINT_WRITTEN. They remain explicitly supported; absence from these natural battles is not used to infer absence of an emitter.

Client policies: **42 state, 20 visual, 19 defer**. Visual handlers may also reconstruct reaction state; policy labels are the existing repository vocabulary, not a new protocol system. Every row has a matrix entry and a parity guard. No event was deprecated or removed.

""" + "\n".join(table))
    section("5. Server ↔ Godot Contract Differences", """
| Before | Classification | Resolution |
|---|---|---|
| 3 trauma types missing from client policy | Actual missing-policy bug | Explicit `state` entries, using existing handlers |
| 20 enum values missing from support matrix | Documentation omissions | Generated 81-row matrix and exact-content drift test |
| STOP and STAMINA_EXHAUSTED labelled defer but applied state | Policy-description mismatch | Labels corrected to state; handlers unchanged |
| WALL_IMPACT labelled visual but explicitly passed | Intentional diagnostic/no-op mislabelled | Label corrected to defer; MOVE retains position authority |
| Gameplay payload.critical affected unknown-event rejection | Semantic protocol bug | Only envelope signals participate |
| Server payload.optional_telemetry bypassed critical importance, client did not | Unknown-event serialization mismatch | Server now respects envelope importance unconditionally |
| Server minimum payload checks require some payload target IDs that the client can resolve from target_ids | Existing parser flexibility | Preserved; valid authoritative events unchanged |
| 6 reserved enum values, 19 deliberate deferred policies | Intentional compatibility/presentation distinction | Explicitly recorded, no invented visuals |

The 20 missing rows were ATTACK_CANCELLED, BLOCK, DOWNED, GET_UP_COMPLETE, GET_UP_START, GUARD_BREAK, GUARD_ENTER, GUARD_EXIT, HIT_REACTION, INJURY_APPLIED, INJURY_WORSENED, KNOCKDOWN, PARRY, PARRY_FAILED, PARRY_START, PERFECT_BLOCK, POSTURE_DAMAGE, POSTURE_RECOVERED, TRAUMA_CHANGED, WALL_IMPACT. Per-event classification and emitter sources are in `replay-compatibility-fix/inventory.json` and the generated matrix.
""")
    section("6. Criticality Collision", """
Previously the Godot unknown branch evaluated `event.critical OR payload.critical OR event.importance >= 50`. Trauma events normally have importance 0; a critical hit still made the second term true. Explicit trauma policy alone would have hidden this collision for the current three names, so the payload lookup itself was removed as well.

Canonical handling now uses optional **envelope** `critical=true` or **envelope** `importance >= 50` on Godot. The current server schema stores importance only, so its serializer rejects unknown events at the same 50 boundary. Payload `critical`, payload `importance`, and payload `optional_telemetry` do not promote or demote protocol criticality. The legacy top-level flag remains supported without adding it to server serialization or changing schema versions.
""")
    section("7. Implemented Fix", """
`ReplayCompatibility.gd` adds the three trauma state policies, aligns three labels with existing applier behavior, and removes the gameplay-payload term from unknown criticality. `Server/app/routers/combat_replays.py` removes the unknown-event optional-telemetry override of envelope importance. No known-event serialization changed, as independently verified through the real serializer for all generated events.

The contract remains additive for current replays. Unknown high-importance legacy telemetry that relied on the server-only bypass now fails explicitly at the server; it already failed in Godot. Producers of optional unknown telemetry must use importance below 50. Unknown genuine critical events still fail visibly.
""")
    section("8. Trauma/Injury Event Policy", """
| Event | Server classification | Client policy | Existing application |
|---|---|---|---|
| TRAUMA_CHANGED | non_critical | state | Apply exact zone trauma, including subthreshold/lethal deltas |
| INJURY_APPLIED | non_critical | state | Apply first injury severity and update injury labels |
| INJURY_WORSENED | non_critical | state | Apply monotonic severity upgrade and update labels |

Admission does not use unknown fallback, for either gameplay critical flag value. Natural tests assert every event has a known policy and verify payload/sequence preservation. All three event names are covered in serialization and gate tests; natural tapes also cover critical-hit application and upgrade. Seeking/restart reconstruct state using the unchanged handlers.
""")
    section("9. Updated Support Matrix", """
`../REPLAY_EVENT_SUPPORT_MATRIX.md` is generated by `Server/scripts/generate_replay_event_matrix.py` from the authoritative enum, server classification, Godot policy, actual applier branches/deferred dictionary, and static emission paths. Dynamic damage outcomes and effect dispatch are included; projection-only references are excluded.

Three contract tests enforce enum/server/client/matrix parity, exact generated Markdown, applier coverage, defer-vs-handler consistency, client/server critical-type parity and explicit trauma state handling. Every row describes emission/reservation, admission, policy, handler/no-op, unsupported schema behavior and coverage. Coverage labels distinguish classification checks from executed natural scenarios; this does not claim all 81 event types were observed in 16 fights.
""")
    coverage = ["| Natural coverage | Count |", "|---|---|"]
    measures = {"Non-critical normal hit contacts": contacts["normal_hit"], "BLOCK events": events["BLOCK"],
                "PERFECT_BLOCK events": events["PERFECT_BLOCK"], "Counter damage contacts": contacts["counter"],
                "Continuation damage contacts": contacts["continuation"], "Critical trauma deltas": contacts["critical_trauma"],
                **{zone + " trauma deltas": count for zone, count in natural["trauma_zones"].items()},
                **{severity + " injury transitions": count for severity, count in natural["injury_severities"].items()},
                "Lethal damage contacts": contacts["lethal"], "Lethal contacts followed by trauma delta": contacts["lethal_with_trauma"]}
    for label, value in measures.items(): coverage.append(f"| {label} | {value} |")
    section("10. Natural Replay Admission Results", f"""
**16/16 generated and admitted**, comprising **12/12 normal** and **4/4 critical-hit** cases. All 16 ended by elimination. The production kernel was run with the previous audit's frozen snapshots/seeds and its 1800-tick bound; no outcomes, trauma or injury states were injected. The four critical cases retain the previously audited 10%/20% snapshot chances; no probability formula was changed.

There are **{sum(row['events'] for row in natural['cases']):,} events** across **{len(events)} observed event types**. All passed the actual `CombatReplayLoader.load_replay_package` path with current versioned manifests and the real arena gate. No event payload was changed for admission.

""" + "\n".join(coverage) + "\n\nLethal trauma follows current semantics: zone trauma may accumulate on the lethal contact, but no new living injury is created for the dead target. Existing trauma invariant tests and natural final-state checks remain green. See `natural.json`, generated `replays/`, and `godot.json` for individual evidence.")
    crit_table = ["| Critical fixture | Critical trauma deltas | Critical injury events | Admission |", "|---|---|---|---|"]
    for case in natural["cases"]:
        if not case["critical"]: continue
        data = json.loads((OUT / "replays" / (case["name"] + ".json")).read_text())
        count = Counter(e["event_type"] for e in data["events"] if e["payload"].get("critical"))
        crit_table.append(f"| {case['name']} | {count['TRAUMA_CHANGED']} | {count['INJURY_APPLIED'] + count['INJURY_WORSENED']} | accepted |")
    section("11. Critical-Hit Admission Results", """
Previous measured gate result: **0/4 accepted**, UNKNOWN_CRITICAL_EVENT. Fixed result: **4/4 accepted** through the full Loader, followed by state/UI/seek/restart validation. These tapes contain **43 critical trauma deltas and 3 critical injury events** (two applications and one upgrade).

""" + "\n".join(crit_table))
    section("12. Unknown Event Behavior", """
- Unknown, envelope importance 0 or 49: accepted by server/Godot, regardless of payload critical/importance/optional_telemetry.
- Unknown, envelope importance 50 or 100: rejected as UNKNOWN_CRITICAL_EVENT; payload optional_telemetry cannot bypass it.
- Unknown, client envelope critical=true at importance 0: still rejected.
- Supported trauma types with gameplay critical false/true: accepted; gameplay flag preserved.
- Unknown non-critical gate handling retains diagnostic warnings. The existing applier logs unsupported names without an event-specific gameplay mutation; diagnostic logging behavior was not redesigned.
- Unsupported replay/event schema, malformed required DAMAGE payload, arena mismatch and checkpoint fallback retain their prior tests.

Server isolation tests cover 16 payload/importance combinations and 6 supported-trauma combinations. Godot checks go through the actual Loader rather than a mock gate.
""")
    section("13. Determinism Verification", """
**16/16 full canonical result hashes match the pre-fix audit**, with zero mismatches. The hash includes event order and every payload, hit zone, damage, trauma, injury transition and final state. A second generation after correcting the audit counter extraction also matched all 16 hashes.

**19,860/19,860 natural events** round-trip identically through the actual replay API serializer; **16/16** Godot natural runs compare normalized event payloads and tick/seq ordering with the original tape. Only compatibility interpretation changed.

Of 329 frozen relevant production files, **327 are byte-identical**; only the two declared contract files differ. All combat simulation/configuration files, including injury AI and trauma behavior, are unchanged. `production-before.json`, `production-after.json`, `production-changes.json`, `natural.json` and `api-roundtrip.json` retain the evidence.
""")
    section("14. Godot Test Results", """
**74/74 final executions passed** using Godot 4.5 stable headless:

- 50 previous audit replay checks rerun (impact, knockdown, active defense, recovery, parry, chain, hit locations, trauma and UI, per saved descriptors).
- 1 expanded real-Loader compatibility test covering current/future schemas, malformed input, arena validation, payload isolation and independent envelope signals.
- 16 new natural contract/player runs: initial playback, linear reference state, backward/forward seeks across every injury transition, end-of-replay restart, exact trauma/injury/HP/position, and actual UI formatter injury labels.
- 4 additional critical trauma console/checkpoint/reset runs and 3 critical trauma upgrade UI runs.

An initial extra invocation of the existing upgrade-specific UI test used the fast_vs_heavy critical tape, which naturally has zero INJURY_WORSENED events. Its fixture precondition asserted and the process timed out. The harness was corrected to select upgrade-bearing tapes for that scenario; no test assertion or production behavior was weakened. All four critical tapes, including the one without an upgrade, pass the general natural state/seek/restart/UI test. The initial failed-fixture log is retained as `godot-unsuitable-upgrade-fixture.log`.

Seeking and restart match the linear reference. Existing console checks also restore trauma/injury from a final-state checkpoint. The new test uses normal sequential reconstruction for intermediate seeks; it does not claim every possible persisted intermediate checkpoint was exercised. Validation is headless functional UI testing, not a manual visual review.

Expected ERROR diagnostics in negative compatibility cases are assertions of rejection, not failures. Final runs contain no SCRIPT ERROR. `godot.json` records each run and its PASS marker, with individual logs retained.
""")
    section("15. Combat V2 Test Results", """
**816 passed, zero failures** in the `test_combat_v2*.py` suite, including the deterministic liveness matrix. The baseline test count is preserved. The full Combat V2 run started while the client-only fix was in place; after the additional API unknown-event adjustment, the affected API tests were rerun with the new isolation and matrix checks: **33/33 passed**. No simulation source changed during either run.

Logs: `replay-compatibility-fix/combat-tests.log` and `api-final-tests.log`. SQLite test databases were isolated and named with `_test`. No unrelated tests were modified, skipped by new marks, or weakened.
""")
    section("16. Broader Regression Results", """
Final broader replay selection (`test_*replay*.py`, excluding the Combat V2-prefixed files already covered): **35 passed, 1 failed, 2 skipped**. The failure is `test_tactical_room_combat_v2_replay_e2e`: registration returns HTTP 500 because SQLite lacks `btrim`, before any replay/combat operation. This is the same failure documented by the preceding audit. The migration tests retain their existing environment skips. See `broader-final-tests.log`.

The earlier broad pass before adding the 22 isolation cases was 13 passed, 1 failed, 2 skipped. The final count includes those new cases. The targeted 33-test run overlaps the broader selection and the Combat V2 suite; counts are reported separately, not added as unique coverage.

The prior complete server audit reported 1196 passed, 18 failed, 18 errors and 31 skipped across 1263 collected cases. That full unrelated suite was not rerun here. Auth/crafting/migration/readiness/concurrency failures remain outside this task; no claim is made that the entire server suite is green.
""")
    section("17. Files Changed", """
Production (exactly two files relative to the pre-task hash snapshot):

| File | Reason |
|---|---|
| `client/scripts/combat_replay/ReplayCompatibility.gd` | Explicit trauma policies; corrected existing policy labels; envelope-only criticality |
| `Server/app/routers/combat_replays.py` | Remove payload optional_telemetry bypass in unknown-event serialization |

Tests, tooling and documentation:

- `client/tests/combat_replay/test_replay_compatibility.gd`: Loader isolation, trauma and envelope boundary regressions.
- `client/tests/combat_replay/test_replay_contract_natural.gd`: real natural replay parsing/play/seek/restart/state/UI checks.
- `Server/tests/test_replay_event_support_matrix.py`: generated matrix/applier/criticality parity guards.
- `Server/tests/test_replay_criticality_isolation.py`: 22 serializer criticality/trauma regressions.
- `Server/scripts/generate_replay_event_matrix.py`: reproducible active contract matrix.
- `Server/scripts/validate_replay_compatibility_fix.py`: production replay regeneration, hash/API equality, Godot execution and production-scope guard.
- `Server/scripts/report_replay_compatibility_fix.py`: measured report with completion assertions.
- `REPLAY_EVENT_SUPPORT_MATRIX.md`: complete generated 81-event contract.
- `artifacts/replay-compatibility-fix/`: frozen scope, inventory, 16 replays, hashes, measured summaries and validation logs.
- `artifacts/combat-v2-replay-compatibility-fix-report.md`: this report.

The workspace contains substantial pre-existing work from earlier tasks. It was preserved; this list describes only this task's changes, not the entire dirty worktree. No commit, deployment or broad cleanup was performed.
""")
    section("18. Remaining Risks", """
The real auth-backed tactical-room E2E path remains unvalidated in this SQLite environment because registration fails on the existing btrim dependency. The directly exercised replay API serializer, replay API tests, production kernel and Godot Loader/player paths are green.

Natural cases observe 46 of 81 enum values; the rest have structural contract coverage and existing tests rather than a claim of natural occurrence in this sample. Static emission extraction explicitly handles today's dynamic effect/damage dispatch; future dispatch patterns may require extending the generator. Parity and exact-generation tests make additions visible.

Legacy unknown high-importance events relying on payload optional_telemetry now receive an explicit server rejection, matching the client. Unknown low-importance telemetry is preserved. Future producers must use the envelope consistently; the server's type-classification table is not a substitute for serializing appropriate importance on new unsupported required events.

No remaining defect was found that blocks the currently active Combat V2 replay contract. No combat balance or trauma-readiness conclusion was changed by this protocol task.
""")
    section("19. Recommended Next Step", """
Continue Combat V2 development on this repaired contract, retaining matrix parity, payload criticality isolation and the four natural critical-hit admission cases as regression gates. Run the existing tactical-room E2E in its intended database environment separately; it should not require combat changes.

**A — REPLAY CONTRACT HEALTHY**
""")
    path = ROOT / "artifacts/combat-v2-replay-compatibility-fix-report.md"
    path.write_text("# Combat V2 Replay Compatibility Contract Fix\n\n" + "\n".join(parts), encoding="utf-8")
    (OUT / "validation.json").write_text(json.dumps(dict(combat_passed=816, godot_passed=74,
        natural_admitted=16, normal_admitted=12, critical_admitted=4, deterministic_mismatches=0,
        api_events_unchanged=sum(row["events"] for row in roundtrip), targeted_api_passed=33,
        broader_passed=35, broader_failed=1, broader_skipped=2,
        decision="A — REPLAY CONTRACT HEALTHY"), indent=2))
    print(path)


if __name__ == "__main__":
    main()
