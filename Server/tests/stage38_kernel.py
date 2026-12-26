"""One opening only. All action, payment and result code remains the real kernel.

The screening exception unwinds the native run at the ordinary selector's
ENTRY. The returned receipt has no proposed action, selection key or outcome.
A separate fresh simulation is always required to obtain an outcome.
"""
from unittest.mock import patch

from tests import stage37_kernel as old

PAIR, COST, stamp = old.PAIR, old.COST, old.stamp
LAST = 31
SCREEN_FIELDS = ("own", "target", "tick", "sta", "cap", "view", "pool", "slots", "legal",
                 "conditions", "deadline", "previous", "prefix_length", "prefix", "state", "rng")
COLUMNS = dict(old.COLUMNS, opening=(
    "first_seq/tick/type refer to the first actual own attack start of ANY type. "
    "eligible/applied_count refer to the sole permitted ordinary pre-choice, through t31. "
    "A failed first attempt never authorizes another one. Changes count requests different from native. "
    "Per-window eligible and gate retain the 3.7 local meaning; opening_candidate is first-only. "
    "native_index_calls counts selector calls to the existing index function (not extra random draws)."),
    screen="Only decision-entry masks and state hashes, no outcome or proposal. ticks counts entered ticks.")


class _Screened(Exception):
    """Stop, do not advance to the next tick or manufacture an end result."""


def _rejected(own, reason, ticks):
    return dict(screen=True, own=own, ticks=ticks, tick=None, eligible=False, reason=reason,
                sta=None, cap=None, view=None, prefix=None, prefix_length=None, state=None,
                rng=None, target=None, pool=[], slots=[], legal=[])


def _screen_at_selector(probe, context, a, b):
    """Conservative gate over every native slot, without asking which one was drawn."""
    t, own, target = context.current_tick, old.ident(a), old.ident(b)
    raw = list(old.variants._variant_pool(a))
    previous = str(a.last_basic_attack_variant or "")
    slots = old._slots(raw, previous)
    legal = list(dict.fromkeys(v for v in raw if v in COST and old.sta.can_spend_stamina(a, COST[v])))
    planner = probe.witness.decided.get(own)
    checks = dict(
        planner=bool(planner and planner[:4] == [t, own, target, "eligible_pending"]),
        ready=bool(t >= a.next_basic_attack_tick and old.effect_runtime.can_basic_attack(a, t)
                   and a.current_cast_skill_id is None and not a.is_downed and a.hp > 0 and b.hp > 0),
        clear=not (a.guard_active or a.parry_target_id is not None or t < a.dodge_until_tick),
        visible=target in context.perception_runtime.seen_this_tick(a, t),
        line=probe.engine._basic_attack_line_clear(context, a, b),
        range=probe.engine._distance_cm(a, b) <= old.effect_runtime.current_basic_attack_range_cm(a),
        injured=bool(a.injuries),
        forced=bool(a.forced_reengage_until_tick > t or old.is_warden_r2(a.snapshot)))
    gates = [old._gate(raw, slots, legal, v, PAIR, checks) for v in dict.fromkeys(slots)]
    reason = next((g for g in gates if g), None) if gates else "unknown_pool"
    if t > LAST:
        reason = "late"
    cap = old.sta.stamina_max(a)
    out = dict(screen=True, eligible=reason is None, reason=reason, ticks=t+1, tick=t, own=own,
               target=target, pool=raw, slots=slots, legal=legal, conditions=checks,
               previous=previous, deadline=a.next_basic_attack_tick,
               sta=a.stamina, cap=cap, view=dict(sta=a.stamina, cap=cap),
               prefix_length=len(context.events), state=old._state(context), rng=old._rng(context))
    old._prefixes([out], context.events)
    return out


class _Opening(old._Ordinary):
    def __init__(self, engine, hero, policy, screening):
        super().__init__(engine, hero, policy, PAIR, LAST, False, False)
        self.screening = screening
        self.first_start = None

    def observe_event(self, **kw):
        event = super().observe_event(**kw)
        if (self.first_start is None and old._name(event) == "ATTACK_START"
                and event.actor_combatant_id == self.cid):
            self.first_start = event.seq
            if self.screening:
                # The ordinary path would already have unwound before the selector.
                # A nonordinary opening is categorically ineligible; no impact observed.
                raise _Screened(_rejected(self.cid, "nonordinary", event.tick+1))
        return event

    def select(self, *, context, attacker, target):
        if self.screening and old.ident(attacker) == self.cid:
            if self.witness.in_recovery:
                raise _Screened(_rejected(self.cid, "punish", context.current_tick+1))
            raise _Screened(_screen_at_selector(self, context, attacker, target))
        return super().select(context=context, attacker=attacker, target=target)

    def preview(self, *, context, attacker, target, injury_enabled=True):
        # The selector may natively compute an additional shadow preview for
        # injuries. It is not a new offer and never reaches the lab callback.
        if not injury_enabled:
            return self.native_preview(context=context, attacker=attacker, target=target, injury_enabled=False)
        candidate = self.first_start is None and not self.windows
        index = old.variants._deterministic_index
        calls = 0

        def counted(**kw):
            nonlocal calls
            calls += 1
            return index(**kw)

        before = old._rng(context)
        # Disarm the lab gate before any later preview, without suppressing the
        # normal preview, changing the actor, or altering any kernel clock.
        self.enroll = LAST if candidate else -1
        try:
            with patch.object(old.variants, "_deterministic_index", counted):
                result = super().preview(context=context, attacker=attacker, target=target)
        finally:
            self.enroll = LAST
        w = self.windows[-1]
        assert calls == 1 and w["rng"] == before
        assert w["applied"] == (candidate and w["eligible"] and w["tick"] <= LAST)
        assert w["applied"] or (w["request"] is None and w["selected"] == w["native"])
        w.update(opening_candidate=candidate, native_index_calls=calls, rng_stable=True)
        return result


