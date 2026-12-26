"""Private two-threat probe. No changes to the rules, clocks or attack scheduler."""
from __future__ import annotations

import hashlib
from unittest.mock import patch

from app.services.combat_v2 import guard_runtime as guard, parry_runtime as parry
from app.services.combat_v2 import simulation_kernel as kernel, stamina_runtime as stamina
from app.services.combat_v2.dodge_policy import VARIANTS, _orders_allow, digest
from app.services.combat_v2.effect_runtime import can_basic_attack
from app.services.combat_v2.trauma_runtime import injury_penalty
from tests.stage3_1_trace import Trace, _name, _rng
from tests.stage3_2_exchange import Choice, body_key
from tests.stage3_3_strikes import StrikeObserver, ident, PROPOSAL

COLUMNS = dict(
    flow="seq tick actor reason delta before after offered".split(),
    attacks=("seq start due actor target variant result_tick result_kind damage hit_key hit_roll "
             "policy_payment_tick hp_loss result_seq cost type hit_chance crit_roll outcome passive_threshold "
             "in_active_window charge_seq").split(),
    frames=("seq tick sta legal normal vetoes state rng prefix body dodge_cd parry_cd remaining visible "
            "first_seen delay distance_sq reach guard_ok dodge_ok active_until parry_veto guard_roll "
            "guard_weight decision prefix_length parity_target").split(),
    draws="tick actor seq parry_key can_influence roll timing_roll reason selected willingness".split(),
    timeline=("tick sta hp other_sta other_hp x z other_x other_z phase recover next_basic guard posture "
              "dodge_until dodge_cd parry_until parry_cd parry_recovery control down stagger_until "
              "knockdown_recovery guard_lock cast regen_block basic_state_ready visible").split(),
    proposals=PROPOSAL, defense="seq tick actor kind reason attack_seq".split(),
    clipping="tick actor reason before offered credited clipped".split(),
)
ARMS = ("00", "01", "10", "11", "contact", "reserve")
LAST_DUE = 35
RECOVER = 12


def decide(arm, slot, remaining, sta):
    """Only invoked after the native ledger offers this action. Slot is probe-only."""
    if arm in ("contact", "reserve"):
        return Choice(arm).choose(new_attack=False, remaining=remaining, stamina=sta)
    if slot is None:
        return False
    if arm == "early":
        return remaining == (1 if slot == 0 else 0)
    return arm[slot] == "1" and remaining == 0


def blockers(a, t, visible, seen, delay, distance2, reach, variant, remaining, orders):
    # Separate simultaneous failures, including those before ledger.propose.
    gates = dict(unseen=not visible, reaction=seen is None or t < seen + delay,
        distance=distance2 > reach**2, unsupported=variant not in VARIANTS, timing=remaining not in (0, 1),
        orders=not orders, dead=a.hp <= 0 or a.state == "dead", down=a.is_downed,
        parry=a.parry_target_id is not None or t < a.parry_recovery_until_tick,
        stun=a.control_state == "stun", stagger=t < a.hit_stagger_until_tick,
        knockdown=t < a.knockdown_recovery_until_tick, guard_lock=t < a.guard_lockout_until_tick,
        casting=a.current_cast_skill_id is not None, committed=a.attack_phase in ("startup", "active"),
        recovery=t < a.attack_recovery_until_tick, active=t < a.dodge_until_tick, posture=a.posture_current <= 0,
        guarding=a.guard_active, cooldown=t < a.dodge_cooldown_until_tick,
        floor=a.stamina < 10, reserve=10 <= a.stamina < 12)
    return [k for k, veto in gates.items() if veto]


def signature(r):
    # Event seq is local. Identity includes both combatants and both clocks.
    return r[1:6]


def regen_offer(a, reason):
    return {"idle": stamina.IDLE_REGEN_PER_TICK, "guard": stamina.GUARD_REGEN_PER_TICK,
            "retreat_distance_gain": stamina.RETREAT_REGEN_PER_TICK}[reason] * (1 - injury_penalty(a, "TORSO"))


def credit(before, offered, cap):
    return min(cap, before + offered) - before


