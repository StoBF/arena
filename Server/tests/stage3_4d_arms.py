"""Bounded by the caller: one real, fresh 1v1 kernel invocation per play().

Only the native legal offer can reach decide(). No weights, policy artifact,
replay continuation, roll, synthetic debit, initiative or attack override.
Use serially: the existing 3.4C phase observers are scoped module wrappers.
"""
from __future__ import annotations

import hashlib
from unittest.mock import patch

from app.services.combat_v2 import simulation_kernel as kernel
from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.effect_runtime import current_attack_power, current_basic_attack_range_cm
from tests.stage3_1_trace import Trace, _name, _rng
from tests.stage3_2_exchange import RESERVE
from tests.stage3_3_strikes import StrikeObserver, ident
from tests.stage34c_kernel import COLUMNS as BASE_COLUMNS, Probe, project


ARMS = ("ordinary", "contact", "reserve", "earliest", "readiness")
COLUMNS = dict(BASE_COLUMNS,
    choices=("seq tick remaining sta risk wanted paid last_start interval previous_deadline previous_risk "
             "current_deadline last_seq variant in_reach reserve own_range own_distance_sq stance next_chain "
             "current_phase own_recovery_until hp posture prior_paid power").split(),
    cadence="seq tick type variant interval startup active recovery deadline authorized previous".split(),
    payments="seq tick charge cost before after until_exclusive cooldown_until policy".split(),
    chains="tick actor target previous_seq sta candidates selected action reason available willingness roll key".split(),
    event_log="seq tick actor kind target reason variant amount hash".split(),
    attack_state=("seq prior_deadline prior_recovery release release_reason sta_before sta_after "
                  "start_cm reach contact_cm contact_reach pre_state pre_rng").split(),
)
assert RESERVE == 24


def predict(last_start, interval, tick):
    """Own public history only. Unknown is not a negative prediction."""
    if (type(last_start) is not int or type(interval) is not int or type(tick) is not int
            or not 0 <= last_start < tick or interval <= 0):
        return None
    return last_start + interval <= tick


def last_basic(history, tick):
    """Rows are own, chronological ATTACK_START receipts, never a future ATTACK."""
    return next((row for row in reversed(history) if row[1] < tick and row[2] == "basic"), None)


def decide(arm, remaining, stamina, risk, paid=False):
    """Only invoked on already legal choices. A refusal never spends the fallback."""
    if arm not in ARMS:
        raise ValueError(arm)
    if paid or arm == "ordinary":
        return False
    if remaining == 0:
        return arm != "reserve" or stamina >= RESERVE
    return remaining == 1 and (arm == "earliest" or (arm == "readiness" and risk is True))


def matches(row, arm):
    """Only for the same immutable input and horizon; induction over all offers."""
    if arm not in ARMS or "choices" not in row:
        return False
    return all(decide(arm, f[2], f[3], f[4], f[24]) == f[5] for f in row["choices"])


def semantic(attack):
    """Local seq, RNG, damage and inferred role in a combo are not identity fields."""
    return (attack[3], attack[4], "counter" if attack[15] == "counter" else "basic",
            attack[5], attack[1], attack[2])


def unique_attack_map(row):
    unique, collisions = {}, set()
    for attack in row["attacks"]:
        key = semantic(attack)
        if key in unique:
            collisions.add(key)
            unique.pop(key)
        elif key not in collisions:
            unique[key] = attack
    return unique, collisions


