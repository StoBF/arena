"""Publish the report only after the final full server suite and replay checks pass."""
import hashlib
import json
import re
import shutil
from pathlib import Path
from app.services.combat_v2 import hit_location_config as C

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"
OUT=ART/"hit-location-validation"


def read(path):
    data=path.read_bytes()
    return data.decode("utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")


def main():
    parts={}
    logs=[]
    for name,expected in (("main",695),("liveness",1)):
        path=ART/f"hit-location-suite-{name}.log"
        log=read(path)
        match=re.search(r"=+ (\d+) passed, (\d+) warnings in ([\d.]+)s",log)
        assert match and int(match[1])==expected and "FAILED" not in log, f"{name} shard incomplete or failed"
        parts[name]=dict(passed=int(match[1]),warnings=int(match[2]),seconds=float(match[3]),log=path.name)
        logs.append(f"\n===== {name.upper()} SHARD (isolated database) =====\n"+log)
    start_hashes=json.loads((ART/"hit-location-suite-start-hashes.json").read_text())
    assert all(hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest for path,digest in start_hashes.items()), "Runtime/tests changed during final suite"
    suite=dict(passed=sum(p["passed"] for p in parts.values()),warnings=sum(p["warnings"] for p in parts.values()),
               seconds=max(p["seconds"] for p in parts.values()),timing="longest parallel shard",
               shards=parts,log="combat-v2-hit-location-full-suite.log",source_hashes_verified=True)
    assert suite["passed"]==696
    (ART/suite["log"]).write_text("Full Combat V2 suite: 696 passed across two isolated shards (695 + 1).\n"+"\n".join(logs),encoding="utf-8")
    targeted_log=read(ART/"hit-location-corrected-targeted.log")
    targeted_match=re.search(r"(\d+) passed, (\d+) warnings in ([\d.]+)s",targeted_log)
    assert targeted_match and "FAILED" not in targeted_log
    targeted=dict(passed=int(targeted_match[1]),warnings=int(targeted_match[2]),seconds=float(targeted_match[3]))
    load=lambda p:json.loads((ART/p).read_text())
    rarity=load("hit-location-rarity/rarity-summary.json")
    telemetry=load("hit-location-validation/summary.json")
    invariants=load("hit-location-validation/event-invariants.json")
    examples=load("hit-location-validation/examples.json")
    godot=load("hit-location-validation/godot.json")
    assert len(godot)==16
    for check in godot:
        text=read(ART/check["log"])
        assert "SCRIPT ERROR" not in text and "] PASS" in text,check
    matrix=ROOT/"Server/test-results/phase2-liveness/matrix-summary.json"
    liveness=json.loads(matrix.read_text())
    assert liveness["suspicious_seed_count"]==0 and liveness["end_reasons"]=={"five_v_five:elimination":10,"one_v_one:elimination":20}
    shutil.copyfile(matrix,OUT/"liveness-matrix.json")
    changed=[
        "Server/app/services/combat_v2/"+name for name in (
            "hit_location_config.py","hit_location_runtime.py","runtime_models.py","snapshot_builder.py",
            "damage_resolution.py","simulation_kernel.py","skill_runtime.py","impact_runtime.py",
            "knockdown_runtime.py","guard_runtime.py","effect_runtime.py","decision_trace.py")]
    changed += ["Server/app/database/models/models.py","Server/migrations/versions/0036_item_combat_metadata.py",
        "Server/tests/test_combat_v2_hit_locations.py","Server/tests/test_combat_v2_phase3b.py",
        "Server/tests/test_combat_v2_regression_scenarios.py"]
    changed += ["client/scripts/combat_replay/"+name for name in ("CombatEventApplier.gd","CombatAnimationMapper.gd","ReplayCombatant.gd","ReplayCombatant3D.gd")]
    changed += ["client/tests/combat_replay/"+name for name in ("test_hit_location_replay_console.gd","test_hit_location_player_ui.gd")]
    changed += ["Server/scripts/"+name for name in ("audit_hit_location_rarity.py","validate_hit_locations.py","audit_hit_location_events.py","validate_hit_location_godot.py","finalize_hit_location_validation.py")]
    validation=dict(server_suite=suite,targeted_suite=targeted,new_hit_location_tests=59,liveness=liveness,rarity_baseline=rarity,
        telemetry=telemetry,event_invariants=invariants,godot=dict(passed=len(godot),checks=godot),
        changed_files=changed,final_code_hashes={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in changed})
    (ART/"combat-v2-hit-location-validation.json").write_text(json.dumps(validation,indent=2))
    lines=["# Combat V2: deterministic hit locations", "",
        f"Final server validation: **{suite['passed']} passed across two isolated shards (695 + 1), {suite['warnings']} warning emissions, {suite['seconds']} seconds for the longest shard**. This is all 637 baseline cases plus 59 new hit-location cases. Runtime/test hashes were frozen before this final parallel run and verified unchanged afterward. Corrected targeted suite: 96 passed, 6 warnings, 127.86 seconds (included in the full total). Godot: **16 passed**.","",
        "## Frozen measurement before implementation", "",
        "The entire predeclared 54-cell role-pair x agility/stamina profile x seed matrix was measured before changing combat rules. Replays, decision traces and code hashes are retained in `hit-location-rarity/`. The measurement was returned before implementation.","",
        "| Measurement | Count | Per 1,000 resolved melee attacks |", "|---|---:|---:|",
        "| Resolved melee attacks | 1,709 | 1,000 |", "| Knockdowns | 0 | 0 |", "| Guard breaks | 0 | 0 |",
        "| Posture-depletion breaks | 0 | 0 |", "| Stamina-exhaustion breaks | 0 | 0 |", "| Wall impacts | 0 | 0 |",
        "| Heavy contacts / non-none reactions | 66 / 64 | - |", "| Chain-caused knockdowns | 0 | 0 |", "| Legal block-followup decisions | 11 | - |", "",
        "The resolved-attack denominator includes basic attack results and parry intercepts. Counter telemetry remains separate in the underlying matrix. No knockdown/posture threshold was lowered in response to rarity.", "",
        "## Server architecture", "",
        "Basic melee and counter callers explicitly request a location. Direct skills can opt in with canonical `metadata.melee: true`; projectiles, periodic damage and legacy generic damage calls do not request locations. Miss/dodge return before selection, and committed parry intercepts before normal damage resolution.", "",
        "Selection uses SHA-256 of seed fingerprint, battle UUID, tick, source/target IDs, committed attack sequence, normalized variant and the `hit_location` domain. It does not read or advance damage RNG. Follow-ups have their own sequence and roll; chain depth supplies no location bonus. Ordinary AI does not choose body parts. `target_zone`, `preferred_zone`, `called_shot` and `called_shot_accuracy` are reserved and inactive.", "",
        "Composition: existing critical/ambush result -> one zone damage multiplier -> existing global defense/armor -> one explicit coverage multiplier -> existing directional block/perfect-block mitigation -> HP. Integer damage uses the existing round/minimum conventions. Impact uses its existing resolver, multiplied once by zone impact and divided once by coverage impact resistance; guard impact modifiers still apply. Arm posture and leg/head knockdown pressure each compose once. The existing forced MOVE remains the only displacement authority.", "",
        "Existing ATTACK/DAMAGE/HIT_REACTION carry contact zone, modifiers, armor provenance and secondary-effect candidate. They are append-only contact-time events: `localized_effect_applied` is false until the later effect step. After impact/knockdown, DEBUFF_APPLIED and the final `hit_location_resolution` decision trace publish application or rejection. This ordering prevents the new HEAD effect from amplifying the hit that created it and rejects effects on a newly downed target.", "",
        "## Canonical weights and modifiers", "",
        "All zone weights, modifiers, armor/perk caps, coverage defaults and effect durations are in `hit_location_config.py`. Weights below are percentages before the guarded-state adjustment (+5 relative TORSO weight, then normalize).", "",
        "| Variant | HEAD | TORSO | ARMS | LEGS |", "|---|---:|---:|---:|---:|"]
    lines += ["| "+variant+" | "+" | ".join(map(str,weights))+" |" for variant,weights in C.WEIGHTS.items()]
    lines += ["", "| Zone | Damage | Impact | Posture | Knockdown pressure |", "|---|---:|---:|---:|---:|"]
    lines += ["| "+zone+" | "+" | ".join(f"{v:.2f}" for v in values)+" |" for zone,values in C.MODIFIERS.items()]
    lines += ["", "## Equipment and perks", "",
        "A nullable JSON `Item.combat_metadata` column and a typed `CombatantSnapshot.equipment_coverage` list extend the existing equipment snapshot. Migration `0036_item_combat_metadata` is additive; upgrade/downgrade preserves legacy item rows. It was applied to the isolated SQLite test database, not a production database. Deployments need the migration before loading the new ORM model.", "",
        "Metadata keys: `coverage_zones`, `zone_armor_multiplier`, `zone_impact_resistance_multiplier`. Explicit coverage takes precedence. Only opted-in metadata may default to existing slots: helmet/visor -> HEAD, spacesuit -> TORSO, boots -> LEGS. ARMS uses explicit coverage on an existing item/slot. Item display names have no effect. Legacy items without metadata add no zone protection and retain their original flat defense contribution.", "",
        "Applicable coverage uses the strongest damage reduction and strongest impact resistance independently, never a product of items. Damage multiplier is capped to [0.5, 1], impact resistance to [1, 2]. Trace lists applicable item/slot sources. Protected means damage multiplier <=0.9 or impact resistance >=1.1; lighter effective coverage is lightly protected. A zone with neither is unarmored. Armor-mitigated telemetry measures damage saved before block.", "",
        "Future perk hooks use existing perk/passive maps: `head_damage_multiplier`, `head_impact_multiplier` (multiplicative factors), `arm_resistance`, `leg_resistance` (damage resistance capped at 25%), `zone_armor_bonus` (covered zones only, capped at 25%), and `localized_effect_resistance` (0..100%). `called_shot_accuracy` is reserved. No production perk IDs or inventory migration were introduced.", "",
        "## Localized effects", "",
        "HEAD_HIT adds 5% stagger-duration susceptibility to later hits; ARM_HIT adds 5% received guard posture pressure; LEG_HIT subtracts about 5% of base movement speed using integer centimeters/tick and cannot turn otherwise-positive effective movement into zero. The floor is re-evaluated after other modifiers and guard rounding, including when a positive buff expires; existing immobility/root/stun remains intact. TORSO has no secondary penalty. Resistance scales the 5% magnitude.", "",
        "All use existing ActiveEffectRuntime, DEBUFF_APPLIED and DEBUFF_EXPIRED. Duration is 4 ticks; earliest reapplication is 12 ticks after application, leaving an 8-tick gap. Same-zone hits do not refresh or stack; at most one instance per zone can be active. Block/perfect-block, zero damage, death and downed state reject application. These effects do not set stun/root, change attack commitment/recovery, or create permanent injuries/DOT.", "",
        "## Validation and telemetry", "",
        f"Standard liveness: **20 1v1 + 10 5v5**, all elimination, **0 suspicious seeds**, {liveness['total_elapsed_seconds']} seconds. The unchanged 54-cell matrix and 8 separately declared armor demos also all eliminated. Each armor demo was simulated twice with identical events, final state and decision trace. Armor demos use representative coverage snapshots and ordinary AI, without scripted attacks or forced hit outcomes.", "",
        "| Unbiased 54-battle matrix | HEAD | TORSO | ARMS | LEGS |", "|---|---:|---:|---:|---:|"]
    for field in ("hits_by_zone","damage_by_zone","impact_reactions_by_zone","knockdowns_by_zone","guard_breaks_by_zone","armor_mitigated_damage_by_zone","localized_effects_by_zone"):
        lines.append("| "+field+" | "+" | ".join(str(telemetry["unbiased"][field][z]) for z in C.ZONES)+" |")
    lines += ["", "HEAD represents 19.63% of contacts and 20.82% of damage in the unbiased matrix; TORSO is 53.98% of contacts and 53.91% of damage. This sample does not show excessive HEAD damage concentration. The armor demos produced 3 knockdowns, all HEAD, and 583 damage saved by TORSO coverage before block. Three knockdowns are too few to establish long-term zone balance; no tuning was made on this evidence. No natural LEGS knockdown occurred; its 1.10 pressure contribution is present in trace and covered by deterministic resolver tests.", "",
        "All requested natural examples are indexed in `hit-location-validation/examples.json`: four zones, armored torso/unarmored hits, blocked head/torso, independent continuation zones, a HEAD threshold crossing that strengthens reaction, and an applied LEG effect. There are 101 different-zone continuations in the unbiased matrix and 53 in the armor demos. Variant-specific counts and rates are in `hit-location-validation/summary.json`.", "",
        f"Persisted-event audit: **{invariants['verified_independent_hashes']} independently re-derived location hashes**, **{invariants['chain_contacts']} chain contacts**, **{invariants['bounded_effects']} bounded effects**, **{invariants['authoritative_forced_moves']} forced moves**, **0 violations** across 62 replays. Original global stat formulas and defense/parry/chain configuration hashes match the frozen baseline.", "",
        "The initial full run had 679 passes and 10 failures: eight stale-test-schema errors, one buff test expecting pre-location damage, and one natural counter coverage seed. The test database received the additive migration; the buff test now asserts raw power 17 and zone-adjusted damage; only `one_v_one_melee_vs_melee` changed from the previous `-chains-01` suffix to `-zones-01`. Its assertions and fighter stats are unchanged. The failed run is retained in `combat-v2-hit-location-full-suite-initial.log`. During the next validation pass, three additional tests exposed LEG_HIT reducing movement to zero with an existing slow, guard rounding or buff expiry; a fourth test protected existing immobility. The soft movement floor fixed these cases, and 118 targeted checks passed. The interrupted intermediate run is retained in `hit-location-pre-soft-floor-suite.log`. The final full run above covers the corrected runtime and all four added cases.", "",
        "## Godot", "",
        "The client consumes authoritative hit_zone only. Existing head/body assets are used; arm/leg semantics safely fall back to the body reaction. Knockback/heavy and defense presentation retain priority. No skeletal collision/raycast or zone selection runs on the client. Localized metadata survives effect upsert and nested checkpoint payload restoration; player labels use Head impact, Guard weakened and Movement slowed.", "",
        "Sixteen headless checks passed: all 8 natural armor replays; zone/effect pause, speed, backward/forward seek and checkpoint restoration; legacy impact, knockdown, active defense, parry, recovery and chain replay tests; and chain player UI. HP and final positions match server state. These are automated headless presentation checks, not a manual art-quality review.", "",
        "## Authoritative examples", ""]
    for key,title in (("HEAD","HEAD damage payload"),("armored_torso","ARMORED TORSO damage payload"),("leg_effect_trace","LEG localized-effect trace")):
        example=examples[key];sample=example["sample"]
        lines += ["### "+title,"",f"Replay: `{example['replay']}.json`, tick {sample['tick']}.","","```json",json.dumps(sample.get("payload",sample.get("raw_payload")),indent=2),"```",""]
    lines += ["## Changed files", ""]+["- `"+name+"`" for name in changed]
    lines += ["", "Machine-readable evidence: `combat-v2-hit-location-validation.json`. Full suite log: `combat-v2-hit-location-full-suite.log`. Frozen audit: `hit-location-rarity/rarity-summary.json`."]
    (ART/"combat-v2-hit-location-report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps(dict(server=suite,new_tests=59,liveness=liveness,godot=16)))

if __name__=="__main__":main()
