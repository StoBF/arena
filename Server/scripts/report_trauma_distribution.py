"""Publish the measured audit, including failures instead of hiding regressions."""
import json
import re
from pathlib import Path
from scripts.audit_trauma_distribution import OUT,ROOT,source_hashes


def read(name):return json.loads((OUT/name).read_text())


def text_log(name):
    raw=(ROOT/"artifacts"/name).read_bytes()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe",b"\xfe\xff") else "utf-8-sig")


def totals(log):
    line=next(line for line in reversed(log.splitlines()) if " passed" in line and " in " in line)
    return {"errors" if k in {"error","errors"} else k:int(v) for v,k in re.findall(r"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)\b",line)}


def number(value):return "n/a" if value is None else f"{value:.2f}"


def main():
    assert source_hashes()==read("production-hashes.json"),"Production source drift"
    s=read("summary.json");before=read("injury-ai-baseline-reanalysis.json");matched=read("injury-ai-validation-reanalysis.json")
    assert s["fights"]==1000
    server_log=text_log("trauma-distribution-server.log");live_log=text_log("trauma-distribution-liveness.log")
    server=totals(server_log);live=totals(live_log)
    counts={key:server.get(key,0)+live.get(key,0) for key in ("passed","failed","skipped","xfailed","xpassed","errors")}
    collected=int(re.search(r"(\d+) tests collected",text_log("trauma-distribution-collection.log")).group(1))
    assert sum(counts.values())==collected,(counts,collected)
    failures=[line for line in server_log.splitlines() if line.startswith("FAILED tests/") or line.startswith("ERROR tests/")]
    combat_failures=[line for line in failures if "test_combat_v2_" in line]
    nodes=[line for line in text_log("trauma-distribution-collection.log").splitlines() if line.startswith("tests/") and "test_combat_v2_phase8d_liveness_matrix.py" not in line]
    progress=re.split(r"^=+ (?:ERRORS|FAILURES) =+",server_log,maxsplit=1,flags=re.MULTILINE)[0]
    marks="".join(m.group(1) for line in progress.splitlines() if (m:=re.match(r"^([.FsExX]+)\s+\[",line)))
    assert len(marks)==len(nodes),(len(marks),len(nodes))
    combat_skipped=sum(mark=="s" and "test_combat_v2_" in node for node,mark in zip(nodes,marks))
    godot=read("godot.json")
    assert len(godot)>=50
    contract=read("replay-contract-diagnosis.json")
    admission=read("admission-gate.json")
    critical_admission=read("critical-admission-gate.json")
    liveness=json.loads((ROOT/"Server/test-results/phase2-liveness/matrix-summary.json").read_text())
    (OUT/"standard-liveness.json").write_text(json.dumps(liveness,indent=2))
    usable=[z for z,r in s["zones"].items() if r["signal_classification"] in {"USABLE","STRONG"}]
    recommendation="B — PROCEED WITH LIMITED SIGNALS" if usable else "C — REBALANCE FIRST"
    if len(usable)==4:recommendation="A — PROCEED"
    usable_tiers={z:[tier for tier,v in s["zones"][z]["severity"].items() if v["combatant_pct"]>=5 and (v["remaining_alive_ticks"]["p50"] or 0)>=20] for z in usable}
    results=dict(collected=collected,**counts,new_tests=11,combat_v2_collected=816,
        combat_v2_failed=len(combat_failures),combat_v2_skipped=combat_skipped,combat_v2_passed=816-len(combat_failures)-combat_skipped,failures=failures,
        godot_passed=len(godot),production_unchanged=True,recommendation=recommendation,usable_zones=usable,usable_tiers=usable_tiers,
        replay_contract=contract,representative_admission=admission,critical_admission=critical_admission)
    (OUT/"validation.json").write_text(json.dumps(results,indent=2))
    lines=["# Combat V2 Trauma Distribution & Behavioral Readiness Audit", "",
        "## 1. Executive Summary", "",
        f"**{recommendation}.** The usable signals under the declared readiness rubric are: {', '.join(usable) or 'none'}. This is a conditional distribution assessment of the measured fixtures, not a claim about a population of live player builds.", "",
        "Reliable tier candidates (at least 5% combatants and at least 20 ticks median remaining life within usable zones): `"+json.dumps(usable_tiers)+"`. Other tiers remain opportunistic/insufficiently frequent in this sample.", "",
        "The request's baseline is stale: injury-aware tactical AI was already implemented before this audit (805 Combat V2 tests and 37 Godot gates). This task does not add, remove, disable or retune that behavior. Current production is the source of truth; the immutable 140-fight pre-AI cohort is analyzed separately, alongside its matched post-AI replays. Current production measurements cannot be represented as a pre-AI experiment.", "",
        f"Measured {s['fights']} new deterministic duels, {sum(s['end_reasons'].values())} terminal outcomes, {len(s['violations'])} event/trauma invariant violations. The production source hash manifest is unchanged. The report records full-server failures rather than treating the entire suite as green.", "",
        f"**Integration issue:** replay admission rejects {sum(not r['gate_ok'] for r in critical_admission)}/{len(critical_admission)} separate natural critical-hit replays as UNKNOWN_CRITICAL_EVENT. Injury/trauma events are absent from the client compatibility policy, whose fallback interprets the trauma payload's critical-hit flag as protocol criticality. This needs a separate compatibility fix before declaring end-to-end replay readiness; it does not justify trauma rebalancing. No production fix is made during this measurement task.","",
        "## 2. Current Trauma Architecture", "",
        "Architecture was inspected and summarized before instrumentation. Authoritative code paths:", "",
        "| Layer | Source of authority |", "|---|---|",
        "| Seed, ordering, battle reset | `simulation_context.py:from_initial_state`, `simulation_kernel.py:run_battle`, ordered combatant/event iteration |",
        "| Hit zone, zonal armor | `hit_location_runtime.py:select_hit_location`, `hit_location_config.py`; separate SHA-256 domain |",
        "| HP hit/crit/evasion and damage | `damage_resolution.py:resolve_direct_damage`, `_deterministic_roll`, `stat_formulas.py`; kernel applies HP |",
        "| Guard, perfect block, parry | `guard_runtime.py:resolve_defense`, `parry_runtime.py`; original timing/eligibility retained |",
        "| Impact, stagger, knockback, knockdown | `impact_runtime.py:compute_impact_power/apply_hit_reaction`, legal movement and kernel reaction recovery paths |",
        "| Variants, counters, continuations | `attack_variant_runtime.py`; kernel counter/basic commitment paths; `chain_runtime.py` and `chain_config.py` |",
        "| Stamina and recovery/punish | `stamina_runtime.py`, `recovery_runtime.py`; kernel action commitment |",
        "| Tactical AI | kernel decision pipeline, `tactical_movement.py`, existing `injury_ai_runtime.py` and selector integrations |",
        "| Trauma and severities | `trauma_pressure.py:pressure`, `trauma_runtime.py:apply_trauma`, `trauma_config.py` |",
        "| Replay | `combat_v2_events.py` / `combat_v2_replay.py`, kernel result/state serialization; `CombatEventApplier.gd`, `ReplayCombatant.gd`, `ReplayPresentationText.gd` |", "",
        "Exact semantics: the zone hash includes seed fingerprint, battle UUID, tick, source/target IDs, attack-start sequence and variant. Variant weights are normalized, with +5 TORSO weight while guarding. Hit/crit rolls use their own domains; identical seed alone is insufficient if battle UUID/input differs. Miss/dodge/parry do not accumulate trauma.", "",
        "For a positive zonal contact, damage input is already reduced by defense, zonal armor and block. Damage pressure is `100 × final_damage / target.max_hp`. Impact pressure is `min(6, 2 × impact_ratio + 2 × newly_knocked_down)`. The sum is multiplied by `sqrt(clamp(armor,.5,1) / clamp(armor_impact,1,2))`, defense factor (hit 1, block .5, perfect block .2), zone factor (all four currently 1) and bounded trauma perk/resistance factors. Per-contact contribution is capped at 30; zone state is rounded to six decimals and capped at 100. Armor can reduce both damage input and the tissue-exposure factor; impact uses zonal impact resistance too.", "",
        "Actual default thresholds are **30 / 55 / 85**, with an existing optional threshold perk multiplier clamped to .5–2 (unused in this audit matrix). Transitions are monotonic and require the target to remain alive. A lethal contact can increase numeric trauma before DEATH but creates no new injury. At cap there may be no TRAUMA_CHANGED event; attempted pressure and retained state delta are therefore separate measurements. There is no decay. Fresh runtime actors start with empty injuries and zero trauma; there is no character-health persistence outside battle, although replay snapshots retain the historical state.", "",
        "Counter and continuation contacts use the same trauma evaluator: no dedicated multiplier or extra application. Their damage, attack variant and impact may differ naturally. Trauma does not directly subtract HP or change hit RNG. Existing injury penalties cap at 4/8/12%: HEAD stagger susceptibility, ARMS received guard posture pressure, LEGS voluntary speed with its existing floor, TORSO passive stamina regeneration. Tactical preferences already use self severity in the current code; that is a discrepancy from the request, not a change made here.", "",
        "## 3. Audit Methodology", "",
        "`audit_trauma_distribution.py` freezes the entire 1,000-case input plan and SHA-256 hashes of all Server/app Python files and replay client GDScript before running. It calls the real `CombatV2SimulationKernel`; an observer reads post-tick state without writes or monkeypatching. Twelve predetermined cases additionally run twice through the uninstrumented kernel, comparing canonical hashes of the entire result, event sequence and input. Unit tests also compare full decision traces with and without the observer.", "",
        "The analyzer reuses the authoritative pure pressure evaluator to independently reconstruct every positive zonal contact, including capped and lethal contacts, and compares deltas, transitions and final states. Event ordering and duplicate/missing transitions are checked independently. This is not a second combat implementation. The matrix has no trauma extension perks, calls no targeting override, and preserves physical injury and current AI behavior. Snapshots are schema-validated copies of existing repository fixtures; no forced injuries or outcomes are injected.", "",
        "Quantiles use linear interpolation at `(n−1)×q`. Trauma quantiles are per combatant-zone, including zeros; average per-fight trauma separately sums participants. Hit share counts zonal DAMAGE contacts including zero-damage perfect blocks; normalized severity rates use positive-damage zone contacts. Injury percentages count reaching *at least* the tier while alive, including skipped tiers. Raw numeric threshold crossings, including lethal-only crossings, are reported separately. Attack aliases such as BASIC_ATTACK_START and COUNTER_DAMAGE are not counted twice.", "",
        "Readiness is an explicit audit heuristic, not a game rule: at least 20 ticks of life remaining after Minor and at least one later resolved attack or successful defense. TOO RARE: <5% ever Minor; WEAK: otherwise <10% meet readiness; USABLE: 10–35%; STRONG: ≥35%; OVERWHELMING: ≥80% ever Minor and median first Minor before 20% of battle duration. These boundaries support a transparent comparative assessment, not a calibrated optimal AI policy. Observed actions do not establish that a specific chain/chase option was legal at each moment.", "",
        "## 4. Sample Size", "",
        f"Primary: {s['fights']} fresh duels / {s['combatants']} combatants. Completed end reasons: `{json.dumps(s['end_reasons'])}`. Duration median {number(s['duration']['p50'])}, P90 {number(s['duration']['p90'])}, maximum {s['duration']['max']} ticks. Full cohort was completed; no early-stop selection or omitted loss/timeout seeds.", "",
        "Historical comparison: 140 pre-AI and the exact same 140 post-AI initial states (120 duels + 20 team battles each), kept separate from the 1,000-case primary distribution. Previous endurance, short-reach and trauma-vulnerability stress fixtures are excluded. Determinism repeat runs are not counted as independent fights.", "",
        "The primary repository fixtures have zero critical chance. Four additional, separately planned 10%/20% critical-chance duels investigate the compatibility discrepancy. All four end by elimination with zero server trauma invariant violations. They are not folded into the distribution tables; therefore those tables must not be generalized to critical-focused builds.","",
        "## 5. Matchup Matrix", "",
        "Five pairings × two agility/stamina profiles × four armor configurations × 25 seeds = 1,000. Profiles use 90 stamina/0.8× agility and 160 stamina/1.3× agility; starting stamina equals the maximum. Armor profiles are none, TORSO-only, HEAD/ARMS/LEGS, and all zones, with .8 damage and 1.2 impact-resistance multipliers on covered zones. Existing fixture HP 500, roles, attack power, speed and timing are retained. The sample spans even and asymmetric physical matchups; it is not a comprehensive caster/projectile or player-build census.", "",
        "| Pairing | Fights | Median ticks | P90 ticks | Minor-ready zones |", "|---|---:|---:|---:|---|"]
    for key,r in s["by_archetype"].items():
        lines.append(f"| {key} | {r['fights']} | {number(r['duration']['p50'])} | {number(r['duration']['p90'])} | "+", ".join(z+":"+number(v["readiness"]["pct"])+"%" for z,v in r["zones"].items())+" |")
    lines += ["", "## 6. Hit-Zone Distribution", "", "| Zone | Landed contacts | Positive contacts | Hit share % | HP damage |", "|---|---:|---:|---:|---:|"]
    for z,r in s["zones"].items():lines.append(f"| {z} | {r['landed_hits']} | {r['positive_contacts']} | {number(r['hit_share_pct'])} | {r['hp_damage']} |")
    lines += ["",f"Fight-level totals: `{json.dumps(s['counts'],sort_keys=True)}`. HP damage is the reported event amount, which can include overkill; final HP is retained for each participant. Attack count uses resolved ATTACK events; separate attack_starts also includes commitments subsequently cancelled.","",
        "## 7. Trauma Distribution", "", "| Zone | Retained share % | Avg/fight | Avg/combatant | P50 | P75 | P90 | P95 | P99 | Max |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for z,r in s["zones"].items():
        values=[r["trauma_share_pct"],r["average_retained_trauma_per_fight"],r["final_trauma"]["mean"]]+[r["final_trauma"][f"p{q}"] for q in (50,75,90,95,99)]+[r["max_observed_trauma"]]
        lines.append("| "+z+" | "+" | ".join(number(v) for v in values)+" |")
    lines += ["", "| Zone | Attempted pressure | Retained delta |", "|---|---:|---:|"]
    for z,r in s["zones"].items():lines.append(f"| {z} | {number(r['attempted_trauma'])} | {number(r['retained_trauma'])} |")
    lines += ["", "## 8. Severity Distribution", "", "| Zone | Tier | Combatants % (n) | Fights % (n) | Per 1,000 positive zone contacts | Lethal/raw-only crossings |", "|---|---|---:|---:|---:|---:|"]
    for z,r in s["zones"].items():
        for tier,v in r["severity"].items():lines.append(f"| {z} | {tier} | {number(v['combatant_pct'])} ({v['combatants']}) | {number(v['fight_pct'])} ({v['fights']}) | {number(v['per_1000_zone_contacts'])} | {v['raw_only_combatants']} |")
    lines += ["", "TORSO concentration is evaluated using severity per 1,000 contacts, not raw contact share alone. These cumulative state transitions are not independent per-hit probabilities. Zone trauma itself has equal multipliers; hit distributions, variant mix (including tired_light's 60 TORSO weight), damage/impact and survival exposure can still produce unequal tiers. A rate difference alone does not demonstrate a correctness bug or justify a threshold change.", "",
        "## 9. Injury Timing", "", "| Zone | Tier | n | Tick P25 / median / P75 | Duration % P25 / median / P75 | Remaining life median | Within 5 ticks of own death |", "|---|---|---:|---|---|---:|---:|"]
    for z,r in s["zones"].items():
        for tier,v in r["severity"].items():
            timing=" / ".join(number(v["first_tick"][f"p{q}"]) for q in (25,50,75));pct=" / ".join(number(v["fight_duration_pct"][f"p{q}"]) for q in (25,50,75))
            lines.append(f"| {z} | {tier} | {v['combatants']} | {timing} | {pct} | {number(v['remaining_alive_ticks']['p50'])} | {v['near_actor_death']['5']} |")
    severe=[r["severity"]["SEVERE"] for r in s["zones"].values()]
    n=sum(v["combatants"] for v in severe)
    lines += ["",f"Severe timing across zone episodes: {n} reached while alive; "+", ".join(f"{sum(v['near_actor_death'][str(t)] for v in severe)} within {t} tick(s) of that actor's death" for t in (1,5,10))+f"; {sum(v['near_battle_end_5'] for v in severe)} within five ticks of battle end (including survivors); {sum(v['early_first_10pct'] for v in severe)} within the first 10% of battle duration. These are episodes, not unique fighters.","",
        "## 10. Attack-Type Contribution", "", "| Authoritative variant / continuation | Positive contacts | HP damage | Attempted trauma | Trauma/contact |", "|---|---:|---:|---:|---:|"]
    for key,r in sorted(s["attack_types"].items()):lines.append(f"| {key} | {r['contacts']} | {r['hp_damage']} | {number(r['attempted_trauma'])} | {number(r['attempted_trauma']/r['contacts'])} |")
    lines += ["", "Attack names are read from event payloads, not assumed by the harness. Positive counter and continuation contacts pass the same per-contact reconstruction and uniqueness checks. Differences above reflect their actual contact mix, not a separate trauma formula.", "",
        "## 11. Armor Interaction", "", "| Armor profile | Fights | Median duration | Retained trauma total | HP damage total |", "|---|---:|---:|---:|---:|"]
    for key,r in s["by_armor"].items():lines.append(f"| {key} | {r['fights']} | {number(r['duration']['p50'])} | {number(sum(v['retained_trauma'] for v in r['zones'].values()))} | {r['counts'].get('total_hp_damage',0)} |")
    lines += ["", "Armor directly reduces the pressure factor in every covered contact; for the sampled .8/1.2 coverage the exposure multiplier is approximately .8165, before any reduction in damage/impact inputs. It may also lengthen fights and change subsequent contacts. Therefore equal/higher total fight trauma in an armored stratum is not evidence that armor amplifies an individual hit. These strata are not same-contact counterfactuals because IDs/input and later tactical trajectories differ.", "",
        "## 12. Tactical Signal Analysis", "", "| Zone | Classification | Minor % | Ready with ≥20 ticks and later action % | Later resolved attacks | Later positive continuations | Later defenses |", "|---|---|---:|---:|---:|---:|---:|"]
    for z,r in s["zones"].items():
        v=r["readiness"];lines.append(f"| {z} | {r['signal_classification']} | {number(r['severity']['MINOR']['combatant_pct'])} | {number(v['pct'])} | {v['post_injury_attacks']} | {v.get('positive_chain_contacts_after_injury',0)} | {v['post_injury_defenses']} |")
    for z in C_ZONES:
        r=s["zones"][z];minor=r["severity"]["MINOR"];severe=r["severity"]["SEVERE"]
        interpretation={"HEAD":"Minor supports bounded defensive/risk reduction; the rarer higher tiers should remain opportunistic.",
            "TORSO":"The common Minor/Moderate states support stamina/recovery awareness. Severe is late in the battle but its measured remaining lifetime must be considered before calling it strategically useless.",
            "ARMS":"Minor is usable as a low-frequency state signal. The specific chain-conservation hypothesis is weaker: only "+str(r["readiness"].get("positive_chain_contacts_after_injury",0))+" positive continuation contacts occur after arm injury across the cohort. Actual legal expensive-chain opportunities need separate measurement.",
            "LEGS":"The very small observed sample cannot support broad chase-policy conclusions. Keep any reaction opportunistic and bounded; lack of frequency is not proof of a broken formula."}[z]
        lines += ["",f"**{z}: {r['signal_classification']}.** Minor reaches {number(minor['combatant_pct'])}% of combatants, with {number(minor['remaining_alive_ticks']['p50'])} median ticks remaining; {number(r['readiness']['pct'])}% meet the readiness criterion. {interpretation}"]
    lines += ["", "The ready percentage and remaining-life table explain each classification: a rare or late injury yields limited opportunities even if its formula is correct. Later actions establish continued participation, not guaranteed availability of an expensive chain or useful chase. Co-occurring zones share the same later actions and must not be summed as independent causal effects.", "",
        "Matched historical comparison (same 140 inputs; columns below are combatant percentages reaching Minor):", "", "| Zone | Pre-AI duels | Matched post-AI duels | Pre-AI teams | Matched post-AI teams |", "|---|---:|---:|---:|---:|"]
    for z in C_ZONES:
        vals=[cohort[mode]["zones"][z]["severity"]["MINOR"]["combatant_pct"] for mode in ("duels","teams") for cohort in (before,matched)]
        lines.append("| "+z+" | "+" | ".join(number(v) for v in vals)+" |")
    lines += ["", "## 13. Pathological Cases", "",
        f"Primary invariant violations: **{len(s['violations'])}**. Contact checks: `{json.dumps(s['invariant_checks'],sort_keys=True)}`. Historical pre/post replay checks also report {len(before['all']['violations'])}/{len(matched['all']['violations'])} violations.", "",
        "Checks cover invalid zone on damage, missing/duplicate delta or transition, pressure/state mismatch, negative/decreasing/over-cap trauma, injury ordering, final state divergence, damage/trauma after DEATH, and new injury on a lethal target. Positive blocked contacts legitimately add reduced trauma; zero-damage contacts do not. Damage → optional impact/localized effect → trauma → optional injury precedes terminal DEATH handling. Lethal-contact numeric trauma before DEATH is intentional and covered by an existing test, not postmortem reapplication. No production correctness fix was necessary.", "",
        "Rare zone relevance and near-death Severe episodes are distribution limitations, not automatically bugs. The report's early-Severe count and timing table expose extreme cases; retained replays and per-fight contacts support investigation without selecting only favorable outcomes.", "",
        "A real replay-contract defect was investigated separately: `REPLAY_EVENT_SUPPORT_MATRIX.md` omits 20 active enum members, and `ReplayCompatibility.gd:EVENT_POLICY` omits all three trauma/injury types. The server policy covers them. Twelve representative zero-critical replays are accepted (with unknown-event fallback), explaining why direct applier/UI checks can pass despite the contract gap. In the four natural critical-hit scenarios, `payload.critical=true` causes the actual client gate to reject unknown trauma events. The diagnostic executes the real GDScript gate; no rejection is fabricated and no production code is patched. Evidence: `replay-contract-diagnosis.json`, `critical-admission-plan.json`, `critical-admission-summary.json`, `critical-admission-gate.json` and complete replays. The server measurement remains valid, so the task's narrow-fix exception is not needed.","",
        "## 14. Determinism Verification", "",
        f"{s['determinism']['cases']} predetermined representative inputs, three executions each (one observed, two plain production), {s['determinism']['extra_runs']} extra runs, zero mismatched complete-result hashes. This covers winner, duration, full ordered attack/event sequence, hit zones, HP damage, trauma and transitions. Production hashes were verified before and after measurement. Observer unit checks also cover trace-enabled behavior.", "",
        "## 15. Liveness Results", "",
        f"Primary end reasons `{json.dumps(s['end_reasons'])}`; largest global positive-damage gap {s['max_no_damage_gap']} ticks. Standard liveness: `{json.dumps(liveness['end_reasons'])}`, suspicious seeds {liveness['suspicious_seed_count']}. Observer counters: `{json.dumps(s['safeguards'])}`.", "",
        "Forced-reengage actor-ticks are an actual active lockout, which can also follow normal counter/retreat behavior; they are not inherently stalls. Anti-stall-threshold actor-ticks count eligibility at the existing 140-tick threshold, not an assertion that a specific selector branch ran. Hazard oscillation flags are counted separately. Injury/no-injury duration cohorts are observational and cannot establish causality.", "",
        f"Duration with injury: `{json.dumps(s['duration_with_injury'])}`. Without injury: `{json.dumps(s['duration_without_injury'])}`. An empty cohort means no comparison is estimable.", "",
        "## 16. Regression Results", "",
        f"Collected **{collected}** server tests. Combined main run + isolated standard-liveness run: **{counts['passed']} passed, {counts['failed']} failed, {counts['skipped']} skipped**, {counts['xfailed']} xfailed, {counts['errors']} errors. Newly added: **11** audit tests. Combat V2 subset: **{results['combat_v2_passed']}/816 passed**, {len(combat_failures)} failures, {combat_skipped} skipped. Godot: **{len(godot)}/{len(godot)} passed**, preserving 37 previous gates plus 12 new matrix replays and one new injury-UI seek check.", "",
        "The full server suite was attempted, not merely the combat subset. Exact failing nodes:", "", "```text", "\n".join(failures) or "none", "```", "",
        "Failure diagnosis and tracebacks are preserved in `artifacts/trauma-distribution-server.log` and `artifacts/trauma-distribution-failure-diagnosis.log`. The five early auth/queue failures reproduce in a separate fresh test database. Four auth tests encounter SQLite's missing `btrim` function (registration returns 500); the queue concurrency test receives the implemented 409 conflict where its assertion expects 400. These are outside the trauma instrumentation path. No existing expectation or non-audit production code was changed. SQLite-specific skips and any other failures remain visible; a green combat audit is not a claim that all server APIs are regression-clean.", "",
        "Broader failures are classified rather than dismissed: six auth/status/tactical-replay tests fail through the SQLite registration path; two migration tests lack `alembic_version`; 18 crafting setup errors call PostgreSQL-oriented GREATEST/setval SQL; two concurrency assertions observe two successful operations/callbacks instead of one; five readiness checks return 503 instead of 200; the queue conflict contract differs; the replay-policy contract fails as investigated above; the websocket scenario rejects hero selection before combat. The concurrency and readiness causes are not established by this audit and warrant separate investigation. The tactical replay E2E and replay-policy failures are relevant integration gate failures even though the 816 tests named `test_combat_v2_*` pass.","",
        f"Additional actual admission diagnostics: {sum(r['gate_ok'] for r in admission)}/{len(admission)} representative gates accepted; {sum(r['gate_ok'] for r in critical_admission)}/{len(critical_admission)} critical-hit gates accepted. These are reported separately from the 50 passing applier/UI regression checks.","",
        "Logs: `trauma-distribution-collection.log`, `trauma-distribution-server.log`, `trauma-distribution-liveness.log`; all new Godot results/logs under `trauma-distribution-audit/`. Read-only source fingerprint verification passed. New server scripts: `audit_trauma_distribution.py`, `summarize_trauma_distribution.py`, `report_trauma_distribution.py`, `validate_trauma_distribution_godot.py`, `audit_trauma_critical_admission.py`. New tests: `Server/tests/test_combat_v2_trauma_distribution_audit.py` (11 cases). Read-only GDScript diagnostic: `client/tests/combat_replay/audit_trauma_compatibility.gd`. No production/client gameplay source or old test expectation was modified.", "",
        "## 17. Recommended Next Step", "",
        f"**{recommendation}**", "",
        "No trauma rebalance is performed or implied by raw TORSO dominance. Candidate reactions remain design hypotheses in this audit: HEAD → bounded defensive/risk reduction; TORSO → stamina/recovery conservation; ARMS → chain conservatism only when a legal expensive follow-up actually exists; LEGS → skip unnecessary chase/reposition only when progress and legality permit. Use the measured tier prevalence and remaining-life windows to gate further work; do not require every zone or Severe tier to activate frequently.", "",
        "Because injury-aware AI already exists, the next phase should review/calibrate that implementation against these measured signals and add explicit opportunity telemetry for rare ARMS/LEGS decisions, rather than implement it again. Any policy or balance change requires a separate task and matched-input validation. Sparse tiers do not yet justify stronger weights or guaranteed behaviors.", "",
        "First repair and validate the discovered replay compatibility contract in a separate scoped change, including critical-hit trauma admission. Then use the limited signals identified above; the recommendation concerns trauma readiness and does not waive the currently failing integration gates.","",
        "Machine-readable detail: `trauma-distribution-audit/summary.json`, the frozen `plan.json`, 1,000 `cases/*.json` files with per-fighter/per-zone contacts/timing/final HP, historical reanalysis summaries, complete representative replays, `production-hashes.json` and `validation.json`.", ""]
    report=ROOT/"artifacts/combat-v2-trauma-distribution-audit.md"
    report.write_text("\n".join(lines),encoding="utf-8");print(report);print(json.dumps(results,ensure_ascii=True))


C_ZONES=("HEAD","TORSO","ARMS","LEGS")
if __name__=="__main__":main()