class RhythmProbe(Probe):
    """Retain the 3.4C observer, replace ONLY its two-slot probe rule.

    All kernel-only fields below are copied for offline audit and never fed
    to the history predictor. Only one actor receives experimental choices.
    """
    def __init__(self, k, hero, arm):
        super().__init__(k, hero, arm, None)
        self.native_chain = kernel.choose_chain
        self.cadence, self.offers, self.chains = [], [], []

    def observe_event(self, **kw):
        event = super().observe_event(**kw)
        if _name(event) == "ATTACK_START" and event.actor_combatant_id == self.cid:
            p = event.payload
            kind = p["attack_type"]
            if kind in ("basic", "counter"):
                # The start is public even if the strike is interrupted later.
                # A counter can affect the real deadline but not this predictor.
                interval = p.get("effective_attack_interval_ticks") if kind == "basic" else None
                if interval is not None:
                    assert interval == p["attack_interval_ticks"]
                actor = self.context.combatants_by_id[self.cid]
                self.cadence.append((event.seq, event.tick, kind, p["attack_variant"], interval,
                                     p["startup_ticks"], p["active_ticks"], p["recovery_ticks"],
                                     actor.next_basic_attack_tick, bool(p.get("authorized_chain_transition")),
                                     p.get("chain_from_attack_seq")))
        return event

    def propose(self, context, actor, enemy, current, **kw):
        # Trace (3.1) delegates to the actual DodgeLedger and records hashes
        # before any choice. Don't use Probe.propose (3.4C first/second slots).
        base = Trace.propose(self, context, actor, enemy, current, **kw)
        if ident(actor) != self.cid:
            return base
        seq, tick = enemy.attack_start_seq, context.current_tick
        row = self.rows.get(seq)
        if not row or row.get("decision_tick") != tick:
            return base
        f = row["frames"][-1]
        assert not base and current == "no_guard" and f["visible"] and f["dodge"]
        view = f["view"]
        assert set(view) == {"variant", "ticks_to_contact", "in_reach", "reserve"}
        previous = last_basic(self.cadence, tick)
        last_start, interval = (previous[1], previous[4]) if previous else (None, None)
        risk = predict(last_start, interval, tick)
        paid = row["start"] is not None
        wanted = decide(self.mode, view["ticks_to_contact"], f["stamina"], risk, paid)
        # From here all fields are diagnostic. In particular these deadlines
        # may change independently on counters and don't inform the request.
        old = self.timeline[-1] if self.timeline and self.timeline[-1][0] == tick - 1 else None
        deadline = old[11] if old else None
        d2 = (actor.position_x_cm - enemy.position_x_cm)**2 + (actor.position_z_cm - enemy.position_z_cm)**2
        self.offers.append((seq, tick, f["remaining"], f["stamina"], risk, wanted, last_start, interval,
            deadline, None if deadline is None else deadline <= tick, actor.next_basic_attack_tick,
            previous[0] if previous else None, view["variant"], view["in_reach"], view["reserve"],
            current_basic_attack_range_cm(actor), d2, actor.snapshot.order_stance, actor.chain_window_until_tick,
            actor.attack_phase, actor.attack_recovery_until_tick, actor.hp, actor.posture_current, paid,
            current_attack_power(actor)))
        if wanted:
            row.update(choice="dodge", reason="selected")
            f.update(choice="dodge", reason="selected")
        return wanted

    def chain(self, context, actor):
        # Observe the actual returned choice, not a second chain calculation.
        decision = self.native_chain(context, actor)
        if decision is not None:
            cid, prev = ident(actor), actor.attack_start_seq
            roll, key = decision["chain_roll"], None
            if roll is not None:
                raw = hashlib.sha256(f"{context.seed_fingerprint}|{cid}|{prev}|chain".encode()).digest()
                key = raw.hex()
                assert roll == int.from_bytes(raw[:8], "big") / 2**64
            self.chains.append([context.current_tick, cid, actor.chain_target_id, prev, actor.stamina,
                list(decision["chain_candidates"]), decision["chain_selected_variant"], decision["chosen_action"],
                decision["chain_rejected_reason"], decision["chain_window_available"],
                decision["chain_willingness"], roll, key])
        return decision

    def receipts(self, result, witness):
        result["choices"], result["payments"] = [], []
        for seq, row in self.rows.items():
            debit = row["start"]
            if debit:
                # The trace's seq is the debit event, not the incoming attack.
                result["payments"].append([seq, debit["tick"], debit["seq"],
                                           *[debit[k] for k in COLUMNS["payments"][3:]]])
        for observation in self.offers:
            seq, tick = observation[:2]
            debit = self.rows[seq]["start"]
            paid = bool(debit and debit["policy"] and debit["tick"] == tick)
            if paid:
                assert observation[5] and debit["cost"] == 6 and debit["until_exclusive"] == tick + 2
            result["choices"].append([*observation[:6], paid, *observation[6:]])
        assert sum(o[6] for o in result["choices"]) == result["ledger"]["attempts"]
        assert [(d[0], d[1]) for d in self.offers] == [(f[0], f[1]) for f in result["frames"] if f[3]]
        result["chains"] = self.chains
        result["cadence"] = [list(row) for row in self.cadence]
        result["attack_state"] = [[r.get(k) for k in COLUMNS["attack_state"]] for r in witness.rows]
        assert matches(result, self.mode)


def _events(sim):
    # The digest binds the complete native event, not only the readable columns.
    for e in sim.events:
        p = e.payload
        yield [e.seq, e.tick, e.actor_combatant_id, _name(e), e.target_ids[0] if e.target_ids else None,
               p.get("reason"), p.get("attack_variant"), p.get("amount"),
               digest(e.model_dump(mode="json"))]


def _control(k, initial, sample_rng):
    edge = {}
    if sample_rng:
        process = k._process_tick

        def boundary(context):
            if not edge:
                edge.update(initial=_rng(context), context=context)
            return process(context)

        k._process_tick = boundary
    sim = k.run_battle(initial)
    if edge:
        edge["terminal"] = _rng(edge.pop("context"))
    return dict(events=digest([e.model_dump(mode="json") for e in sim.events]),
                terminal=digest(sim.final_combatant_states), ticks=sim.total_ticks,
                event_count=len(sim.events), end=sim.end_reason, rng=edge or None)


def play(initial, hero_id, arm, ticks):
    """Caller reserves exactly one execution before entry. No retry or model."""
    assert initial.mode == "one_v_one" and initial.combat_profile is None and len(initial.participants) == 2
    hero, = [a for a in initial.participants if hero_id in (a.hero_id, a.combatant_id)]
    full = ticks in (None, 1200)
    k = kernel.CombatV2SimulationKernel(max_ticks=1200 if full else ticks)
    if arm in ("bare", "plain"):
        return _control(k, initial, arm == "bare")
    if arm not in ARMS:
        raise ValueError(arm)
    fingerprint = digest(initial.model_dump(mode="json"))
    probe = RhythmProbe(k, hero, arm)
    witness = StrikeObserver(k, arm)
    with patch.object(kernel, "choose_active_defense", probe.defense), \
         patch.object(kernel, "apply_stamina_regen_for_tick", probe.regen), \
         patch.object(kernel, "choose_chain", probe.chain):
        sim = k.run_battle(initial)
    assert digest(initial.model_dump(mode="json")) == fingerprint
    result = project(initial, sim, probe, witness, full)
    probe.receipts(result, witness)
    result.update(input=fingerprint, own=probe.cid, event_log=list(_events(sim)),
                  displaced=sum(f[3] and f[24] == "dodge" and (f[4] != "no_guard" or f[21])
                                for f in result["frames"]),
                  stalls=int(full and sim.end_reason in ("time_limit", "max_ticks", "timeout", "technical_failure")),
                  unknown=result["ledger"]["unknown"])
    return result
