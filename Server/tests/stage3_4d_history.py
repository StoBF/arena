"""Recount already inspected cadence evidence, including nonfocal attacks. No simulation."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

from tests import stage34c_census as history
from tests.stage34c_verify import verify as verify_c

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "artifacts/stage3_4c-20261220-1229"
CHANGES = "4feb10aa74bd48efb8522214c5637b7db4d16199731a1ae55df67cf0d87e173c"
ATTACK = "seq start due kind variant outcome damage cost sta_before".split()
FOCAL = ("id seq t T variant debit_early debit_11 damage_early damage_11 "
         "outcome_early outcome_11 hit_key roll prefix state rng").split()


def _read_previous():
    history._verify(C, {"changes.json": CHANGES})
    changes = history._read(C / "changes.json")
    pins = changes["added_artifacts"].copy()
    key = (C / "changes.json").relative_to(ROOT).as_posix()
    changes["added_artifacts"][key] = None
    encoded = json.dumps(changes, ensure_ascii=False, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == pins.pop(key)
    history._verify(ROOT, pins)
    history._verify(ROOT, changes["added_offline"])
    evidence = history._read(C / "learning_evidence.json")
    v = history._read(C / "verification.json")
    protocol = evidence["protocol"]
    assert history._digest(protocol) == evidence["protocol_sha256"] == v["protocol_sha256"]
    assert history._digest(evidence["census"]) == protocol["census_sha256"]
    assert v["evidence_sha256"] == pins[(C / "learning_evidence.json").relative_to(ROOT).as_posix()]
    # Two explicitly published post-run helper revisions. Verify both, not a blanket exception.
    current = protocol["sources"].copy()
    for path, pair in changes["initial_to_final_helpers"].items():
        old = v["post_run_helpers"][path]
        assert current[path] == pair[0] == hashlib.sha256(old["original_source"].encode()).hexdigest()
        assert old["after"] == pair[1] == changes["added_offline"][path]
        current[path] = pair[1]
    history._verify(ROOT, current)
    assert verify_c(evidence) == v["independent"]
    strike, dose, rows, inputs, earlier = history._prior()
    census = evidence["census"]
    assert earlier == census["pins"] == protocol["prior"]
    assert history._crosswalk(dose, rows, inputs) == census["matches"]
    return evidence, strike, dose, dict(archive={**pins, key: CHANGES},
        protocol=evidence["protocol_sha256"], census=protocol["census_sha256"],
        corrected_helpers=changes["initial_to_final_helpers"], source_count=len(current),
        links=earlier, checked=v["independent"]["checked"],
        note_uk="Хеші файлів, входів, протоколів і збережених квитанцій. Повних потоків подій у цих JSON немає; "
                "звірено їхні хеші між записами, а не відтворено бої.")


def _arm(case, name):
    seen = set()
    while name in case["aliases"]:
        assert name not in seen and name not in case["arms"]
        seen.add(name)
        name = case["aliases"][name]
    return case["arms"][name]


def _unpack(columns, rows):
    return [dict(zip(columns, row, strict=True)) for row in rows]


def _one(rows, **criteria):
    match, = [r for r in rows if all(r[k] == v for k, v in criteria.items())]
    return match


def _hit(meta, a):
    if a["event"] not in ("DAMAGE", "DODGE", "MISS"):
        assert a["roll"] is None
        return None
    parts = (meta["seed"], meta["battle"], str(a["due"]), a["actor"], a["target"],
             "basic", "basic", "", "hit")
    key = hashlib.sha256("|".join(parts).encode()).digest()
    assert round(int.from_bytes(key[:8], "big") / 2**64, 12) == a["roll"]
    return key.hex()


def _unit(meta, cohort, own, interval, attacks, proposals):
    own_rows = [a for a in attacks if a["actor"] == own]
    incoming = [a for a in attacks if a["target"] == own]
    assert len(own_rows) + len(incoming) == len(attacks) == len({x["seq"] for x in attacks})
    assert all(a["start"] <= b["start"] for a, b in zip(own_rows, own_rows[1:]))
    mapping = {z[12]: z for z in proposals if z[1] == own and z[12] is not None}
    assert len(mapping) == len(own_rows)
    for x in own_rows:
        z = mapping[x["seq"]]
        assert (z[0], z[3], z[10], z[11]) == (x["start"], x["kind"], x["variant"], x["cost"])
        x["sta_before"] = z[9]
    return dict(id=meta["id"], cohort=cohort, own=own, interval=interval, incoming=len(incoming),
                own_starts=[[a[k] for k in ATTACK] for a in own_rows],
                proposals=dict(Counter(z[3] for z in proposals if z[1] == own)),
                **{k:meta[k] for k in ("input", "battle", "seed", "snapshot", "events", "terminal")})


def _choice(unit, a, eligible, at_contact, prior, source, censored=False):
    T = a["due"]
    t = T - 1
    assert a["target"] == unit["own"] and a["variant"] in ("hook", "heavy") and a["kind"] != "counter"
    assert eligible in ([t], [t, T], [T])
    key = _hit(unit, a)
    result = dict(id=unit["id"], seq=a["seq"], actor=a["actor"], kind=a["kind"], variant=a["variant"],
                  start=a["start"], t=t, T=T, legal=eligible, result=a["outcome"], damage=a["damage"],
                  hit_key=key, roll=a["roll"], T_state=at_contact)
    if eligible == [T]:
        return dict(result, status="contact_only")
    # Only strictly prior, *own* public starts, not a decision at t or a later outcome.
    starts = _unpack(ATTACK, unit["own_starts"])
    past = [x for x in starts if x["kind"] != "counter" and x["start"] < t]
    last = past[-1] if past else None
    due = last["start"] + unit["interval"] if last and unit["interval"] else None
    result.update(last=last["seq"] if last else None, history_deadline=due, risk=due <= t if due else None,
                  previous_deadline=prior, diagnostic=prior <= t if prior is not None else None, diagnostic_source=source)
    if censored:
        assert not at_contact and not key and a["outcome"] == "truncated"
        return dict(result, status="censored")
    assert key and at_contact and at_contact["tick"] == T
    if T in eligible:
        assert at_contact["dodge"]
        return dict(result, status="retained")
    # A missing callback alone is NOT evidence that a legal dodge closed.
    paid = _one(starts, start=t)
    assert paid["kind"] == "ordinary" and paid["cost"] <= paid["sta_before"]
    assert at_contact["phase"] == "startup" and not at_contact["dodge"]
    assert at_contact["visible"] and not at_contact["guard"] and not at_contact["parry"]
    assert at_contact["recovery_until"] > T and at_contact["sta"] >= 12
    assert at_contact["own_seq"] == paid["seq"]
    return dict(result, status="closed", cause="own_startup", strike=paid)


def _duels(census, strike, dose, supplementary):
    units, choices = [], []
    for item in (*history._strike_data(strike), *history._dose_data(dose)):
        key, fixture, own, raw, frames, trace, proof, aliases, track = item
        room = _one(census["duels"], id=key)
        rebuilt, _ = history._duel(*item)
        assert rebuilt == room and room["learner"] == own and room["battle"] == trace["battle"]
        assert room["trace_key"] == track and room["input"] == fixture["input"]
        assert all(room[k] == proof[k] for k in ("events", "terminal", "rng"))
        attacks = [dict(x, start=x["tick"], event=x.get("result_event"), roll=x.get("hit_roll")) for x in raw]
        interval = trace["actors"][own]["profile_interval"]
        assert all(interval >= x["startup"] + x["active_ticks"] + x["recovery"]
                   for x in attacks if x["actor"] == own and x["kind"] != "counter")
        u = _unit(room, "duels", own, interval, attacks, trace["proposals"])
        u.update(side=room["spec"]["side"], trace=track, order=room["order"], spec=room["spec"])
        units.append(u)
        dup = supplementary.get(key)
        if dup:
            assert all(dup[k] == u[k] for k in ("input", "battle", "events", "terminal", "own"))
        for sample in room["choices"]:
            a = _one(attacks, seq=sample["seq"], target=own)
            assert a["contact"] == a["due"] and a["terminal_seq"] > a["seq"]
            hits = _unpack(strike["schemas"]["frames"], a["frames"])
            at = _one(hits, tick=a["due"])
            current = dict(tick=at["tick"], phase=at["own_phase"], recovery_until=at["own_recovery_exclusive"],
                           visible=at["visible"], guard=at["guard_active"], parry=at["parry"], sta=at["sta"],
                           dodge=at["dodge_choice_legal"], own_seq=at["own_previous_seq"])
            offered = [f[0] for f in sample["frames"]]
            t = a["due"] - 1
            deadline = source = None
            if t in offered:
                # The proposal ledger is a sparse series: it misses recovery-locked turns.
                prior = [pr for pr in trace["proposals"] if pr[1] == own and pr[0] == t-1]
                if prior:
                    pr, = prior
                    assert pr[3] in ("cadence", "positioning") and pr[12] is None
                    deadline, source = pr[6], "proposal:" + pr[3]
                if dup:
                    observed = _one(dup["timeline"], tick=t-1)["next_basic"]
                    assert deadline is None or observed == deadline
                    if deadline is None:
                        deadline, source = observed, "34c:00:" + dup["id"]
            row = _choice(u, a, offered, current, deadline, source)
            row.update(prefix=sample["prefix"], state=sample["state"], sta=sample["sta"])
            choices.append(row)
    return units, choices


def _paired_first(case, columns):
    before, after = (_arm(case, k) for k in ("early", "11"))
    first = before["focal"][0]
    if first is None:
        return None
    a = _one(_unpack(columns["attacks"], before["attacks"]), seq=first)
    t = a["policy_payment_tick"]
    if t is None:
        return None
    assert t == a["due"]-1
    # Sequence is branch-local: join by the full public offensive action, then check identity.
    b = _one(_unpack(columns["attacks"], after["attacks"]),
             **{k:a[k] for k in ("actor", "target", "type", "variant", "start", "due")})
    assert b["seq"] == after["focal"][0] and b["policy_payment_tick"] in (None, a["due"])
    u, v = (_one(_unpack(columns["frames"], r["frames"]), seq=s, tick=t)
            for r,s in ((before,a["seq"]), (after,b["seq"])))
    assert u["legal"] and v["legal"] and all(u[k] == v[k] for k in ("prefix", "state", "rng"))
    assert a["hit_key"] and (a["hit_key"], a["hit_roll"]) == (b["hit_key"], b["hit_roll"])
    return [case["id"], first, t, a["due"], a["variant"], t, b["policy_payment_tick"], a["damage"],
            b["damage"], a["outcome"], b["outcome"], a["hit_key"], a["hit_roll"], u["prefix"], u["state"], u["rng"]]


def _short(evidence):
    units, choices, paired, supplementary = [], [], [], {}
    cols = evidence["protocol"]["columns"]
    for spec, case in zip(evidence["protocol"]["cases"], evidence["cases"], strict=True):
        baseline = _arm(case, "00")
        initial = spec["initial"]
        assert history._digest(initial) == spec["input"] == case["input"]
        assert all(case[k] == spec[k] for k in ("id", "own", "enemy", "battle", "snapshot", "seed", "side", "intervals"))
        assert initial["battle_uuid"] == case["battle"] and initial["seed_fingerprint"] == case["seed"]
        assert initial["snapshot_checksum"] == case["snapshot"]
        timeline = _unpack(cols["timeline"], baseline["timeline"])
        own = case["own"]
        meta = dict(case, events=baseline["events"], terminal=baseline["terminal"])
        if case["kind"] == "full":
            assert all(baseline[k] == case["proof"][k] for k in ("events", "terminal", "rng"))
            supplementary[case["prior"]] = dict(meta, timeline=timeline)
            continue
        assert [x["tick"] for x in timeline] == list(range(48))
        me = _one(initial["participants"], combatant_id=own)
        assert me["basic_attack_interval_ticks"] == case["intervals"][0]
        attacks = [dict(x, kind=x["type"], event=x["result_kind"], roll=x["hit_roll"])
                   for x in _unpack(cols["attacks"], baseline["attacks"])]
        u = _unit(meta, case["cohort"], own, me["basic_attack_interval_ticks"], attacks, baseline["proposals"])
        u.update(side=case["side"], profile=history._digest(me), hero=me["hero_id"], order=baseline["order"])
        units.append(u)
        frames = _unpack(cols["frames"], baseline["frames"])
        offers = [f for f in frames if f["legal"]]
        assert len({f["seq"] for f in offers}) == baseline["ledger"]["opportunities"]
        for seq in sorted({f["seq"] for f in offers}):
            a = _one(attacks, seq=seq, target=own)
            allowed = [x for x in offers if x["seq"] == seq]
            assert all(x["decision"] == "baseline" and x["visible"] and not x["vetoes"] for x in allowed)
            offered = [x["tick"] for x in allowed]
            t, T = a["due"]-1, a["due"]
            previous = timeline[t-1]["next_basic"] if t in offered else None
            current = None
            if T <= 47:
                end = _one(frames, seq=seq, tick=T)
                actor = timeline[T-1]  # Evidence of cause, never a prediction input.
                current = dict(tick=T, visible=end["visible"], phase=actor["phase"], sta=end["sta"],
                               recovery_until=actor["recover"], dodge=end["dodge_ok"], guard=actor["guard"],
                               parry=end["parry_veto"] or bool(end["parity_target"]), vetoes=end["vetoes"],
                               own_seq=next((x["seq"] for x in attacks if x["actor"]==own and x["start"]==t), None))
                if T not in offered:
                    assert "committed" in end["vetoes"] and "recovery" in end["vetoes"]
            else:
                assert T == 48 and offered == [47] and not any(x["tick"] == T for x in frames)
            row = _choice(u, a, offered, current, previous, "34c:timeline" if previous is not None else None, T > 47)
            row.update(prefix=allowed[0]["prefix"], state=allowed[0]["state"], sta=allowed[0]["sta"],
                       first_focal=seq == baseline["focal"][0], past_focal_horizon=T > 35)
            choices.append(row)
        pair = _paired_first(case, cols)
        if pair:
            paired.append(pair)
    return units, choices, paired, supplementary


def _summary(units, choices):
    rows = [r for r in choices if r["id"] in {u["id"] for u in units}]
    early = [r for r in rows if r["status"] != "contact_only"]
    counts = Counter(r["status"] for r in rows)
    confusion = {}
    for predictor in ("risk", "diagnostic"):
        labels = Counter()
        for r in early:
            if r["status"] == "censored":
                labels["censored"] += 1
            elif r[predictor] is None:
                labels["unknown"] += 1
            else:
                labels[("TP" if r[predictor] else "FN") if r["status"] == "closed"
                       else ("FP" if r[predictor] else "TN")] += 1
        confusion[predictor] = {k:labels[k] for k in ("TP","TN","FP","FN","unknown","censored")}
    return dict(n=len(units), incoming=sum(u["incoming"] for u in units), choices=len(rows), early=len(early),
                status=dict(counts), confusion=confusion, prior_deadline_source=dict(Counter(r["diagnostic_source"] for r in early)),
                equal_deadlines=sum(r["history_deadline"] == r["previous_deadline"] for r in early),
                closure_damage=sum(r["damage"] for r in early if r["status"] == "closed"),
                zero_choices=[u["id"] for u in units if not any(r["id"]==u["id"] for r in rows)],
                after_focal_window=sum(r.get("past_focal_horizon", False) for r in early))


def _alternative(units):
    # A realized commit is a conservative witness, not a count of all rejections.
    result = {}
    for group, chosen in (("duels", True), ("short", False)):
        kinds, options, outcomes = Counter(), Counter(), Counter()
        by_unit = {}
        for u in units:
            if (u["cohort"] == "duels") != chosen:
                continue
            attacks = _unpack(ATTACK, u["own_starts"])
            kinds.update(a["kind"] for a in attacks)
            outcomes.update(a["outcome"] for a in attacks)
            multi = 0
            for i, current in enumerate(attacks):
                if current["kind"] != "chain":
                    continue
                assert i and attacks[i-1]["outcome"] == "hit"
                prior = attacks[i-1]["variant"]
                assert prior in ("jab", "cross") and current["sta_before"] >= 8
                assert prior == "jab" or current["variant"] == "hook"
                if prior == "jab":
                    options[current["variant"]] += 1
                    multi += 1
            by_unit[u["id"]] = multi
        result[group] = dict(own_starts=sum(kinds.values()), kinds=dict(kinds), outcomes=dict(outcomes),
            three_options=sum(options.values()), selected=dict(options), multi_by_unit=by_unit)
    return result


def collect():
    if not __debug__:
        raise ValueError("assertions required")
    evidence, strike, dose, pins = _read_previous()
    small, short_choices, paired, extra = _short(evidence)
    full, full_choices = _duels(evidence["census"], strike, dose, extra)
    units, choices = full + small, full_choices + short_choices
    assert len(full) == 30 and len(small) == 160
    assert len({r["id"] for r in units}) == len(units)
    assert len({(r["id"],r["seq"]) for r in choices}) == len(choices)
    assert len(paired) == 13 and all(x[7] == x[8] for x in paired)
    summary = {k:_summary(rows, choices) for k,rows in [("duels",full),("short",small),
        ("control",[x for x in small if x["cohort"]=="control"]),
        ("untouched",[x for x in small if x["cohort"]=="untouched"]), ("all",units)]}
    return dict(pins=pins, columns=dict(own_starts=ATTACK, early_vs_11=FOCAL),
                units=units, choices=choices, early_vs_11=paired, summary=summary, alternative=_alternative(units),
                interpretation_uk="Усі входи вже досліджені. Одиниця — id + input + battle + own; seq локальний. "
                    "Прогноз за строго попереднім власним базовим стартом. T_state — перевірка наслідку, не ознака. "
                    "У 3.4C early спрацьовувала на першій загрозі тільки за такт без резервного рішення на контакті. "
                    "Кількість серій із трьома доступними варіантами — нижня межа за реально оплаченими продовженнями.")
