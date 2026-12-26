"""Recount Stage 3.4C from *one* exported JSON file. No runner or app imports.

    python -B stage34c_verify.py path/to/learning_evidence.json

Serialized event numbers are scoped to a single branch. They are never used
to identify the "same" threat across changed histories.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import median
import sys


def _sha(data):
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def _census(c):
    """Derive adjacency in *all* incoming attacks, not only in the legal list."""
    duels = c["duels"]
    assert len(duels) == len({r["battle"] for r in duels}) == len({r["id"] for r in duels})
    pairs, variants, outcomes, zero = {}, Counter(), Counter(), []
    incoming = choices = with_pair = nframes = 0
    for duel in duels:
        rows = [dict(zip(c["incoming_columns"], raw, strict=True)) for raw in duel["incoming"]]
        incoming += len(rows)
        learner = duel["learner"]
        assert learner in duel["order"] and len(set(duel["order"])) == 2
        assert all(r["target"] == learner and r["actor"] in duel["order"] and r["actor"] != learner for r in rows)
        assert [r["seq"] for r in rows] == sorted({r["seq"] for r in rows})
        eligible = {x["seq"]: x for x in duel["choices"]}
        assert len(eligible) == len(duel["choices"])
        if not eligible:
            zero.append(duel["id"])
        with_pair += len(eligible) >= 2
        choices += len(eligible)
        previous = None
        for i, attack in enumerate(rows):
            outcomes[attack["outcome"]] += 1
            decision = eligible.pop(attack["seq"], None)
            if decision is None:
                continue
            nframes += len(decision["frames"])
            assert decision["debit"] is None and decision["frames"][0][:2] == [decision["tick"], decision["sta"]]
            assert decision["tick"] == min(f[0] for f in decision["frames"])
            assert attack["due"] - decision["tick"] in (0, 1)
            assert attack["due"] == attack["contact"] and attack["terminal_seq"] > attack["seq"]
            assert decision["sta"] >= 12 and attack["variant"] in ("hook", "heavy")
            variants[attack["variant"]] += 1
            if previous:
                j, prior, first = previous
                pairs[duel["id"], prior["seq"], attack["seq"]] = (
                    attack["due"] - prior["due"], decision["tick"] - first["tick"], i - j - 1, decision["sta"])
            previous = (i, attack, decision)
        assert not eligible
    assert len(pairs) == len(c["pairs"])
    assert pairs == {(p["id"], p["first"], p["second"]):
                     (p["due_gap"], p["decision_gap"], p["between"], p["sta2"]) for p in c["pairs"]}
    assert len({(m["room"], m["arm"]) for m in c["matches"]}) == len(c["matches"]) == 18
    for m in c["matches"]:
        d, = [r for r in duels if r["battle"] == m["battle"]]
        assert m["learner"] == d["learner"] and m["seed"] == d["seed"]
        assert m["stage33"] == m["stage34b"] and d["input"] == m["stage33"]["input"]
        if m["arm"] == "ordinary":
            assert all(d[k] == m["stage33"][k] for k in ("events", "terminal", "rng"))
    gaps = [p[0] for p in pairs.values()]
    decision_gaps = [p[1] for p in pairs.values()]
    result = dict(duels=len(duels), incoming=incoming, choices=choices, variants=dict(variants),
                  pairs=len(pairs), with_choice=len(duels)-len(zero), with_pair=with_pair,
                  immediate=sum(p[2] == 0 for p in pairs.values()), low=sum(12 <= p[3] < 18 for p in pairs.values()),
                  min_gap=min(gaps), median_gap=median(gaps), decision_frames=nframes, outcomes=dict(outcomes),
                  min_decision_gap=min(decision_gaps), median_decision_gap=median(decision_gaps),
                  duels_immediate=len({k[0] for k, p in pairs.items() if not p[2]}),
                  duels_low=len({k[0] for k, p in pairs.items() if 12 <= p[3] < 18}))
    for k, v in result.items():
        assert c["summary"][k] == v, k
    assert sorted(zero) == sorted(c["summary"]["zero"])
    return dict(**result, zero=sorted(zero), crosswalk=len(c["matches"]),
                rates={f"{k}/{d}": result[k] / result[d] for k, d in (
                    ("with_choice", "duels"), ("with_pair", "duels"), ("choices", "incoming"),
                    ("pairs", "choices"), ("immediate", "choices"), ("low", "pairs"),
                    ("duels_low", "duels"), ("low", "incoming"), ("low", "choices"),
                    ("duels_immediate", "duels"), ("immediate", "incoming"), ("immediate", "pairs"))})


def _close(x, y):
    # This tolerates binary arithmetic noise, not 3-decimal presentation events.
    return isclose(x, y, rel_tol=0, abs_tol=1e-10)


def _check_branch(case, name, branch, counts):
    own, enemy = case["own"], case["enemy"]
    assert own != enemy
    sta = case["initial_sta"]
    paid = {}
    for seq, tick, cid, reason, delta, before, after, offered in branch["flow"]:
        if cid != own:
            assert cid == enemy
            continue
        assert _close(sta, before) and _close(after - before, delta)
        assert 0 <= after <= case["cap"]
        if delta > 0:
            assert offered > 0 and _close(min(case["cap"], before + offered), after)
            counts["clipped_credits"] += before + offered > case["cap"]
        if reason == "dodge_attempt":
            assert tick not in paid and _close(delta, -6)
            paid[tick] = seq
        counts["learner_flows"] += 1
        sta = after
    assert _close(sta, branch["end_sta"]) and branch["dodge_sta"] == 6 * len(paid)
    for t, actor, seq, key, applicable, roll, timing, *_ in branch["draws"]:
        h = sha256(f"{case['seed']}|{actor}|{seq}|parry".encode()).digest()
        assert h.hex() == key and int.from_bytes(h[:8], "big") / 2**64 == roll
        assert int.from_bytes(h[8:16], "big") / 2**64 == timing
        counts["parry_keys"] += 1
        counts["applicable_parry_keys"] += int(applicable)
    assert len({r[0] for r in branch["attacks"]}) == len(branch["attacks"])
    frames = {(f[0], f[1]): f for f in branch["frames"]}
    assert len(frames) == len(branch["frames"])
    for f in frames.values():
        if f[3]:
            assert f[2] >= 12 and f[4] == "no_guard" and not f[5] and f[1] >= f[10] and f[12] in (0, 1) and f[13]
            assert f[14] + f[15] <= f[1] and f[16] <= f[17]**2 and f[18] and f[19] and not f[21]
            assert f[1] >= f[20] and f[22] > f[23] and all(f[6:9])
    damage = Counter()
    for row in branch["attacks"]:
        seq, start, due, actor, target, variant, at, event, amount, key, roll, debit, hp = row[:13]
        assert {actor, target} == {own, enemy}
        assert 0 <= hp <= amount and (event == "DAMAGE" or amount == 0)
        assert bool(key) == (row[15] != "counter" and event in ("DAMAGE", "MISS", "DODGE"))
        damage[actor] += amount
        if key:
            assert at == due and event in ("DAMAGE", "MISS", "DODGE")
            data = "|".join((case["seed"], case["battle"], str(at), actor, target, "basic", "basic", "", "hit"))
            raw = sha256(data.encode()).digest()
            assert raw.hex() == key and roll == round(int.from_bytes(raw[:8], "big") / 2**64, 12)
            counts["hit_keys"] += 1
        if debit is not None:
            assert target == own and variant in ("hook", "heavy")
            assert debit == due or name == "early" and debit == due-1
            assert debit in paid and seq < paid[debit] and frames[seq, debit][3]
            counts["legal_paid_policy"] += 1
    assert damage[own] == branch["outgoing"] and damage[enemy] == branch["incoming"]
    assert _close(damage[own] - damage[enemy] - 0.02 * 6 * len(paid), branch["score"])
    counts["branches_checked"] += 1


_COMPARISONS = ("contact-00", "reserve-00", "reserve-contact", "01-00", "01-11",
                "01-contact", "01-reserve", "11-10", "10-00")
_ARMS = ("00", "01", "10", "11", "contact", "reserve")


def _totals(group, *, window):
    result = {}
    for pair in _COMPARISONS:
        left, right = pair.split("-")
        observed, score = set(), []
        delta = Counter(n=0, incoming=0, outgoing=0, dodge_sta=0)
        if not window:
            delta.update(ticks=0, win=0, n_wins=0)
        for case, arms, exchange in group:
            rows = exchange if window else arms
            if not (left in rows and right in rows):
                continue
            # A duel may yield several anchor-specific probes, but only
            # one whole-trajectory comparison of two unconditioned policies.
            if not window and left in ("reserve", "contact"):
                if case["battle"] in observed:
                    continue
                observed.add(case["battle"])
            a, b = rows[left], rows[right]
            delta["n"] += 1
            score.append(a["score"] - b["score"])
            for key in ("incoming", "outgoing", "dodge_sta"):
                delta[key] += a[key] - b[key]
            if not window:
                delta["ticks"] += a["ticks"] - b["ticks"]
                if a["win"] is not None and b["win"] is not None:
                    delta["n_wins"] += 1
                    delta["win"] += a["win"] - b["win"]
        if not window and not delta["n_wins"]:
            delta["win"] = None
        result[pair] = dict(delta, score=round(sum(score), 6))
    return result


def _exchange(case, arms):
    """Reconstruct the common interval from *contacts* and debits, not starts."""
    totals = {}
    through, own = case["through"], case["own"]
    for name, branch in arms.items():
        damage = Counter()
        for r in branch["attacks"]:
            if r[6] is not None and r[6] <= through:
                damage[r[3]] += r[8]
        paid = 6 * sum(f[1] <= through and f[2] == own and f[3] == "dodge_attempt" for f in branch["flow"])
        incoming, outgoing = damage[case["enemy"]], damage[own]
        totals[name] = dict(incoming=incoming, outgoing=outgoing, dodge_sta=paid,
                            score=outgoing - incoming - 0.02 * paid)
        if name in case["exchange"]:
            assert all(_close(case["exchange"][name][k], v) for k, v in totals[name].items())
    return totals


def _threat(branch, index):
    seq = branch["focal"][index]
    return None if seq is None else next(a for a in branch["attacks"] if a[0] == seq)


def _paid(threat):
    return threat is not None and threat[11] is not None


def _window(branch, attack):
    return {f[1]: f for f in branch["frames"] if f[0] == attack[0] and f[12] in (0, 1)}


def _prefix(a, x, b, y):
    """No equivalence by label or by local event number."""
    if not (x and y and x[1:6] == y[1:6] and x[9:11] == y[9:11]):
        return False
    fa, fb = _window(a, x).get(x[2]), _window(b, y).get(y[2])
    return bool(fa and fb and fa[3] and fb[3] and all(fa[6:9]) and fa[6:9] == fb[6:9])


def _saved(a, b, index, *, strict=False):
    """Positive HP on the untreated prefix rules out a passive miss or dodge."""
    x, y = _threat(a, index), _threat(b, index)
    if _paid(x) or not _paid(y) or not _prefix(a, x, b, y):
        return False
    return bool(x[9] and x[7] == "DAMAGE" and x[8] > 0 and x[12] > 0 and
                (y[7] == "DODGE" or not strict and y[7] == "MISS") and y[8] == 0 and y[12] == 0)


def _path(branch, first, second):
    """Local seq numbers can shift after an extra STAMINA_SPENT event."""
    starts = [r[1:6] for r in branch["attacks"] if first[2] <= r[1] < second[2]]
    intervening = [[*r[1:9], r[9], r[10]] for r in branch["attacks"] if r[6] is not None
                   and first[2] < r[6] < second[2]]
    draws = [[t, who, key] for t, who, _, key, applicable, *_ in branch["draws"]
             if first[2] < t <= second[2] and applicable]
    return starts, intervening, draws


def _mechanism(arms):
    a, save, spend, both = (arms[k] for k in ("00", "01", "10", "11"))
    first, charged = _threat(save, 0), _threat(both, 0)
    x, y = _threat(save, 1), _threat(both, 1)
    if not (first and _paid(charged) and not _paid(first) and _prefix(save, first, both, charged)
            and _saved(a, save, 1) and y and not _paid(y) and x[1:6] == y[1:6] and x[9:11] == y[9:11]):
        return False
    f, g = _window(save, x), _window(both, y)
    if (_path(save, first, x) != _path(both, charged, y) or f.keys() != g.keys()
            or y[2] not in g or any(r[3] for r in g.values())):
        return False
    # Full states differ after the first debit. The projected non-resource
    # state, roll namespace and actual second absence of funds must agree.
    for tick in f:
        if not f[tick][9] or f[tick][9] != g[tick][9]:
            return False
        if f[tick][7] and g[tick][7] and f[tick][7] != g[tick][7]:
            return False
        if f[tick][3] and not set(g[tick][5]) <= {"floor", "reserve"}:
            return False
    t = x[2]
    return bool(f[t][2] >= 12 > g[t][2] and t >= g[t][10] and g[t][13]
                and set(g[t][5]) in ({"reserve"}, {"floor"}, {"reserve", "floor"})
                and g[t][4] in (None, "no_guard") and g[t][11] == f[t][11])


def _group(rows):
    counts = dict(cases=len(rows), complete=0, first=0, second=0, paid_first=0, paid_second=0,
                  first_saved=0, second_saved_01=0, second_saved_11=0, rescue=0, strict_dodge=0, net=0)
    categories = Counter()
    for case, arms, exchange in rows:
        if not (set(_ARMS) <= set(arms) and case.get("verdict")):
            continue
        counts["complete"] += 1
        for i, key, arm in ((0, "first", "11"), (1, "second", "01")):
            counts[key] += _threat(arms["00"], i) is not None
            counts["paid_" + key] += _paid(_threat(arms[arm], i))
        counts["first_saved"] += _saved(arms["00"], arms["10"], 0)
        counts["second_saved_01"] += _saved(arms["00"], arms["01"], 1)
        counts["second_saved_11"] += _saved(arms["10"], arms["11"], 1)
        verdict = case["verdict"]
        categories[verdict["category"]] += 1
        rescue = _mechanism(arms)
        net = rescue and all(exchange["01"]["score"] > exchange[arm]["score"] for arm in ("10", "11"))
        assert rescue == verdict["rescue"] and net == verdict["net"], case["id"]
        counts["rescue"] += rescue
        counts["strict_dodge"] += rescue and _saved(arms["00"], arms["01"], 1, strict=True)
        counts["net"] += net
    return dict(**counts, categories=dict(categories), deltas=_totals(rows, window=False),
                exchange_deltas=_totals(rows, window=True))


def verify(evidence):
    """Accept an in-memory JSON value; never read the repository or prior handoffs."""
    if not __debug__:
        raise RuntimeError("Run without -O: assertions are verification checks")
    assert _sha(evidence["protocol"]) == evidence["protocol_sha256"]
    cases = evidence["cases"]
    assert len({c["id"] for c in cases}) == len(cases)
    counts = Counter()
    grouped = defaultdict(list)
    for case in cases:
        arms, aliases = case["arms"], case["aliases"]
        assert not set(arms).intersection(aliases)
        for name, branch in arms.items():
            if name == "bare":
                assert all(branch[k] == arms["00"][k] for k in ("events", "terminal", "ticks"))
            else:
                _check_branch(case, name, branch, counts)
        resolved = {**arms, **{alias: arms[key] for alias, key in aliases.items()}}
        resolved.pop("bare", None)
        if "through" in case and "exchange" in case:
            exchange = _exchange(case, resolved)
        else:
            exchange = {}
        grouped[case["cohort"] + ":" + case["kind"]].append((case, resolved, exchange))
    return dict(census=_census(evidence["census"]), checked=dict(counts),
                by_group={k: _group(rows) for k, rows in grouped.items()})


if __name__ == "__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())), indent=2, sort_keys=True))