class Probe(Trace):
    """Observer installed on a single new kernel. Never chooses a variant or a target."""
    def __init__(self, k, hero, arm, fixed):
        super().__init__(k, arm, hero.hero_id, None, None)
        self.mode = arm
        self.fixed = fixed
        self.focal = [None, None]
        self.timeline, self.flow, self.clipping, self.frames, self.draws = [], [], [], [], []
        self.native_guard = kernel.choose_active_defense
        self.native_regen = kernel.apply_stamina_regen_for_tick

    def tick(self, context):
        if self.context is None:
            self.balance = {k: a.stamina for k, a in context.combatants_by_id.items()}
            self.emit = context.emitter.emit
            context.emitter.emit = self.observe_event
        super().tick(context)
        a = context.combatants_by_id[self.cid]
        b = next(x for x in context.combatants_by_id.values() if x is not a)
        t = context.current_tick
        assert self.balance == {k: x.stamina for k, x in context.combatants_by_id.items()}
        self.timeline.append([t, a.stamina, a.hp, b.stamina, b.hp, a.position_x_cm, a.position_z_cm,
            b.position_x_cm, b.position_z_cm, a.attack_phase, a.attack_recovery_until_tick, a.next_basic_attack_tick,
            a.guard_active, a.posture_current, a.dodge_until_tick, a.dodge_cooldown_until_tick, a.parry_active_until_tick,
            a.parry_cooldown_until_tick, a.parry_recovery_until_tick, a.control_state, a.is_downed,
            a.hit_stagger_until_tick, a.knockdown_recovery_until_tick, a.guard_lockout_until_tick,
            a.current_cast_skill_id, a.stamina_regen_blocked_until_tick, can_basic_attack(a, t),
            ident(b) in context.perception_runtime.seen_this_tick(a, t)])

    def observe_event(self, **kw):
        e = self.emit(**kw)
        if _name(e) in ("STAMINA_SPENT", "STAMINA_RESTORED"):
            cid = e.actor_combatant_id
            a = self.context.combatants_by_id[cid]
            before, after = self.balance[cid], a.stamina
            delta = after - before
            reason = e.payload["reason"]
            assert round(abs(delta), 3) == e.payload["amount"]
            offered = regen_offer(a, reason) if _name(e) == "STAMINA_RESTORED" else None
            if offered is not None:
                assert delta == credit(before, offered, stamina.stamina_max(a))
            self.flow.append([e.seq, e.tick, cid, reason, delta, before, after, offered])
            self.balance[cid] = after
        return e

    def regen(self, *, context, combatant):
        a, t = combatant, context.current_tick
        before = a.stamina
        result = self.native_regen(context=context, combatant=a)
        if (t >= a.stamina_regen_blocked_until_tick and a.hp > 0 and a.state != "dead"
                and a.stamina == stamina.stamina_max(a)):
            reason = ("retreat_distance_gain" if a.retreat_mode_active and a.retreat_distance_gain_cm > 0 else
                      "guard" if a.ai_state in ("guarding", "blocking") else "idle" if a.state == "active" else None)
            if reason:
                offered = regen_offer(a, reason)
                gained = a.stamina - before
                assert gained == credit(before, offered, stamina.stamina_max(a))
                self.clipping.append([t, ident(a), reason, before, offered, gained, max(0, offered - gained)])
        return result

    def defense(self, *, context, actor):
        a, t = actor, context.current_tick
        b = next(x for x in context.combatants_by_id.values() if x is not a)
        if not b.pending_basic_attack or b.pending_basic_attack["target_id"] != ident(a):
            return self.native_guard(context=context, actor=a)
        seq = b.attack_start_seq
        strike = context.events[seq]
        p = strike.payload
        variant, remaining = p["attack_variant"], p["active_tick"] - t
        visible = ident(b) in context.perception_runtime.seen_this_tick(a, t)
        # Re-evaluate only the deterministic, side-effect-free current parry preview.
        # The probe never receives the roll. Compare keys only for applicable draws.
        preview = parry.preview_parry_decision(context=context, actor=a, source=b)
        if preview:
            key = hashlib.sha256(f"{context.seed_fingerprint}|{ident(a)}|{seq}|parry".encode()).hexdigest()
            why = preview["parry_rejected_reason"]
            used = why in (None, "tactical_preference", "wait_for_window")
            self.draws.append([t, ident(a), seq, key, used, preview["parry_roll"],
                preview["parry_timing_roll"], why, preview["selected"], preview["parry_willingness"]])
        if ident(a) != self.cid:
            return self.native_guard(context=context, actor=a)

        # The forward rule binds only an already announced attack. Never seek a
        # replacement when a selected attack is cancelled or becomes unaffordable.
        sig = [strike.tick, p["active_tick"], ident(b), ident(a), variant]
        if visible and variant in VARIANTS:
            if self.fixed:
                if sig in self.fixed:
                    self.focal[self.fixed.index(sig)] = seq
            elif (self.focal[0] is not None and seq != self.focal[0] and self.focal[1] is None
                  and p["active_tick"] <= LAST_DUE):
                self.focal[1] = seq

        d2 = (a.position_x_cm-b.position_x_cm)**2 + (a.position_z_cm-b.position_z_cm)**2
        seen = a.incoming_attack_observed.get(f"{ident(b)}:{strike.tick}")
        if seen is None and ident(b) in a.visible_target_ids and d2 <= 180**2:
            seen = t
        delay, reach = parry.reaction_delay(a), p["basic_attack_range_cm"]
        vetoes = blockers(a, t, visible, seen, delay, d2, reach, variant, remaining,
                          _orders_allow(a.snapshot, b.snapshot))
        roll, weight = guard.defense_preference(context, a, b, variant, strike.tick)
        body = digest([body_key(context, a), [[x.facing_deg, x.injuries, x.ai_state,
            x.parry_cooldown_until_tick, x.last_posture_pressure_tick, x.stamina_regen_blocked_until_tick,
            x.chain_depth, x.chain_window_until_tick, x.counter_window_expires_tick,
            x.last_defense_outcome, x.last_defense_tick, x.last_basic_attack_outcome]
            for x in (a, b)], b.dodge_cooldown_until_tick, b.dodge_until_tick])
        frame = [seq, t, a.stamina, False, None, vetoes, None, _rng(context) if remaining in (0,1) and variant in VARIANTS else None, None, body, a.dodge_cooldown_until_tick,
                 a.parry_cooldown_until_tick, remaining, visible, seen, delay, d2, reach,
                 guard.can_guard(a, t), guard.can_dodge(a, t), a.dodge_until_tick,
                 bool(preview and preview["selected"]), roll, weight, None, len(context.events), a.parry_target_id]
        result = self.native_guard(context=context, actor=a)
        records = self.rows.get(seq, {}).get("frames", [])
        f = records[-1] if records and records[-1]["tick"] == t else {}
        frame[3] = "choice" in f
        frame[4] = f.get("normal_choice")
        frame[24] = f.get("choice")
        if frame[4] not in ("no_guard", None):
            vetoes.append("normal:" + frame[4])
        if frame[21]:
            vetoes.append("selected_parry")
        if frame[3]:
            assert not vetoes and frame[4] == "no_guard" and f["prefix_length"] == frame[25]
            frame[6:8] = f["state_sha256"], f["rng_sha256"]
        elif not vetoes:
            vetoes.append("no_offer:" + f.get("reason", "no_signal"))
        self.frames.append(frame)
        return result

    def propose(self, context, actor, enemy, current, **kw):
        base = super().propose(context, actor, enemy, current, **kw)
        if ident(actor) != self.cid:
            return base
        seq = enemy.attack_start_seq
        row = self.rows.get(seq)
        if not row or row.get("decision_tick") != context.current_tick:
            return base
        f = row["frames"][-1]
        assert not base and current == "no_guard" and f["visible"] and f["dodge"]
        if not self.fixed and self.focal[0] is None and row["active_tick"] <= LAST_DUE:
            self.focal[0] = seq
        slot = self.focal.index(seq) if seq in self.focal else None
        if slot == 1 and self.mode not in ("contact", "reserve") and self.reference:
            if [row["signal_tick"], row["active_tick"], row["source"], row["target"], row["variant"]] != self.reference[1]:
                return False
        wanted = decide(self.mode, slot, f["remaining"], f["stamina"])
        if wanted:
            row.update(choice="dodge", reason="selected")
            f.update(choice="dodge", reason="selected")
        return wanted


