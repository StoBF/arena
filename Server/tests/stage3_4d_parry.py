"""Two inspected 3.4C paths, not a component of the prospective decision rule.

No preview is used to request an action. Cross-key checks run on detached
copies after real combat; no live sequence, RNG state or replay is changed.
"""
from collections import Counter
from copy import copy, deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "artifacts/stage3_4c-20261220-1229"
PINS = {
    "changes.json": "4feb10aa74bd48efb8522214c5637b7db4d16199731a1ae55df67cf0d87e173c",
    "verification.json": "c6c1cf03fe2a9a27e97115b410d9fd7e9838eee343427929126dad9fc1204f5f",
    "learning_evidence.json": "c849d905caf59ca4af9c50c5c7a33e8cc71ba148614b0430718454c02cfd3c80",
}
# old id, observed own windup, contact, variant, opponent decision tick
TARGETS = (("untouched:019", 12, 16, "heavy", 14), ("untouched:005", 16, 20, "hook", 18))
ORDER = ("bare", "00", "01", "11", "restore")
EVENT = "seq tick actor kind targets reason amount variant zone effect".split()
STAMP = "events terminal rng ticks order event_count win incoming outgoing dodge_sta score".split()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(obj):
    return _sha(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())


def _checked(name):
    raw = (OLD / name).read_bytes()
    if _sha(raw) != PINS[name]:
        raise ValueError(f"3.4C drift: {name}")
    return json.loads(raw)


def _records():
    changes = _checked("changes.json")
    verification = _checked("verification.json")
    original = _checked("learning_evidence.json")
    protocol = original["protocol"]
    assert _digest(protocol) == original["protocol_sha256"] == verification["protocol_sha256"]
    assert PINS["learning_evidence.json"] == verification["evidence_sha256"]
    assert _digest(original["census"]) == protocol["census_sha256"]
    for path, sha in {**protocol["sources"], **changes["added_offline"]}.items():
        if path.startswith("Server/app/services/combat_v2/") or path.startswith("Server/tests/stage3"):
            assert _sha((ROOT / path).read_bytes()) == sha, path
    records = []
    for key, start, due, variant, decision in TARGETS:
        case, = [c for c in original["cases"] if c["id"] == key]
        spec, = [c for c in protocol["cases"] if c["id"] == key]
        assert spec["kind"] == "short" and _digest(spec["initial"]) == spec["input"]
        assert all(spec[k] == case[k] for k in ("input", "battle", "snapshot", "seed", "own", "enemy"))
        rows = {name: case["arms"][case["aliases"].get(name, name)] for name in ("00", "01", "11")}
        meta = dict(spec=spec, reference=case["reference"], aliases=case["aliases"],
                    focus=[case["own"], case["enemy"], "ordinary", variant, start, due],
                    decision=decision, original={k: {s: r[s] for s in STAMP} for k, r in rows.items()})
        records.append((meta, rows))
    return protocol, records


def plan():
    protocol, records = _records()
    return dict(inspected_only=True, prior=PINS, protocol_sha256=_digest(protocol),
                inputs=[m for m, _ in records], requests=list(ORDER), short=len(ORDER)*len(TARGETS), ticks=48,
                match="source,target,type,variant,windup,due; unique per arm, no event-index alignment",
                comparison="3.4C 01 vs 11, first skip vs pay at contact. Not the 3.4D readiness rule. "
                           "Check first event, decision, resource, intervening mechanics, parry and hit domains.",
                test="Native preview on post-battle detached copies with both keys resolving to the same "
                     "observation time; vary only the detached attack_start_seq; no branch credit.",
                columns={**protocol["columns"], "event": EVENT},
                sources=["Server/app/services/combat_v2/" + x for x in (
                    "parry_runtime.py:66", "parry_runtime.py:88", "parry_runtime.py:220", "guard_runtime.py:228",
                    "parry_config.py:1", "hit_location_runtime.py:56", "damage_resolution.py:654",
                    "chain_runtime.py:105", "simulation_kernel.py:495")])


