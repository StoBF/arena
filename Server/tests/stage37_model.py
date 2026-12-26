"""Isolated ordinary-strike lab model. No engine, services or approved policy access.

Scores are integer hundredths of one score point. Fractions stay unreduced so a
reader can recover the exact shrinkage calculation without any float tolerance.
None is always a request to keep the engine's own choice, never a request to wait.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math


SCHEMA = "stage37_ordinary_v1"
SUPPORT = 8
SHRINK = 8
POLICIES = ("C", "G", "P")


def _cells(bins):
    if type(bins) is not int or bins not in (1, 2):
        raise ValueError("invalid partition")
    return ("all",) if bins == 1 else ("low", "high")


def context(sta, cap, bins):
    """Only the observer's current, unrounded self-information is admissible."""
    try:
        cells = _cells(bins)
        if (any(type(x) not in (float, int) or not math.isfinite(x) for x in (sta, cap))
                or cap <= 0 or sta < 0 or sta > cap):
            return None
        return cells[-1] if sta / cap >= .80 else cells[0]
    except (ValueError, OverflowError):
        return None


def _valid(model):
    if (type(model) is not dict or set(model) != {"schema", "pair", "bins", "pooled", "personal"}
            or model["schema"] != SCHEMA):
        return False
    pair, profiles = model["pair"], model["personal"]
    if (type(pair) is not list or len(pair) != 2 or pair[0] == pair[1]
            or not all(type(x) is str and x for x in pair)
            or type(profiles) is not dict or not profiles
            or not all(type(x) is str and x for x in profiles)):
        return False
    try:
        cells = _cells(model["bins"])
    except ValueError:
        return False
    for table in (model["pooled"], *profiles.values()):
        if type(table) is not dict or set(table) != set(cells):
            return False
        for row in table.values():
            if (type(row) is not list or len(row) != 2 or any(type(x) is not int for x in row)
                    or row[0] < 0 or (row[0] == 0 and row[1] != 0)):
                return False
    return all(model["pooled"][cell][i] == sum(table[cell][i] for table in profiles.values())
               for cell in cells for i in (0, 1))


def empty(learners, pair, bins=1):
    def blank():
        return {key: [0, 0] for key in _cells(bins)}

    names = list(learners)
    model = dict(schema=SCHEMA, pair=list(pair), bins=bins, pooled=blank(),
                 personal={name: blank() for name in names})
    if len(model["personal"]) != len(names) or not _valid(model):
        raise ValueError("invalid roster or binary choice")
    return model


def dumps(model):
    if not _valid(model):
        raise ValueError("invalid model")
    return json.dumps(model, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(model):
    return sha256(dumps(model)).hexdigest()


def loads(payload, expected_sha256=None):
    """Accept only the canonical bytes. The external pin binds roster, pair and parameters."""
    try:
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        if type(raw) is not bytes:
            return None
        if expected_sha256 is not None and sha256(raw).hexdigest() != expected_sha256:
            return None
        model = json.loads(raw)
        return model if dumps(model) == raw else None
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None


def predict(model, policy, learner, cell):
    """Return a choice receipt, not the native action or any private combat state."""
    if (not _valid(model) or policy not in POLICIES or type(learner) is not str
            or learner not in model["personal"] or type(cell) is not str or cell not in model["pooled"]):
        return dict(action=None, reason="invalid", n=0, sum_cp=0, numerator=None, denominator=None)
    n, total = model["pooled"][cell]
    if policy == "C":
        n, total = map(sum, zip(*model["pooled"].values()))
    if n < SUPPORT:
        return dict(action=None, reason="insufficient", n=n, sum_cp=total, numerator=None, denominator=None)
    num, den = total, n
    reason = {"C": "constant", "G": "pooled", "P": "shared_fallback"}[policy]
    if policy == "P":
        count, own = model["personal"][learner][cell]
        if count >= SUPPORT:
            num, den = own * n + SHRINK * total, n * (count + SHRINK)
            n, total, reason = count, own, "personal"
    action = None if num == 0 else model["pair"][0 if num > 0 else 1]
    return dict(action=action, reason=reason if num else "tie", n=n, sum_cp=total,
                numerator=num, denominator=den)


def choose(model, policy, learner, sta, cap, legal):
    """Use only the already revalidated variant set. Never infer legality from the model."""
    if (not _valid(model) or not isinstance(legal, (tuple, list, set, frozenset))
            or not all(type(x) is str and x for x in legal)
            or not all(x in legal for x in model["pair"])):
        return None
    return predict(model, policy, learner, context(sta, cap, model["bins"]))["action"]


def _checkpoint(model):
    return dict(model=deepcopy(model), sha256=digest(model),
                predictions={learner: {cell: {p: predict(model, p, learner, cell) for p in POLICIES}
                                       for cell in model["pooled"]} for learner in model["personal"]})


def _apply(model, sample, sign):
    learner, cell = sample["learner"], sample["cell"]
    for table in (model["pooled"], model["personal"][learner]):
        table[cell][0] += sign
        table[cell][1] += sign * sample["delta_cp"]


def _sensitivity(model, samples):
    """Drop the first largest absolute trial from the active estimate's support."""
    result = {}
    for learner, table in model["personal"].items():
        result[learner] = {}
        for cell, (count, _) in table.items():
            item = result[learner][cell] = {}
            for policy in POLICIES:
                local = policy == "P" and count >= SUPPORT
                eligible = (r for r in samples if (policy == "C" or r["cell"] == cell)
                            and (not local or r["learner"] == learner))
                strongest = max(eligible, key=lambda r: abs(r["delta_cp"]), default=None)
                reduced = deepcopy(model)
                if strongest is not None:
                    _apply(reduced, strongest, -1)
                before = predict(model, policy, learner, cell)["action"]
                after = predict(reduced, policy, learner, cell)["action"]
                item[policy] = dict(removed=strongest["id"] if strongest else None,
                                    before=before, after=after, changed=before != after)
    return result


def fit(initial, samples):
    """Fold only admitted, complete paired practice rows, one signed label per fight."""
    if not _valid(initial) or any(row[0] for row in initial["pooled"].values()):
        raise ValueError("start from a validated empty model")
    model = deepcopy(initial)
    rows = list(samples)
    seen = set()
    history = []
    start = middle = _checkpoint(model)
    for i, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or type(row.get("id")) is not str or not row["id"]
                or row["id"] in seen or type(row.get("delta_cp")) is not int
                or type(row.get("learner")) is not str or row["learner"] not in model["personal"]
                or type(row.get("cell")) is not str or row["cell"] not in model["pooled"]):
            raise ValueError("duplicate or invalid paired practice row")
        seen.add(row["id"])
        _apply(model, row, 1)
        learner, cell = row["learner"], row["cell"]
        history.append(dict(id=row["id"], learner=learner, cell=cell, delta_cp=row["delta_cp"],
                            pooled=model["pooled"][cell].copy(),
                            personal=model["personal"][learner][cell].copy(), sha256=digest(model)))
        if i == len(rows) // 2:
            middle = _checkpoint(model)
    return dict(empty=start, intermediate=middle, final=_checkpoint(model), history=history,
                sensitivity=_sensitivity(model, rows))