def same_prefix(a, b):
    if not old.same_prefix(a, b):
        return False
    if a is None:
        return True
    return all(a[k] == b[k] for k in ("order", "stance", "initiative", "posture", "phase",
                                        "recovery", "distance", "reach", "forced_until"))


def screen_matches(screen, branch):
    w = branch.get("focal")
    return bool(screen.get("screen") and screen.get("eligible") and w and w["applied"]
                and screen["input"] == branch["input"]
                and all(screen[k] == w[k] for k in SCREEN_FIELDS))


def _opening(row):
    """Prove first-only from the committed ledger, independently of the observer flag."""
    starts = [a for a in row["attacks"] if a[3] == row["own"]]
    first = min(starts, key=lambda a:a[0], default=None)
    w0 = row["windows"][0] if row["windows"] else None
    early = bool(w0 and (first is None or first[0] >= w0["prefix_length"]))
    candidate = bool(early and w0["eligible"] and w0["tick"] <= LAST)
    changes = later = extra = 0
    for i, w in enumerate(row["windows"]):
        permitted = i == 0 and candidate
        assert w["applied"] == permitted
        assert w.get("opening_candidate", i == 0 and early) == (i == 0 and early)
        assert w.get("rng_stable", True)
        extra += abs(w.get("native_index_calls", 1) - 1)
        if not permitted:
            assert w["request"] is None
            later += int(w["selected"] != w["native"])
        changes += int(w["selected"] != w["native"])
    assert not later and not extra and changes <= 1
    assert row["focal"] == (w0 if candidate else None)
    if candidate and w0["realized"] is not None:
        assert first is not None and first[0] == w0["start_seq"] and first[15] == "ordinary"
    if candidate:
        reason = None if w0["realized"] is not None else "uncommitted"
    elif early:
        reason = "late" if w0["tick"] > LAST else w0["gate"]
    elif first is not None:
        reason = first[15]
        assert reason != "ordinary"
    else:
        reason = "terminal_before_start" if row["end"] == "elimination" else "no_start"
    return dict(reason=reason, first_seq=first[0] if first else None, first_tick=first[1] if first else None,
                first_type=first[15] if first else None, eligible=candidate, applied_count=int(candidate),
                changes=changes, later_overrides=later, extra_draws=extra)


def matches(row, policy):
    """Validate a whole archived or new path; caller must also bind input, prefix and horizon."""
    if not callable(policy) and policy not in ("N", "same", *PAIR):
        return False
    try:
        if tuple(row["pair"]) != PAIR or row.get("every"):
            return False
        for w in row["windows"]:
            gate = old._gate(w["pool"], w["slots"], w["legal"], w["native"], PAIR, w["conditions"])
            if w["gate"] != gate or w["eligible"] != (gate is None):
                return False
            if w["applied"] and (w["refusal"] or w["selected"] not in w["slots"]):
                return False
        opening = _opening(row)
        if row.get("opening", opening) != opening:
            return False
        if not old.matches(row, policy):
            return False
        recorded = {a[0] for a in row["attacks"] if a[3] == row["own"] and a[15] == "ordinary"}
        return recorded == {w["start_seq"] for w in row["windows"] if w["start_seq"] is not None}
    except (AssertionError, KeyError, TypeError, IndexError):
        return False


def play(initial, own, ticks, policy="N", *, screen=False):
    """One budgeted kernel invocation. A screen is a charged, truncated short call."""
    assert initial.mode == "one_v_one" and initial.combat_profile is None and len(initial.participants) == 2
    hero, = [a for a in initial.participants if a.combatant_id == own]
    assert not any(a.skills for a in initial.participants)
    limit = 1200 if ticks is None else ticks
    assert type(limit) is int and 0 < limit <= 1200
    if screen:
        assert policy == "N" and limit >= LAST+1
        limit = LAST+1
    engine = old.kernel.CombatV2SimulationKernel(max_ticks=limit)
    fingerprint = old.digest(initial.model_dump(mode="json"))
    if policy in ("plain", "bare"):
        result = old._control(engine, initial, policy == "bare")
    else:
        probe = _Opening(engine, hero, policy, screen)
        try:
            with old._observer(probe):
                sim = engine.run_battle(initial)
        except _Screened as stopped:
            assert screen
            result = stopped.args[0]
        else:
            if screen:
                ended = sim.end_reason != "time_limit"
                result = _rejected(own, "terminal_before_start" if ended else "no_start_by_31",
                                   sim.total_ticks + int(ended))
            else:
                result = old._export(initial, sim, probe, limit == 1200, fingerprint, limit)
                result["opening"] = _opening(result)
                assert probe.first_start == result["opening"]["first_seq"]
        if screen:
            result["input"] = fingerprint
    assert fingerprint == old.digest(initial.model_dump(mode="json"))
    return result