def _match_key(row):
    return (row[3], row[4], row[15], row[5], row[1], row[2])


def _unique(rows):
    index = {_match_key(r): r for r in rows}
    if len(index) != len(rows):
        raise ValueError("ambiguous semantic ATTACK_START identity")
    return index


def _event(e):
    data = e["payload"]
    return [e["seq"], e["tick"], e["actor_combatant_id"], e["event_type"], e["target_ids"],
            data.get("reason"), data.get("amount"), data.get("attack_variant"),
            data.get("hit_zone"), data.get("effect_type")]


def _snapshot(context, actor, source):
    """Observe the coach immediately before choose_parry, after normal guard."""
    from app.services.combat_v2 import guard_runtime as guard, parry_runtime as parry
    attack = parry.incoming_attack(source)
    seen = actor.parry_observed.get(str(attack["seq"]))
    roll, willingness = guard.defense_preference(context, actor, source, attack["variant"], attack["started_tick"])
    view = dict(actor=actor.snapshot.combatant_id, attack=attack, tick=context.current_tick,
                seen=seen, delay=parry.reaction_delay(actor), sta=actor.stamina, cap=actor.snapshot.stamina_base,
                hp=actor.hp, max_hp=actor.snapshot.max_hp, posture=actor.posture_current, posture_max=actor.posture_max,
                agility=actor.snapshot.agility_base, stance=actor.snapshot.order_stance, role=actor.snapshot.primary_role,
                injuries=dict(actor.injuries), last_defense=[actor.last_defense_tick, actor.last_defense_outcome],
                phase=actor.attack_phase, recovery=actor.attack_recovery_until_tick,
                parry_until=actor.parry_cooldown_until_tick, guard_active=actor.guard_active,
                facing=actor.facing_deg, front=parry.front_arc(source, actor), contact=parry.contact(context, source, actor),
                visible=source.snapshot.combatant_id in actor.visible_target_ids,
                positions=[actor.position_x_cm, actor.position_z_cm, source.position_x_cm, source.position_z_cm],
                guard_roll=roll, guard_weight=willingness,
                veto=parry.unavailable_reason(context, actor, source, attack),
                preview=parry.preview_parry_decision(context=context, actor=actor, source=source))
    # The arena is only queried for line of contact; do not copy any live
    # context, listeners, event stream, RNG object or private agent closures.
    env = SimpleNamespace(current_tick=context.current_tick, seed_fingerprint=context.seed_fingerprint,
                          arena_runtime=context.arena_runtime)
    return view, (env, deepcopy(actor), deepcopy(source))


def _detached(record, sequences):
    from app.services.combat_v2.parry_runtime import preview_parry_decision
    view, (env, defender, src) = record
    assert view["seen"] is not None
    # One timestamp for either index in BOTH trials. This is solely a unit
    # check of the deterministic inline key construction, not a game action.
    defender.parry_observed = {str(n): view["seen"] for n in sequences}
    results = []
    for seq in sequences:
        source = copy(src)
        source.attack_start_seq = seq
        check = preview_parry_decision(context=env, actor=defender, source=source)
        if seq == src.attack_start_seq:
            assert check == view["preview"]
        key = f"{env.seed_fingerprint}|{view['actor']}|{seq}|parry"
        raw = hashlib.sha256(key.encode()).digest()
        assert check["parry_roll"] == int.from_bytes(raw[:8], "big") / 2**64
        assert check["parry_timing_roll"] == int.from_bytes(raw[8:16], "big") / 2**64
        results.append(dict(key=key, sha256=raw.hex(), **check))
    return results

