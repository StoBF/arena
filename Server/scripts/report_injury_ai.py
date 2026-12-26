"""Build the reviewable report only after all mandatory validation artifacts pass."""
import json
import re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"


def read(path):return json.loads((ART/path).read_text())


def log(name):
    data=(ART/name).read_bytes()
    return data.decode("utf-16" if data[:2] in (b"\xff\xfe",b"\xfe\xff") else "utf-8-sig")


def main():
    main_log=log("injury-ai-full-server.log");live_log=log("injury-ai-liveness.log")
    assert re.search(r"804 passed",main_log),main_log[-1000:]
    assert re.search(r"1 passed",live_log),live_log[-1000:]
    baseline=read("injury-ai-baseline/summary.json")
    post=read("injury-ai-validation/summary.json")
    natural=read("injury-ai-validation/telemetry-summary.json")
    extra=read("injury-ai-opportunities/telemetry-summary.json")
    short=read("injury-ai-shortreach/telemetry-summary.json")
    separated=read("injury-ai-separated-pairs/telemetry-summary.json")
    vulnerable=read("injury-ai-vulnerable-pairs/telemetry-summary.json")
    live=json.loads((ROOT/"Server/test-results/phase2-liveness/matrix-summary.json").read_text())
    assert live["suspicious_seed_count"]==0
    assert natural["end_reasons"]=={"elimination":140}
    assert extra["end_reasons"]=={"elimination":extra["battles"]}
    assert short["end_reasons"]=={"elimination":short["battles"]}
    assert separated["end_reasons"]=={"elimination":separated["battles"]}
    assert vulnerable["end_reasons"]=={"elimination":vulnerable["battles"]}
    (ART/"injury-ai-validation/liveness.json").write_text(json.dumps(live,indent=2))
    examples=read("injury-ai-validation/examples.json")
    for v in examples.values():v["folder"]="injury-ai-validation"
    for k,v in read("injury-ai-opportunities/examples.json").items():
        if k not in examples:examples[k]=dict(folder="injury-ai-opportunities",**v)
    for k,v in read("injury-ai-shortreach/examples.json").items():
        if k not in examples:examples[k]=dict(folder="injury-ai-shortreach",**v)
    for k,v in read("injury-ai-separated-pairs/examples.json").items():
        if k not in examples:examples[k]=dict(folder="injury-ai-separated-pairs",**v)
    for k,v in read("injury-ai-vulnerable-pairs/examples.json").items():
        if k not in examples:examples[k]=dict(folder="injury-ai-vulnerable-pairs",**v)
    required=("head_guard_instead_parry","arms_chain_decline","torso_recovery","legs_movement","legs_chase","severe_attack","severe_defense","injured_winner")
    assert all(k in examples for k in required),set(required)-examples.keys()
    chase=examples["legs_chase"]
    replay=read(chase["folder"]+"/"+chase["replay"]+".json")
    trace=chase["trace"]
    followup={}
    for event in replay["events"]:
        if event["tick"]>trace["tick"] and event["actor_combatant_id"]==trace["actor"] and event["event_type"] in {"MOVE","ATTACK_START","DAMAGE"}:
            followup.setdefault(event["event_type"],event["tick"])
    assert set(followup)=={"MOVE","ATTACK_START","DAMAGE"}
    assert followup["MOVE"]==trace["tick"]+1
    chase["post_hold_action_ticks"]=followup
    godot=read("injury-ai-validation/godot.json")
    result=dict(server_cases=805,baseline_cases=752,new_cases=53,main_cases=804,liveness_cases=1,
        pre_ai=baseline,post_ai=post,standard_liveness=live,natural_telemetry=natural,
        opportunity_telemetry=extra,short_reach_telemetry=short,separated_pairs_telemetry=separated,
        vulnerable_pairs_telemetry=vulnerable,godot_checks=len(godot),godot=godot,examples=examples,
        unchanged_mechanics_hashes=31,deterministic_full_repeats=8)
    (ART/"combat-v2-injury-ai-validation.json").write_text(json.dumps(result,indent=2))
    lines=["# Combat V2 — self-injury-aware tactical AI", "",
        "Self-injury weights are active in server tactical selection. Injury mechanics, hit/critical RNG, damage, action legality, chain costs/windows/depth, parry timing and initiative authority remain unchanged. Enemy injury exploitation is deferred: the new policy consumes only the actor's own severity and authoritative stamina. No client gameplay changes, medical systems or persistent injuries were added.", "",
        "## Frozen pre-change audit", "",
        "The plan was fixed before any outcome was observed and before activating injury AI: 120 duels (five pairings × two agility/stamina profiles × three armor profiles × four seeds) plus 20 mixed team battles. All 140 ended by elimination. Baseline replay hashes remain unchanged. Full plans, per-battle death states and metrics are in `injury-ai-baseline/`.", "",
        "Severity rates below count entries into each tier per 1,000 damaging contacts to that zone; they are not independent per-hit probabilities.", "",
        "| Mode | Zone | Contacts | Minor | Moderate | Severe | Minor/1k | Moderate/1k | Severe/1k |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for mode,r in baseline.items():
        for zone in ("HEAD","TORSO","ARMS","LEGS"):
            rate=r["severity_per_1000_zone_contacts"][zone]
            values=[mode,zone,r["damaging_contacts"].get(zone,0)]+[r[s+"_injuries"].get(zone,0) for s in ("minor","moderate","severe")]+[f"{rate[s]:.3f}" for s in ("minor","moderate","severe")]
            lines.append("| "+" | ".join(map(str,values))+" |")
    lines += ["", "TORSO Severe concentration persists after normalization: 5.413 versus 1.761 per 1,000 HEAD contacts in duels (3.07×). Teams have three TORSO Severe cases and none elsewhere. This is a concentration worth monitoring, but this sample does not establish abnormal balance: only two HEAD Severe observations, cumulative zone exposure, damage and armor differ. Thresholds and zone weights were not retuned.", "",
        "All baseline battles had an injury. The no-injury duration cohort is empty; a duration comparison cannot be estimated from this sample. `trauma_added_by_zone` sums event-reported added pressure, including attempted pressure at the cap, rather than claiming net retained trauma.", "",
        "| Metric (mean unless stated) | 1v1 | 5v5 |", "|---|---:|---:|"]
    for key in ("injuries_per_battle","injury_upgrades_per_battle","time_to_first_injury","time_minor_to_moderate","time_moderate_to_severe","battle_duration_with_injury","winner_injury_count","loser_injury_count"):
        lines.append(f"| {key} | {baseline['1v1'][key]['mean']:.3f} | {baseline['5v5'][key]['mean']:.3f} |")
    lines += ["", "Damage, pressure and armor mitigation totals:", "", "| Mode | Zone | Damage | Added trauma | Armor damage saved |", "|---|---|---:|---:|---:|"]
    for mode,r in baseline.items():
        for z in ("HEAD","TORSO","ARMS","LEGS"):
            lines.append(f"| {mode} | {z} | {r['damage_by_zone'].get(z,0)} | {r['trauma_added_by_zone'].get(z,0):.3f} | {r['armor_reduction_by_zone'].get(z,0)} |")
    lines += ["", "## Architecture and constants", "",
        "`injury_ai_runtime.py` contains pure severity context, bounded modifiers, separate deterministic tactical rolls and same-candidate comparisons. Existing guard/parry/chain/punish/variant/movement selectors retain action authority. Shadow comparisons remove tactical weighting at the current state; they neither remove physical injury effects nor simulate an alternate battle. Reasons are emitted only when candidate choices differ.", "",
        "Weights are centralized in `injury_ai_config.py`: NONE/MINOR/MODERATE/SEVERE = 0/.04/.08/.12; total delta cap .24; willingness floor .05; guard/parry/chain/punish caps .90/.65/.85/.90. Low stamina .40, recovery threshold .55. Arm parry factor .5, arm chain .8, head uncertain-chain .25, head/arm punish .5 each; light attack and movement factors 2. Long chase requires >2× basic reach. Optional LEGS hold is limited to one tick per 12 ticks and cannot override forced progress, hazard priority, controls or blocked line of contact.", "",
        "HEAD lowers parry/perfect-block risk preference and favors earlier guard; ARMS downweights expensive variants and chains; TORSO uses actual stamina to reduce expensive choices and may decline legal punish for recovery; LEGS may skip a low-value chase/reposition tick. Heavy attacks, parry and movement stay available.", "",
        "Trace includes all four self severities/weights, modifiers, affected willingness flags, category, weighted/unweighted candidates and a truthful change reason. Zone/severity counters include co-occurring injuries: they must not be summed as disjoint causal attributions.", "", "## Decision telemetry", "",
        "The 140 frozen-plan replays are the comparable cohort. The separate predeclared endurance cohort uses increased HP/stamina to retain legal actions after naturally accumulated injury. It is targeted opportunity coverage, not an estimate of ordinary injury frequency. No injury/event/decision injection was used in either natural cohort.", "",
        "An additional, separately predeclared 16-duel short-reach cohort uses HP 1500, stamina 1000 and basic reach 80 cm to exercise post-injury movement opportunities. These fixture-only values are not production tuning. Each plan is stored before its outcomes are generated.", "",
        "Eight additional predeclared 2v2 fixtures start two pairs 14 m apart, with 1500/2200 HP per pair, stamina 1600 and reach 80 cm. They retain natural target selection and injury accumulation while allowing an injured survivor to pursue the other pair. Their simulation budget is 2400 ticks; the mandatory standard liveness limits remain unchanged. These targeted fixtures are also excluded from injury rate conclusions.", "",
        "| Metric | Frozen-plan post-AI | Endurance coverage | Short reach | Separated pairs |", "|---|---:|---:|---:|---:|"]
    for key in sorted(set(natural["counts"])|set(extra["counts"])|set(short["counts"])|set(separated["counts"])):
        lines.append(f"| {key} | {natural['counts'].get(key,0)} | {extra['counts'].get(key,0)} | {short['counts'].get(key,0)} | {separated['counts'].get(key,0)} |")
    for key in ("damage_after_injury","max_no_damage_gap_after_injury","max_consecutive_defensive_actions_after_injury","longest_injury_driven_disengage_loop","minimum_injury_hold_interval_ticks"):
        lines.append(f"| {key} | {natural[key]} | {extra[key]} | {short[key]} | {separated[key]} |")
    lines += ["", "A final eight-battle vulnerable-pairs stress cohort uses the same separated layout with the existing general `trauma_received_multiplier=2.0` passive hook. It changes only fixture participants, applies to every zone and does not change production configuration or inject injury states/events. This cohort is explicitly excluded from balance conclusions; it tests whether naturally acquired injuries can coexist with pursuit opportunities. Its diagnostic counts:", "", "```json",json.dumps(vulnerable["counts"],indent=2),"```", "",
        f"Vulnerable-pairs maximum no-damage gap: {vulnerable['max_no_damage_gap_after_injury']} ticks; maximum defensive streak: {vulnerable['max_consecutive_defensive_actions_after_injury']}; longest injury-driven disengage loop: {vulnerable['longest_injury_driven_disengage_loop']}; minimum hold interval: {vulnerable['minimum_injury_hold_interval_ticks']} ticks.","",
        "`telemetry-summary.json` and per-replay `tactics.json` contain zone/severity/category counts, survival durations and post-Severe action counts. Defensive streaks count consecutive guard/parry starts until an offensive start; disengage loops count consecutive injury-caused retreat selections. No-damage gaps measure each injured actor's dealing/receiving positive damage through death/end. Hold spacing is independently asserted from traces.", "",
        "## Validation", "",
        f"- 805/805 server cases: 752 existing + 53 new. Full 804-case run and the separate one-case standard liveness matrix used isolated test databases. Source/test hashes identify the tested tree.",
        "- Standard liveness: 20 duels + 10 team battles, all elimination, zero suspicious seeds.",
        f"- Frozen-plan post-AI: 140/140 elimination; endurance cohort: {extra['battles']}/{extra['battles']} elimination; short-reach cohort: {short['battles']}/{short['battles']} elimination. Eight complete repeat simulations match events, final states and traces.",
        f"- Separated pairs: {separated['battles']}/{separated['battles']} elimination; targeted long-chase coverage is reported separately.",
        f"- Vulnerable pairs: {vulnerable['battles']}/{vulnerable['battles']} elimination, existing passive-hook stress coverage only.",
        "- Heavily injured liveness, legal severe attack/block/parry, unchanged costs/windows, deterministic choices, locks, enemy-data independence, unchanged damage/RNG and all previous suites are covered. All-Severe injection is confined to a regression test, never the natural examples.",
        "- 31 frozen AST/config hashes confirm authority formulas and tuning unchanged.",
        f"- Godot: {len(godot)}/{len(godot)} checks, including all 25 previous checks and new authoritative injury-aware replays. Checkpoint/reset, seeking, pause, playback speed and selected injury UI checks remain compatible.",
        "- Logs: `injury-ai-full-server.log`, `injury-ai-liveness.log`, `injury-ai-targeted.log`, `injury-ai-regression.log`, `injury-ai-godot-*.log`. Initial full-run launches were rejected before collection because the temporary database names lacked `_test`; both were corrected and restarted.", "", "## Natural trace examples", ""]
    for key in required:
        sample=examples[key]
        lines += ["### "+key,"",f"Replay: `{sample['folder']}/{sample['replay']}.json`.",""]
        if "trace" in sample:
            trace=sample["trace"]
            lines += [f"Tick {trace['tick']}, actor `{trace['actor']}`.","","```json",json.dumps(trace["raw_payload"],indent=2),"```",""]
            if "post_hold_action_ticks" in sample:
                lines += ["After this one-tick hold, the same actor resumed movement and offense: `"+json.dumps(sample["post_hold_action_ticks"])+"`. The replay ended by elimination.",""]
        else:lines += ["```json",json.dumps(sample.get("event",sample.get("state")),indent=2),"```",""]
    lines += ["## Changed files in this pass", "",
        "New runtime modules: `injury_ai_config.py`, `injury_ai_runtime.py`. Integrated selectors: `guard_runtime.py`, `parry_runtime.py`, `chain_runtime.py`, `recovery_runtime.py`, `attack_variant_runtime.py`, `tactical_movement.py`. State/trace support: `runtime_models.py`, `simulation_kernel.py` (hold timestamp serialization only), `decision_trace.py`. Paths are under `Server/app/services/combat_v2/`.", "",
        "Tests: `Server/tests/test_combat_v2_injury_ai.py` (53 cases). Scripts under `Server/scripts/`: `audit_injury_ai_baseline.py`, `audit_injury_ai_mechanics.py`, `validate_injury_ai.py`, `validate_injury_ai_opportunities.py`, `validate_injury_ai_godot.py`, `audit_injury_ai_artifacts.py`, `report_injury_ai.py`. No client source changes or database migrations. Existing unrelated worktree changes were preserved.", ""]
    (ART/"combat-v2-injury-ai-report.md").write_text("\n".join(lines),encoding="utf-8")
    print("PASS report and validation JSON generated")


if __name__=="__main__":main()