def project(initial, sim, probe, witness, full):
    trace = witness.export(sim)
    obs = probe.export(sim)
    assert trace["rng"] == obs["rng"]
    events = [e.model_dump(mode="json") for e in sim.events]
    own = probe.cid
    hp = {a.combatant_id: a.starting_hp for a in initial.participants}
    loss = {}
    defenses = []
    for e in sim.events:
        kind = _name(e)
        if kind == "DAMAGE":
            target = e.target_ids[0]
            loss[e.seq] = hp[target] - e.payload["remaining_hp"]
            hp[target] -= loss[e.seq]
            assert loss[e.seq] == min(loss[e.seq] + hp[target], e.payload["amount"])
        if kind.startswith(("GUARD_", "PARRY", "BLOCK", "PERFECT_BLOCK", "COUNTER_")):
            defenses.append([e.seq, e.tick, e.actor_combatant_id, kind,
                             e.payload.get("reason"), e.payload.get("attack_seq")])
    assert hp == {k: a.hp for k, a in probe.context.combatants_by_id.items()}
    for f in probe.frames:
        if f[3]:
            f[8] = digest(events[:f[25]])
    attacks = []
    for r in trace["attacks"]:
        seq = r["seq"]
        row = probe.rows.get(seq, {})
        o, pay = row.get("outcome") or {}, row.get("start") or {}
        policy = pay.get("tick") if pay.get("policy") else None
        terminal = r["terminal_seq"]
        last = sim.events[terminal] if terminal is not None else None
        result = _name(last) if last else r["outcome"]
        hit_key = None
        if r["kind"] != "counter" and result in ("DAMAGE", "DODGE", "MISS"):
            parts = (initial.seed_fingerprint, initial.battle_uuid, str(last.tick), r["actor"],
                     r["target"], "basic", "basic", "", "hit")
            h = hashlib.sha256("|".join(parts).encode()).digest()
            hit_key = h.hex()
            assert r["hit_roll"] == round(int.from_bytes(h[:8], "big") / 2**64, 12)
            if r["target"] == own:
                assert o["hit_key"] == hit_key and o["seq"] == terminal
        attacks.append([seq, r["tick"], r["due"], r["actor"], r["target"], r["variant"],
                        last.tick if last else None, result, r["damage"], hit_key, r.get("hit_roll"), policy,
                        loss.get(terminal, 0), terminal, r["cost"], r["kind"], r.get("hit_chance"),
                        r.get("crit_roll"), r["outcome"], o.get("threshold_without_active"),
                        o.get("in_window"), r["charge"]])
    a = probe.context.combatants_by_id[own]
    result = dict(events=digest(events), terminal=digest(sim.final_combatant_states),
        rng=trace["rng"], order=trace["order"], ticks=sim.total_ticks, end=sim.end_reason,
        event_count=len(events), win=int(sim.winner_team == a.snapshot.team_id)
        if full or sim.end_reason != "time_limit" else None, end_sta=a.stamina, final_hp=hp,
        flow=probe.flow, attacks=attacks, frames=probe.frames, draws=probe.draws,
        defense=defenses, proposals=trace["proposals"], clipping=probe.clipping, timeline=probe.timeline,
        focal=probe.focal, ledger=obs["totals"])
    result.update(metrics(result, own, sim.total_ticks))
    assert result["dodge_sta"] == 6 * (obs["totals"]["attempts"] + obs["totals"]["baseline_attempts"])
    return result