def _trace(initial, meta, name):
    from app.services.combat_v2 import simulation_kernel as kernel
    from tests import stage34c_kernel as previous
    native_parry, native_chain, native_project = kernel.choose_parry, kernel.choose_chain, previous.project
    key, case = tuple(meta["focus"]), dict(meta["spec"], reference=meta["reference"])
    captured, events, chains = [], [], []

    def observe_parry(*, context, actor):
        if context.current_tick == meta["decision"] and previous.ident(actor) == case["enemy"]:
            source = context.combatants_by_id[case["own"]]
            assert source.pending_basic_attack and source.attack_started_tick == key[4]
            captured.append(_snapshot(context, actor, source))
        return native_parry(context=context, actor=actor)

    def observe_chain(context, actor):
        answer = native_chain(context, actor)
        if answer is not None and answer["chain_roll"] is not None and context.current_tick <= meta["decision"]:
            token = f"{context.seed_fingerprint}|{previous.ident(actor)}|{actor.attack_start_seq}|chain"
            raw = hashlib.sha256(token.encode()).digest()
            assert answer["chain_roll"] == int.from_bytes(raw[:8], "big") / 2**64
            chains.append(dict(tick=context.current_tick, key=token, sha256=raw.hex(),
                               candidates=answer["chain_candidates"], selected=answer["chain_selected_variant"],
                               roll=answer["chain_roll"], willingness=answer["chain_willingness"]))
        return answer

    def observe_project(initial, sim, probe, witness, full):
        events.extend(e.model_dump(mode="json") for e in sim.events)
        return native_project(initial, sim, probe, witness, full)

    with patch.object(kernel, "choose_parry", observe_parry), patch.object(kernel, "choose_chain", observe_chain), \
            patch.object(previous, "project", observe_project):
        row = previous.run(initial, case, name)
    assert _digest(events) == row["events"]
    capture, = captured
    return row, events, capture, chains


def _random_inputs(meta, row, events):
    """Actual pre-impact inputs only; a parried strike has no direct roll."""
    spec = meta["spec"]
    locations = []
    for a in row["attacks"]:
        if a[6] is None or a[6] > meta["decision"] or a[7] != "DAMAGE":
            continue
        p = events[a[13]]["payload"]
        token = "|".join(map(str, (spec["seed"], spec["battle"], a[6], a[3], a[4], a[0], a[5], "hit_location")))
        raw = hashlib.sha256(token.encode()).digest()
        actual = int.from_bytes(raw[:8], "big") / 2**64
        if p.get("hit_zone_roll") is not None:
            assert abs(actual-p["hit_zone_roll"]) < 1e-10
        locations.append(dict(tick=a[6], seq=a[0], key=token, sha256=raw.hex(), roll=actual,
                              observed=p.get("hit_zone_roll"), zone=p.get("hit_zone"), damage=a[8]))
    return locations


