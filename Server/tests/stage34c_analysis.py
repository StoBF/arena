"""Event-level attribution, separate from the limited-information controller."""
from collections import Counter
import math

from tests.stage34c_kernel import ARMS, LAST_DUE, RECOVER, decide, metrics, signature


def threat(row, i):
    return next((a for a in row["attacks"] if a[0] == row["focal"][i]), None)


def identities(row):
    return [signature(a) if (a := threat(row, i)) else None for i in range(2)]


def equivalent(row, arm, reference):
    """Induction on all real offers, not equality of score or terminal state."""
    for f in row["frames"]:
        if not f[3]:
            continue
        slot = row["focal"].index(f[0]) if f[0] in row["focal"] else None
        if slot == 1 and signature(threat(row, 1)) != reference[1]:
            slot = None
        if decide(arm, slot, f[12], f[2]) != (f[24] == "dodge"):
            return False
    return True


def window(row, i):
    return {f[1]: f for f in row["frames"] if f[0] == row["focal"][i] and f[12] in (0, 1)}


def prefix(a, b, i):
    x, y = threat(a, i), threat(b, i)
    if not x or not y or signature(x) != signature(y):
        return False
    f, g = (window(r, i).get(x[2]) for r in (a, b))
    return bool(f and g and f[3] and g[3] and all(f[6:9]) and f[6:9] == g[6:9])


def avoidance(a, b, i):
    """A positive score difference or the word DODGE alone is insufficient."""
    x, y = threat(a, i), threat(b, i)
    same = prefix(a, b, i)
    matched = bool(same and x[9] and x[9:11] == y[9:11])
    saved = bool(matched and x[11] is None and y[11] == y[2] and x[7] == "DAMAGE"
                 and x[8] > 0 and x[12] > 0 and y[7] in ("DODGE", "MISS")
                 and y[20] and y[8] == y[12] == 0)
    return dict(prefix=same, roll=matched, hp=x[12] if saved else 0, saved=saved,
                strict_dodge=saved and y[7] == "DODGE")


def interval(delta):
    """At a positive surviving difference d, S in [12,12+d), P=S-d >=0."""
    return [max(12, delta), 12 + delta] if delta > 0 else None


def amounts(row, own, stop):
    changes = Counter()
    for seq, _, who, reason, delta, *_ in row["flow"]:
        if seq >= stop:
            break
        if who == own:
            changes[reason] += delta
    return changes


def reconcile(save, spend, own):
    a, b = window(save, 1), window(spend, 1)
    rows = []
    for t in sorted(a.keys() & b.keys()):
        left, right = a[t], b[t]
        terms = amounts(save, own, left[25])
        terms.subtract(amounts(spend, own, right[25]))
        diff = left[2] - right[2]
        assert math.isclose(math.fsum(terms.values()), diff, abs_tol=1e-10)
        rows.append(dict(t=t, saving=left[2], spending=right[2], difference=diff,
                         saving_interval=interval(diff), signed_by_reason=dict(terms),
                         crossed=left[2] >= 12 > right[2], physical=right[2] >= 10,
                         save_gate=left[5], spend_gate=right[5], same_body=left[9] == right[9],
                         same_rng=left[7] == right[7], cd=[left[10:12], right[10:12]]))
    return rows


def path(row, first, second):
    return dict(
        starts=[r[1:6] + r[14:16] for r in row["attacks"] if first <= r[1] < second],
        contacts=[r[1:11] for r in row["attacks"] if r[6] is not None and first < r[6] < second],
        defenses=[r[1:5] for r in row["defense"] if first < r[1] < second],
        draws=[[t, who, key] for t, who, _, key, applicable, *_ in row["draws"]
               if first < t <= second and applicable])