def metrics(row, own, through):
    incoming = outgoing = dodge = regen = guards = parries = spent = starts = 0
    for attack in row["attacks"]:
        starts += int(attack[3] == own and attack[1] <= through)
        if attack[6] is not None and attack[6] <= through:
            if attack[3] == own:
                outgoing += attack[8]
            else:
                incoming += attack[8]
    for _, t, cid, why, delta, *_ in row["flow"]:
        if t <= through and cid == own:
            if why == "dodge_attempt":
                dodge -= delta
            guards += int(why == "guard_enter")
            parries += int(why == "parry")
            spent -= min(delta, 0)
            regen += max(delta, 0)
    return dict(incoming=incoming, outgoing=outgoing, dodge_sta=dodge, score=outgoing-incoming-.02*dodge,
                starts=starts, guards=guards, parries=parries, spent=spent, regen=regen)


def run(initial, case, arm):
    """One and only one kernel entry per budget reservation, including controls."""
    full = case["kind"] == "full"
    k = kernel.CombatV2SimulationKernel(max_ticks=1200 if full else LAST_DUE + RECOVER + 1)
    if arm == "bare":
        sim = k.run_battle(initial)
        return dict(events=digest([e.model_dump(mode="json") for e in sim.events]),
                    terminal=digest(sim.final_combatant_states), ticks=sim.total_ticks)
    hero = next(a for a in initial.participants if a.combatant_id == case["own"])
    probe = Probe(k, hero, arm, case.get("anchors"))
    probe.reference = case.get("reference")
    witness = StrikeObserver(k, arm)
    with patch.object(kernel, "choose_active_defense", probe.defense), \
         patch.object(kernel, "apply_stamina_regen_for_tick", probe.regen):
        sim = k.run_battle(initial)
    return project(initial, sim, probe, witness, full)