def _compare(meta, runs):
    arms = ("01", "11")
    a, b = [runs[k][0] for k in arms]
    aa, bb = _unique(a["attacks"]), _unique(b["attacks"])
    first_seq, = {r["focal"][0] for r in (a, b)}
    focal = tuple(meta["focus"])
    sequences = [index[focal][0] for index in (aa, bb)]
    assert sequences[0] != sequences[1]
    matches = []
    for k in sorted(aa.keys() | bb.keys()):
        u, v = aa.get(k), bb.get(k)
        both = bool(u and v)
        eq = bool(both and u[9] and u[9:11] == v[9:11])
        matches.append(dict(signature=k, seq=[r[0] if r else None for r in (u, v)], same_hit=eq,
                            status="one_arm_only" if not both else "matched_hit" if eq else "unmatched_or_no_roll"))
    first = []
    for r in (a,b):
        x, = [f for f in r["frames"] if f[0] == first_seq and f[3] and f[12] == 0]
        first.append(x)
    assert first[0][:24] == first[1][:24] and first[0][24] == "baseline" and first[1][24] == "dodge"
    left, right = runs["01"][1], runs["11"][1]
    at = next(i for i, (x, y) in enumerate(zip(left, right)) if x != y)
    assert at == first[0][25] == first[1][25]
    assert _digest(left[:at]) == first[0][8] == first[1][8]
    assert right[at]["payload"]["reason"] == "dodge_attempt"
    differences = [dict(tick=x[0], actor=x[1], seq=[x[2],y[2]], key=[x[3],y[3]], reasons=[x[7],y[7]],
                        actionable=[x[4],y[4]]) for x, y in zip(a["draws"], b["draws"])
                   if x[:2] == y[:2] and x[0] <= meta["decision"] and x[3] != y[3]]
    data = {}
    for mode, seq in zip(arms, sequences):
        row, events, capture, chains = runs[mode]
        view = capture[0]
        assert view["attack"]["seq"] == seq and view["preview"]["parry_available"]
        test = _detached(capture, sequences)
        draw, = [q for q in row["draws"] if q[0] == meta["decision"] and q[2] == seq]
        assert draw[3] == test[arms.index(mode)]["sha256"]
        assert draw[5] == view["preview"]["parry_roll"] and draw[8] == view["preview"]["selected"]
        data[mode] = dict(
            stamp={k:row[k] for k in STAMP}, attacks=row["attacks"], defense=row["defense"],
            first_frame=first[arms.index(mode)], first_event=_event(events[at]), preview=view, detached=test,
            events_until_start=[_event(x) for x in events[at:seq]],
            events_until_decision=[_event(x) for x in events[seq:] if x["tick"] <= meta["decision"]],
            student_and_coach_end_ticks=[x for x in row["timeline"] if first[0][1] <= x[0] <= meta["decision"]],
            stamina=[x for x in row["flow"] if x[0] >= at and x[1] <= meta["decision"]],
            clipping=[x for x in row["clipping"] if first[0][1] <= x[0] <= meta["decision"]],
            parry_previews=[x for x in row["draws"] if first[0][1] <= x[0] <= meta["decision"]],
            hit_locations=_random_inputs(meta,row,events), chains=chains,
            intervening_counts=dict(Counter(x["event_type"] for x in events[at:seq])))
    l, r = data.values()
    assert all([x["selected"] for x in arm["detached"]] == [False, True] for arm in (l, r))
    assert l["preview"]["preview"]["parry_willingness"] == r["preview"]["preview"]["parry_willingness"]
    assert aa[focal][9] and not bb[focal][9] and bb[focal][18] == "parried"
    relevant_diff = [key for key, value in l["preview"].items()
                     if key not in ("attack", "preview") and r["preview"][key] != value]
    delta = Counter(r["intervening_counts"])
    delta.subtract(l["intervening_counts"])
    assert sum(delta.values()) == sequences[1]-sequences[0]
    return dict(id=meta["spec"]["id"], compared=arms, sequence=sequences, first_event_seq=at,
                first_parry_key_difference=differences[0], through_decision_parry_differences=differences,
                changes_in_parry_state_except_event_and_preview=relevant_diff,
                net_intervening_events={k:v for k,v in delta.items() if v},
                matches=matches, arms=data, detached_seq_alone_flips_selection=True,
                credit_for_later_parry=False, restored=True, bare_equivalent=True,
                other_controls={k:{field:val for field,val in runs[k][0].items() if field in STAMP}
                                for k in ("bare", "00", "restore")})


def run(emit, check):
    """Ten reserved short executions. emit one completed, hash-checked record per witness."""
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests import stage34c_kernel as previous
    _, records = _records()
    for meta, raw in records:
        spec = meta["spec"]
        runs = {}
        for label in ORDER:
            initial = InitialBattleState.model_validate(spec["initial"])
            assert _digest(initial.model_dump(mode="json")) == spec["input"]
            name = "00" if label == "restore" else label
            check()
            if name in ("bare", "00"):
                runs[label] = (previous.run(initial, spec, name),)
            else:
                runs[label] = _trace(initial, meta, name)
            row = runs[label][0]
            assert _digest(initial.model_dump(mode="json")) == spec["input"]
            reference = raw["00" if name == "bare" else name]
            fields = ("events", "ticks", "terminal") if name == "bare" else (
                *STAMP, "draws", "flow", "attacks", "defense", "timeline")
            assert all(row[k] == reference[k] for k in fields), (spec["id"], name)
        assert runs["00"][0] == runs["restore"][0]
        emit(_compare(meta, runs))
