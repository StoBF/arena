"""Read-only evaluation of all 62 frozen, unscripted hit-location replays."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.services.combat_v2 import trauma_config as C
from app.services.combat_v2.trauma_pressure import pressure

ROOT = Path(__file__).resolve().parents[2] / "artifacts"
OUT = ROOT / "trauma-shadow"


def percentile(values, q):
    values = sorted(values)
    if not values:
        return 0
    position = (len(values) - 1) * q
    lo = int(position)
    return round(values[lo] + (values[min(lo + 1, len(values) - 1)] - values[lo]) * (position - lo), 6)


def distribution(rows):
    values = [r["trauma_added"] for r in rows]
    return dict(trauma_events=len(values), trauma_total=round(sum(values), 6),
                trauma_mean=round(sum(values) / max(1, len(values)), 6),
                **{f"trauma_p{q}": percentile(values, q / 100) for q in (50, 75, 90, 95, 99)},
                max_single_hit_trauma=max(values, default=0))


def rows_from_replay(data, name):
    actors = {a["combatant_id"]: a for a in data["initial_state"]["participants"]}
    events = data["events"]
    for i, e in enumerate(events):
        p = e["payload"]
        if e["event_type"] != "DAMAGE" or not p.get("hit_zone") or p.get("amount", 0) <= 0:
            continue
        target = e["target_ids"][0]
        following = []
        for f in events[i + 1:]:
            if f["tick"] != e["tick"] or f["event_type"] in {"DAMAGE", "ATTACK", "ATTACK_START"}:
                break
            if f["actor_combatant_id"] == e["actor_combatant_id"] and target in f["target_ids"]:
                following.append(f)
        impact = next((f["payload"] for f in following if f["event_type"] == "HIT_REACTION"), {})
        knocked = any(f["event_type"] == "KNOCKDOWN" for f in following)
        a = actors[target]
        # Frozen fixtures have no trauma extension perks; record existing resistance.
        result = pressure(damage=p["amount"], max_hp=a["max_hp"], zone=p["hit_zone"],
                          impact_ratio=impact.get("impact_ratio", 0), knockdown=knocked,
                          outcome=p["outcome"], armor=p["zone_armor_multiplier"],
                          armor_impact=p["zone_armor_impact_resistance_multiplier"],
                          resistance=a.get("trauma_resistance_pct", 0) / 100)
        yield dict(battle=name, battle_size="1v1" if len(actors) == 2 else "5v5",
                   tick=e["tick"], seq=e["seq"], target=target, zone=p["hit_zone"],
                   variant=p.get("attack_variant", "skill"), armor=p["zone_protection"],
                   blocked=p["outcome"] != "hit", critical=p["is_critical"],
                   living=p["remaining_hp"] > 0, final_damage=p["amount"],
                   impact_ratio=impact.get("impact_ratio", 0), knockdown=knocked, **result)


def compare(rows, thresholds):
    state = defaultdict(float)
    severity = defaultdict(int)
    crossings = []
    for row in rows:
        key = (row["battle"], row["target"], row["zone"])
        state[key] = min(C.TRAUMA_CAP, state[key] + row["trauma_added"])
        level = sum(state[key] >= t for t in thresholds)
        if row["living"] and level > severity[key]:
            crossings.append(dict(row, severity=C.SEVERITIES[level - 1], previous_level=severity[key]))
            severity[key] = level
    counts = Counter(r["severity"] for r in crossings)
    grouped = {}
    for field in ("zone", "variant", "armor", "blocked", "critical"):
        grouped[field] = {str(value): dict(Counter(r["severity"] for r in crossings if r[field] == value))
                          for value in sorted({r[field] for r in rows}, key=str)}
    return dict(thresholds=thresholds, transitions_by_severity=dict(counts),
                candidate_minor_injuries=counts["MINOR"], candidate_moderate_injuries=counts["MODERATE"],
                candidate_severe_injuries=counts["SEVERE"], by=grouped,
                transitions_per_1000_damaging_hits=1000 * len(crossings) / max(1, len(rows)),
                injuries_per_battle={size: sum(r["battle_size"] == size and r["previous_level"] == 0 for r in crossings)
                    / max(1, len({r["battle"] for r in rows if r["battle_size"] == size})) for size in ("1v1", "5v5")},
                crossings=crossings)


def main():
    if OUT.exists() and any(OUT.iterdir()):
        raise RuntimeError("Refusing to overwrite the frozen shadow audit")
    OUT.mkdir(exist_ok=True)
    paths = sorted((ROOT / "hit-location-validation").glob("roles-*.json")) + sorted((ROOT / "hit-location-validation").glob("armor-demo-*.json"))
    assert len(paths) == 62
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    rows = [r for p in paths for r in rows_from_replay(json.loads(p.read_text()), p.stem)]
    summary = {}
    for group, subset in (("unbiased", [r for r in rows if r["battle"].startswith("roles-")]),
                          ("armor", [r for r in rows if r["battle"].startswith("armor-")])):
        summary[group] = dict(distribution(subset),
            trauma_by_zone={z: distribution([r for r in subset if r["zone"] == z]) for z in C.ZONES},
            by={field: {str(value): distribution([r for r in subset if r[field] == value])
                        for value in sorted({r[field] for r in subset}, key=str)}
                for field in ("variant", "armor", "blocked", "critical")},
            candidates={name: compare(subset, thresholds) for name, thresholds in C.CANDIDATE_THRESHOLDS.items()})
    assert hashes == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (OUT / "rows.json").write_text(json.dumps(rows, indent=2))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
    (OUT / "source-hashes.json").write_text(json.dumps(hashes, indent=2))
    for group, s in summary.items():
        print(group, {k: v for k, v in s.items() if k not in {"by", "candidates", "trauma_by_zone"}})
        for name, candidate in s["candidates"].items():
            print(name, {k: v for k, v in candidate.items() if k not in {"by", "crossings"}})


if __name__ == "__main__":
    main()