def classify(case, arms):
    base, save, spend, both = [arms[k] for k in ARMS[:4]]
    first, charged = threat(save, 0), threat(both, 0)
    x, y = threat(save, 1), threat(both, 1)
    first_match = prefix(save, both, 0)
    paid = bool(charged and charged[11] is not None and first and first[11] is None)
    pairs = dict(first=avoidance(base, spend, 0), second_save=avoidance(base, save, 1),
                 second_spend=avoidance(spend, both, 1))
    v = dict(category="no_second_chance", first_prefix=first_match, first_paid=paid, tests=pairs,
             rescue=False, net=False, second_paid=[bool(a and a[11] is not None) for a in (x, y)],
             changed=[], balance=[], flags=[])
    if not first or not x:
        v["flags"].append("no_first" if not first else "no_second_announced")
        return v
    if not y or signature(x) != signature(y):
        v.update(category="path_divergence", changed=["missing_or_changed_threat"])
        return v
    f, g = window(save, 1), window(both, 1)
    due = x[2]
    v["balance"] = reconcile(save, both, case["own"])
    v["legal_frames"] = [[r[1] for r in w.values() if r[3]] for w in (f, g)]
    if not paid or not first_match:
        v.update(category="no_effect", flags=["first_not_paid_or_not_matched"])
        return v
    left, right = (path(r, first[2], due) for r in (save, both))
    changed = [key for key in left if left[key] != right[key]]
    if x[9:11] != y[9:11] or not x[9]:
        changed.append("contact_or_key")
    if f.keys() != g.keys() or due not in f or due not in g:
        changed.append("missing_frame")
    if any(not r["same_body"] or not r["same_rng"] or r["cd"][0][1] != r["cd"][1][1]
           for r in v["balance"]):
        changed.append("relevant_state")
    v["changed"] = changed
    veto = set(g[due][5]) if due in g else set()
    resource = bool(veto & {"floor", "reserve"})
    cooldown = "cooldown" in veto
    alternative = any(z.startswith("normal:") or z in ("selected_parry", "parry", "guarding")
                      for w in (f, g) for r in w.values() for z in r[5])
    v["flags"] = [s for s, ok in (("alternative_defense", alternative), ("low", resource),
                                  ("cooldown", cooldown), ("legal_earlier", bool(v["legal_frames"][1])),
                                  ("absent_payment_01", x[11] is None)) if ok]
    if changed:
        v["category"] = "path_divergence"
    elif x[11] is None or y[11] is not None:
        v["category"] = "alternative_defense" if alternative else "no_effect"
    elif v["legal_frames"][1]:
        v["category"] = "delayed_or_earlier_legal"
    elif (all(not r[3] or set(g[t][5]) <= {"floor","reserve"} for t, r in f.items())
          and veto in ({"floor"}, {"reserve"}) and g[due][4] in (None, "no_guard") and g[due][22] > g[due][23]):
        v["category"] = "resource_only"
        v["rescue"] = pairs["second_save"]["saved"]
        v["net"] = v["rescue"] and all(case["exchange"]["01"]["score"] > case["exchange"][k]["score"]
                                       for k in ("10", "11"))
    elif veto == {"cooldown"}:
        v["category"] = "cooldown_only"
    elif alternative:
        v["category"] = "alternative_defense"
    else:
        v["category"] = "mixed"
    return v


def summarize(case):
    arms = dict(case["arms"])
    arms.update({a: arms[k] for a, k in case["aliases"].items()})
    if not set(ARMS) <= set(arms):
        case["incomplete"] = sorted(set(ARMS) - arms.keys())
        return
    second = case["reference"][1]
    case["through"] = (second[1] if second else LAST_DUE) + RECOVER
    case["exchange"] = {}
    case["follow"] = {}
    for arm, row in arms.items():
        through = case["through"]
        end = row["timeline"][min(through, len(row["timeline"])-1)]
        case["exchange"][arm] = dict(metrics(row, case["own"], through), tick=end[0], sta=end[1],
                                     hp=end[2], other_hp=end[4])
        first = threat(row, 0)
        incoming = [a for a in row["attacks"] if first and a[0] > first[0] and a[4] == case["own"]
                    and (case["kind"] == "full" or a[2] <= LAST_DUE)]
        case["follow"][arm] = dict(next_start=incoming[0][0] if incoming else None,
            next_heavy_or_hook=next((a[0] for a in incoming if a[5] in ("hook", "heavy")), None),
            same_reference=identities(row) == case["reference"],
            actual_debits=[a[11] if (a := threat(row, i)) else None for i in range(2)])
    case["verdict"] = classify(case, arms)
    case["deltas"] = {}
    for scope, rows in (("run", arms), ("exchange", case["exchange"])):
        case["deltas"][scope] = {name: {control: {k: row[k] - rows[control][k] for k in
            ("score", "outgoing", "incoming", "dodge_sta", "starts", "guards", "parries", "spent", "regen")}
            for control in ("00", "contact", "reserve")} for name, row in rows.items()}
