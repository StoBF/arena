"""Private v2 curriculum. No data from other students, terminal battles or a client's declarations."""
from __future__ import annotations

from functools import lru_cache
from types import SimpleNamespace
from app.services.combat_v2.dodge_policy import (
    CAPABILITY, MAJOR, TIMED_SCHEMA, TIMED_FEATURES, TIMED_METHOD, RULESET, THRESHOLDS,
    MIN_CONTEXT_TRIALS, MIN_CONTEXT_SAVES, TIMED_CELLS, digest,
)

EXERCISE = "visible_dodge_1v1_v2"
CONTROL = "contact"
ARMS = {"heavy":"rule", "hook":"rule_hook", "always":"explore", "contact":"rule_contact"}


def lesson_protocol(snapshot, retry=0):
    """The immutable version and complete personal projection determine the curriculum.

    A lesson that met too few openings is not delivered. The same seeds would meet
    the same openings for ever, so each repeat practises on new ones. Zero keeps the
    original plan byte for byte.
    """
    from app.services.combat_v2.dodge_learning import protocol
    plan = protocol()
    scope = digest([EXERCISE, snapshot, retry] if retry else [EXERCISE, snapshot])
    # Each pool uses its own role/stat projection; the same short
    # layouts prevent the distance stratum from being an outcome label.
    for index, row in enumerate(plan["episodes"]):
        seed = digest([scope, row["split"], index])[:24]
        cell = index % 8
        pool = ("train","selection","sealed").index(row["split"])
        pattern = ("outside" if cell == 7 else "approach" if cell == 6 else
                   "step" if cell >= 3 else "contact")
        gap = (1150 if pattern == "outside" else 175 + int(seed[:2],16)%71 if pattern == "approach"
               else 137 + int(seed[:2],16)%35 if pattern == "step" else 120 + int(seed[:2],16)%11)
        row.update(seed=seed,coach_pool=pool,pattern=pattern,distance=gap,
                   offset=(index//2)%97-48,reverse=bool(index%2))
    plan.update(schema="dodge_protocol_v2",exercise=EXERCISE,feature_schema=TIMED_FEATURES,method=TIMED_METHOD,
                scope=scope,comparator=CONTROL,minimum_cell=MIN_CONTEXT_TRIALS,
                minimum_saves=MIN_CONTEXT_SAVES,minimum_timing_support=4,thresholds=list(THRESHOLDS),
                selection_rule="strictly greater selection utility, otherwise prefer the more conservative threshold",
                sampling="personal mirrored melee and first-step openings, coach windup tick 0 or 1. Variant preview only; no effect or resolution selection. Include unfiltered near and distant controls.",
                rationale="one lucky save is insufficient; ignore the largest observed gain in each cell. Require independent promotion evidence, positive paired lower limits versus normal defense and the development rule, and support for both timing strata.")
    if retry:
        plan["retry"] = retry
    return plan


@lru_cache(maxsize=24)
def coach(pool, stepping, hid, uid):
    """Rostered system opponents; only public basic actions, no learner state."""
    from app.services.combat_v2.hero_profile import preview_snapshot
    hero = SimpleNamespace(id=hid,owner_id=uid,name="Coach",primary_role="STRIKER" if stepping else "VANGUARD",
        secondary_role=None,stats=SimpleNamespace(health=100,stamina=100,defense=10,
        vision=10+pool,speed=(34 if stepping else 9)+pool,agility=(26 if stepping else 12)+pool,
        luck=5,willpower=5),hero_generation_level=1,current_hp=140,max_hp_override=None,
        equipment_items=[],skills=[],perks=[],tags=[])
    return preview_snapshot(hero,RULESET)


def fit(rows,hero_id,training_digest,threshold,protocol_digest):
    """Only matched training pairs contribute. No sharing between variants, timing cells or heroes."""
    from app.services.combat_v2.dodge_learning import paired_gain
    groups = {key:[] for key in TIMED_CELLS}
    for row in rows:
        if not row["valid"] or not row["base"]["eligible"] or not row["explore"]["attempts"]:
            continue
        treated = row["explore"]
        view = treated["detail"]["view"]
        key = f"{view['variant']}:{view['ticks_to_contact']}"
        groups[key].append((paired_gain(row["base"],treated),treated["confirmed"]))
    table={}
    for key,pairs in groups.items():
        if not pairs:
            continue
        gains = [v for v,_ in pairs]
        # Leave the best example out and shrink towards ordinary defense.
        score = (sum(gains) - max(gains)) / (len(gains)-1+8)
        table[key] = dict(n=len(pairs),saves=sum(s for _,s in pairs),
                          threshold=threshold,score=round(score,6))
    result=dict(schema=TIMED_SCHEMA,hero_id=hero_id,capability=CAPABILITY,semantic_major=MAJOR,
                features=TIMED_FEATURES,method=TIMED_METHOD,ruleset=RULESET,training_digest=training_digest,
                protocol_digest=protocol_digest,parent_revision=0,parameters=table)
    result["checksum"]=digest(result)
    return result


def promotion(rows, gains, plan):
    observed = [r["base"]["detail"] for r in rows if r["split"]=="sealed" and r["valid"] and r["base"]["eligible"]]
    timing = [sum(v["active_tick"]-v["opportunity_tick"]==k for v in observed) for k in (0,1)]
    selected = sum(r["base"]["eligible"] for r in rows if r["split"]=="selection" and r["valid"])
    return (selected > 0 and min(timing) >= plan["minimum_timing_support"]
            and all(v["ci95"] is not None and v["ci95"][0] > 0 for v in gains.values()))


def legacy_support(artifact, rows):
    """A veto, never an award. Evaluate only the original learner's training prefix.

    V1 aggregated both timing strata. Its positive variant score by itself
    cannot authorize spending at a timing never seen in that hero's practice.
    No opponent, live match, selection or holdout outcome is used here.
    """
    from app.services.combat_v2.dodge_learning import TRAIN, paired_gain
    from app.services.combat_v2.dodge_policy import SCHEMA
    if (artifact["schema"] != SCHEMA or not isinstance(rows, list) or len(rows) != TRAIN
            or digest(rows) != artifact["training_digest"]):
        return []
    groups = {key: [] for key in TIMED_CELLS}
    for row in rows:
        if row["split"] != "train":
            return []
        base, active = row["base"], row["explore"]
        if not row["valid"] or base["eligible"] != 1 or active["attempts"] != 1:
            continue
        sample = active["detail"]
        view = sample["view"]
        key = f"{view['variant']}:{view['ticks_to_contact']}"
        if key not in groups or sample["attack_seq"] != base["detail"]["attack_seq"]:
            continue
        gain = paired_gain(base, active)
        saved = (active["confirmed"] == 1 and sample["outcome"]["causal"]
                 and base["detail"]["outcome"]["event"] == "DAMAGE" and gain > 0)
        groups[key].append((gain, saved))
    allowed = []
    for key, pairs in groups.items():
        if len(pairs) < MIN_CONTEXT_TRIALS or sum(saved for _, saved in pairs) < MIN_CONTEXT_SAVES:
            continue
        gains = [value for value, _ in pairs]
        if (sum(gains) - max(gains)) / (len(gains) - 1 + 8) > max(THRESHOLDS):
            allowed.append(key)
    return sorted(allowed)
