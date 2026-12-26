"""Stage 3.4B, paired current-STA probe. No training, publication or persistence.

The only entry point doing combat is run(emit, check), called by the bounded
study runner. collect() and plan() read files and construct inputs only.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
import hashlib
import itertools
import json
from pathlib import Path

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2 import chain_config, defense_config, dodge_policy, parry_config
from app.services.combat_v2.counter_runtime import COUNTER_COST
from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
from tests.stage3_1_trace import install_trace
from tests.stage3_2_exchange import ordinary
from tests.stage3_3_strikes import FRAME, PROPOSAL, FLOW, StrikeObserver, ident

SERVER = Path(__file__).resolve().parents[1]
OLD = SERVER.parent / "artifacts/stage3_3_v2-20261220-0700"
VERIFICATION = "5817096ba529412c4b0e2415d2b4c0b2c4fc4c257e29b9ee5003ef7c1476b73b"
ARMS = ("ordinary", "384", "contact")
RESOURCES = ("original", "lower")
GUARD = defense_config.GUARD_MIN_STAMINA
RESERVE = defense_config.DODGE_ATTEMPT_COST + 6
KEYS = ("events", "terminal", "rng", "win", "end", "event_count")
METRICS = ("outgoing", "incoming", "score", "win", "ticks", "dodge_sta", "displaced",
           "starts", "contacts", "landed", "damaging", "denied_attacks", "denied_dodge_frames")


def _read(name, expected):
    raw = (OLD / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"changed evidence: {name}")
    return json.loads(raw)


@lru_cache(maxsize=1)
def _pins():
    return _read("verification.json", VERIFICATION)["evidence_sha256"]


def _old(name):
    return _read(name, _pins()[name])


def _sources():
    protocol = _old("dose-protocol.json")
    strike = _old("strike-plan.json")
    for source, expected in {**protocol["source"], **strike["hashes"]}.items():
        if hashlib.sha256((SERVER / source).read_bytes()).hexdigest() != expected:
            raise ValueError(f"changed reference code: {source}")
    schema = _old("dose-raw/strike-schema.json")
    assert (schema["proposals"], schema["frames"], schema["stamina"]) == (PROPOSAL, FRAME, FLOW)
    assert protocol["roster"] == _pins()["roster.json"]
    return protocol, strike


def _arm_path(room, arm):
    return f"dose-raw/room-{room['room']}-{arm}.json"


def _model(room):
    index = room["student"]
    path = f"dose-raw/{index}/decisions.json"
    lock = _old("dose-lock-decisions.json")
    assert lock["hashes"][path] == _pins()[path] and lock["protocol"] == _pins()["dose-protocol.json"]
    candidate = _old(path)["384"]["selected"]
    assert dodge_policy.validate_policy(candidate, _old("roster.json")[index]["hero_id"])
    return candidate


def _snapshot(room, resource):
    """Rebuild through ordinary() and model validation, NOT an effective-stat edit.

    Production generates a new tape for each checksum. Here only the external
    random tape is paired, as in stage3_3_stats.project. Keep BOTH identifiers:
    basic hit and variant keys use battle_uuid as well as seed_fingerprint.
    """
    roster = _old("roster.json")
    hero, opponent = roster[room["student"]], roster[room["opponent"]]
    assert hero["primary_role"] == "SUPPORT"
    assert all(p["starting_stamina"] == p["stamina_base"] and not p["skills"] for p in (hero, opponent))
    control = ordinary(hero, opponent, room)
    assert control.mode == "one_v_one" and control.combat_profile is None
    assert (control.seed_fingerprint, control.battle_uuid) == (room["seed"], room["battle"])
    baseline = control.model_dump(mode="json")
    assert digest(baseline) == room["frozen_input"] and control.snapshot_checksum == room["snapshot"]
    if resource == "original":
        return control
    assert resource == "lower" and 0 <= hero["starting_stamina"] < opponent["stamina_base"]
    depleted = CombatantSnapshot.model_validate({**opponent, "starting_stamina": hero["starting_stamina"]})
    generated = ordinary(hero, depleted.model_dump(mode="json"), room)
    fields = generated.model_dump(mode="python")
    fields.update(seed_fingerprint=control.seed_fingerprint, battle_uuid=control.battle_uuid)
    changed = InitialBattleState.model_validate(fields)
    assert changed.snapshot_checksum != control.snapshot_checksum
    baseline["snapshot_checksum"] = changed.snapshot_checksum
    other = next(p for p in baseline["participants"] if p["team_id"] != room["side"])
    other["starting_stamina"] = hero["starting_stamina"]
    assert baseline == changed.model_dump(mode="json")
    return changed


def plan():
    protocol, _ = _sources()
    inputs = []
    for room in protocol["rooms"]:
        original, lower = (_snapshot(room, r) for r in RESOURCES)
        student, other = sorted(original.participants, key=lambda a: a.team_id != room["side"])
        assert dodge_policy._orders_allow(student, other)
        inputs.append(dict(**room, learner=f"R{room['student']+1:02}", enemy=f"R{room['opponent']+1:02}",
                           starts_and_caps=[student.stamina_base, other.stamina_base],
                           deficit=other.stamina_base - student.stamina_base,
                           roles=[student.primary_role, other.primary_role], reduced_snapshot=lower.snapshot_checksum,
                           reduced_input=digest(lower.model_dump(mode="json")), policy384=_model(room)["checksum"],
                           control_sha256={arm: _pins()[_arm_path(room, arm)] for arm in ARMS}))
    assert [r["deficit"] for r in inputs] == [11, 13, 17, 16, 19, 18]
    jobs = [[r["room"], arm, resource] for arm in ARMS for r in inputs for resource in RESOURCES]
    cost = [_old(_arm_path(r, a)) for r in inputs for a in ARMS]
    return dict(inputs=inputs, schedule=jobs, columns=["room", "arm", "resource"],
                max_new_full=len(jobs), reference_sha256=VERIFICATION,
                estimate=dict(duplicate_prior_cpu_s=2*sum(x["cpu"] for x in cost),
                              duplicate_prior_wall_s=2*sum(x["wall"] for x in cost),
                              basis="twice matching historical kernel times; excludes postprocessing and new trace cost"),
                design="Same room, side, frozen seed AND UUID. Change only opponent starting_stamina; "
                       "recompute snapshot checksum. All participants already at cap; own increase BLOCKED. "
                       "No capacity modification, rerolls or outcome-dependent repeats.",
                arm_order="ordinary; original selected but unapproved 384; fixed legal contact rule. "
                          "For each pair verify unchanged control against frozen event/end/RNG hashes first.",
                endpoints=list(METRICS), denial="Count actual unpaid basic requests separately from "
                "blocked windows, chains and low-STA signals; check other gates. Count frames and distinct threats.",
                divergence="First raw event, first changed action/event excluding spawn and resource levels, "
                           "first changed attack start and first changed planner proposal; never align by seq alone.")


def _next_attack(trace, cid, tick):
    row = next((r for r in trace["attacks"] if r["actor"] == cid and r["tick"] >= tick), None)
    if row:
        return [row[k] for k in ("tick", "seq", "variant", "cost", "outcome", "damage")]
    return None


def _regen(trace, cid, tick):
    return [s[3:] for s in trace["stamina"] if s[1] == tick and s[2] == cid and s[4] > 0]


def _unpaid(trace):
    rows = []
    for raw in trace["proposals"]:
        p = dict(zip(PROPOSAL, raw, strict=True))
        if p["reason"] != "insufficient_sta":
            continue
        tick, cid, sta = p["tick"], p["actor"], p["sta"]
        need = p["required_if_chosen"]
        assert p["start_seq_if_committed"] is None and need > sta
        rows.append(dict(proposal=raw, deficit=round(need - sta, 6), regen=_regen(trace, cid, tick),
                         next_actual=_next_attack(trace, cid, tick)))
    return rows


def _archived_witness(strike, key, seq):
    fixture = next(r for r in strike["fixtures"] if r["spec"]["key"] == key)
    path = f"strike-raw/{key}-ordinary.json"
    raw = _old(path)
    assert fixture["cohort"] == "archived" and fixture["input"] == raw["input_sha256"]
    t = raw["trace"]
    rows = {r["seq"]: r for r in t["attacks"]}
    attack = rows[seq]
    incoming = rows[attack["pre"]["threat"]]
    frame = next(d for d in raw["baseline_decisions"] if d["seq"] == incoming["seq"] and d["tick"] == attack["tick"])
    assert attack["pre"]["actionable"] and attack["pre"]["threat_guard"] == "no_guard" and not frame["paid"]
    assert attack["kind"] == "ordinary" and attack["tick"] == attack["prior_deadline"]
    assert attack["result_event"] == "DAMAGE" and attack["damage"] == incoming["damage"] == 6
    return dict(fixture=fixture, source=path, sha256=_pins()[path], order=t["order"], proof=raw["proof"],
                proposal=t["proposals"][attack["proposal"]], defense=frame, incoming=incoming, attack=attack,
                stamina=[s for s in t["stamina"] if s[1] == attack["tick"] and s[2] == attack["actor"]])


def collect():
    """Read-only baseline count: no kernel, no fitted policy, no imaginary attacks."""
    protocol, strike = _sources()
    baseline = []
    for room in protocol["rooms"]:
        path = _arm_path(room, "ordinary")
        original = _old(path)
        assert original["input"] == room["frozen_input"]
        t = original["trace"]
        assert original["rng"] == t["rng"] and t["battle"] == room["battle"]
        assert all(original[k] == _old(_arm_path(room, "restore"))[k] for k in KEYS)
        baseline.append(dict(room=room["room"], actor=original["own"], input=original["input"],
                             sha256=_pins()[path], attacks=_unpaid(t), summary=original["summary"],
                             holds={cid: r["time_by_reason"] for cid, r in t["actors"].items()}))
    return dict(ordinary=baseline, columns=dict(proposals=PROPOSAL, frames=FRAME, stamina=FLOW,
                next_actual=["tick", "seq", "variant", "cost", "outcome", "damage"]),
                witnesses=[_archived_witness(strike, "room-4-0", 267), _archived_witness(strike, "room-5-1", 881)],
                wait="NOT RUN: neither a free WAIT command nor a learner-controlled attack branch exists.",
                refs=["tests/stage3_3_stats.py:137", "tests/stage3_2_exchange.py:115",
                      *["app/services/combat_v2/" + p for p in (
                          "runtime_models.py:259", "runtime_factory.py:37", "stamina_runtime.py:41", "stamina_runtime.py:252",
                          "hero_combat_resolver.py:114", "snapshot_builder.py:416", "snapshot_builder.py:460",
                          "guard_runtime.py:19", "guard_runtime.py:321", "dodge_policy.py:114", "effect_runtime.py:287",
                          "attack_variant_runtime.py:75", "chain_runtime.py:91", "recovery_runtime.py:88",
                          "simulation_kernel.py:492", "simulation_kernel.py:530", "simulation_kernel.py:565",
                          "simulation_kernel.py:709", "simulation_kernel.py:2836", "simulation_kernel.py:3032")]])


class _Observer(StrikeObserver):
    """Only sample the kernel's existing callbacks, never re-evaluate an AI roll."""

    def __init__(self, kernel, run):
        super().__init__(kernel, run)
        self.low = []
        self.rejected = []
        self.actions = []

    def tick(self, context):
        # A per-tick sink for the existing record_decision_trace calls only.
        # No global hooks, trace persistence, changes to events or actor fields.
        assert context.decision_trace_recorder is None
        context.decision_trace_recorder = self
        try:
            super().tick(context)
        finally:
            context.decision_trace_recorder = None

    def record_manual(self, *, tick, actor, reason, raw_payload, **kw):
        if actor is None:
            return
        raw = raw_payload or {}
        cid = ident(actor)
        action = kw.get("selected_combat_action")
        # Only actual executors count as starts. Keep planner-level rejections
        # separate: a punish can be rejected immediately before a normal swing.
        if reason in ("recovery_response", "chain_decision", "parry_decision", "active_defense"):
            self.actions.append([tick, cid, reason, action, raw.get("attack_variant"),
                                 raw.get("chain_rejected_reason") or raw.get("punish_rejected_reason")
                                 or raw.get("parry_rejected_reason")])
        more = []
        if reason == "basic_attack_blocked_not_enough_stamina":
            costs = {raw["attack_variant"]: basic_attack_stamina_cost(raw["attack_variant"])}
        elif reason == "recovery_response" and raw.get("punish_rejected_reason") == "not_enough_stamina":
            variant = raw["attack_variant"]
            costs = {variant: basic_attack_stamina_cost(variant)}
            if defense_config.ATTACK_STARTUP_TICKS[variant] >= raw["target_recovery_ticks_remaining"]:
                more.append("startup_exceeds_window")
        elif reason == "chain_decision" and raw.get("chain_rejected_reason") == "low_stamina":
            choices = (chain_config.CHAIN_BLOCK_TRANSITIONS if raw["chain_previous_outcome"] == "block"
                       else chain_config.CHAIN_ALLOWED_TRANSITIONS)[raw["chain_previous_variant"]]
            costs = {v: basic_attack_stamina_cost(v) * chain_config.CHAIN_STAMINA_MODIFIER for v in choices}
        elif kw.get("counter_rejected_reason") == "not_enough_stamina":
            costs = {"counter": COUNTER_COST}
            target = self.context.combatants_by_id[kw["target"]]
            if self.kernel._distance_cm(actor, target) > self.kernel._counter_range_cm(actor):
                more.append("range")
            if not self.kernel._basic_attack_line_clear(self.context, actor, target):
                more.append("line")
            if not self.kernel._counter_state_can_react(actor, current_tick=tick):
                more.append("state")
        elif reason == "parry_decision" and raw.get("parry_rejected_reason") == "not_enough_stamina":
            from app.services.combat_v2.parry_runtime import front_arc, contact
            costs = {"parry": parry_config.PARRY_STAMINA_COST}
            enemy = self.context.combatants_by_id[kw["target"]]
            if not front_arc(enemy, actor):
                more.append("outside_arc")
            if not contact(self.context, enemy, actor):
                more.append("no_contact")
        else:
            return
        self.rejected.append(dict(tick=tick, actor=cid, reason=reason, costs=costs,
                                  sta=round(actor.stamina, 6), min_deficit=round(min(costs.values()) - actor.stamina, 6),
                                  also=more, selected=action, executed=kw.get("executed_actions")))

    def signal(self, *, actor, enemy_id, tick, attack, seen_now, reaction_delay, guard, dodge):
        super().signal(actor=actor, enemy_id=enemy_id, tick=tick, attack=attack, seen_now=seen_now,
                       reaction_delay=reaction_delay, guard=guard, dodge=dodge)
        if actor.stamina >= RESERVE or attack.payload["attack_variant"] not in dodge_policy.VARIANTS:
            return
        enemy = self.context.combatants_by_id[enemy_id]
        first = actor.incoming_attack_observed[f"{enemy_id}:{enemy.attack_started_tick}"]
        remaining = attack.payload["active_tick"] - tick
        if tick < first + reaction_delay or remaining not in (0, 1):
            return
        # Exhaustive concurrent non-resource vetoes in can_guard/can_dodge and
        # the visible reaction gate. Do not call a selector on an illegal view.
        distance2 = (actor.position_x_cm - enemy.position_x_cm)**2 + (actor.position_z_cm - enemy.position_z_cm)**2
        locks = dict(dead=actor.hp <= 0 or actor.state == "dead", down=actor.is_downed,
                     parry=actor.parry_target_id is not None or tick < actor.parry_recovery_until_tick,
                     stun=actor.control_state == "stun", stagger=tick < actor.hit_stagger_until_tick,
                     knockdown=tick < actor.knockdown_recovery_until_tick,
                     guard_lock=tick < actor.guard_lockout_until_tick, cast=actor.current_cast_skill_id is not None,
                     committed=actor.attack_phase in ("startup", "active"), recovery=tick < actor.attack_recovery_until_tick,
                     dodging=tick < actor.dodge_until_tick, posture=actor.posture_current <= 0, guard=actor.guard_active,
                     cooldown=tick < actor.dodge_cooldown_until_tick, unseen=enemy_id not in seen_now,
                     range=distance2 > attack.payload["basic_attack_range_cm"]**2,
                     orders=not dodge_policy._orders_allow(actor.snapshot, enemy.snapshot))
        need = GUARD if actor.stamina < GUARD else RESERVE
        self.low.append(dict(actor=ident(actor), seq=attack.seq, tick=tick, remaining=remaining,
            variant=attack.payload["attack_variant"], first=first, delay=reaction_delay,
            sta=round(actor.stamina, 6), guard=guard, dodge=dodge, need=need,
            deficit=round(need - actor.stamina, 6), to_reserve=round(RESERVE - actor.stamina, 6),
            also=[k for k, v in locks.items() if v]))

    def audit(self, trace, own):
        for r in self.low:
            threat = self.by_seq[r["seq"]]
            f = next(f for f in threat["frames"] if f[0] == r["tick"])
            if f[15] not in (None, "no_guard"):
                r["also"].append(f[15])
            if r["also"]:
                status = "other_veto"
            elif r["need"] == GUARD:
                status = "guard_floor"  # physical gate; selector was NOT called
            elif r["dodge"] and f[15] == "no_guard":
                status = "reserve" if r["actor"] == own else "no_policy_opponent"
            else:
                status = "unresolved"
            r.update(status=status, normal=f[15], outcome=threat["outcome"], damage=threat["damage"],
                     regen_after_defense=_regen(trace, r["actor"], r["tick"]))
        for r in self.rejected:
            r.update(regen_same_tick=_regen(trace, r["actor"], r["tick"]),
                     next_actual=_next_attack(trace, r["actor"], r["tick"]))
        return dict(low=self.low, rejected=self.rejected, unpaid=_unpaid(trace))


def _projection(events, trace, observer):
    """A changed stamina field at spawn is not a changed combat decision."""
    actions = []
    for event in events:
        p, kind = event["payload"], event["event_type"]
        if kind in ("BATTLE_STARTED", "SPAWN", "STAMINA_RESTORED", "STAMINA_EXHAUSTED", "STAMINA_RECOVERED"):
            continue
        actions.append([event["tick"], event["actor_combatant_id"], kind, event["target_ids"],
                        p.get("attack_variant"), p.get("reason"), p.get("amount"), p.get("outcome"),
                        p.get("to"), p.get("movement_reason")])
    return dict(raw=events, actions=actions, reactions=observer.actions,
                starts=[[r[k] for k in ("tick", "actor", "kind", "variant", "cost")] for r in trace["attacks"]],
                planner=[[p[i] for i in (0, 1, 2, 3, 10, 11)] for p in trace["proposals"]])


def _first(left, right):
    for i, (a, b) in enumerate(itertools.zip_longest(left, right)):
        if a != b:
            return dict(index=i, original=a, lower=b)
    return None


def _fight(initial, room, arm, resource, check):
    own = next(p for p in initial.participants if p.team_id == room["side"])
    cid = own.combatant_id
    kernel = CombatV2SimulationKernel()
    model = _model(room) if arm == "384" else None
    if model is not None:
        kernel.dodge_policies = {own.hero_id: model}
    key = f"sta:{room['room']}:{arm}:{resource}"
    defense = install_trace(kernel, run=key, hero_id=own.hero_id, comparator="contact" if arm == "contact" else None)
    observer = _Observer(kernel, key)
    check()
    sim = kernel.run_battle(initial)
    events = [e.model_dump(mode="json") for e in sim.events]
    trace = observer.export(sim)
    obs = defense.export(sim)
    assert trace["rng"] == obs["rng"]
    if model is not None:
        ledger = kernel.dodge_counters[str(own.hero_id)]
        assert ledger["policy_checksum"] == model["checksum"]
        assert all(ledger[k] == obs["totals"][k] for k in ("opportunities", "attempts", "confirmed", "unknown"))
    denials = observer.audit(trace, cid)
    displaced = sum(f["normal_choice"] != "no_guard" for r in obs["rows"]
                    for f in r["frames"] if f.get("choice") == "dodge")
    attacks = [r for r in denials["rejected"] if r["reason"] == "basic_attack_blocked_not_enough_stamina"]
    assert len(attacks) == len(denials["unpaid"])
    sides = {}
    for actor in initial.participants:
        who = actor.combatant_id
        counts = trace["actors"][who]
        flow = [s for s in trace["stamina"] if s[2] == who]
        denied = [r for r in attacks if r["actor"] == who]
        low = [r for r in denials["low"] if r["actor"] == who]
        sides["learner" if who == cid else "opponent"] = dict(
            id=who, sta=actor.starting_stamina, cap=actor.stamina_base, hp=actor.starting_hp,
            **{k: counts[k] for k in ("starts", "complete", "landed", "damaging", "damage", "end_hp",
                                      "end_sta", "locked_ticks", "time_by_reason", "outcomes")},
            regen=round(sum(s[4] for s in flow if s[4] > 0), 6),
            spent=round(-sum(s[4] for s in flow if s[4] < 0), 6),
            dodge_sta=-sum(s[4] for s in flow if s[3] == "dodge_attempt"),
            denied_attacks=len(denied), low_frames=dict(Counter(r["status"] for r in low)),
            denied_threats=len({r["seq"] for r in low if r["status"] in ("guard_floor", "reserve")}),
            other_rejections=dict(Counter(r["reason"] for r in denials["rejected"] if r["actor"] == who)))
    left, right = sides["learner"], sides["opponent"]
    paid = left["dodge_sta"]
    assert paid == defense_config.DODGE_ATTEMPT_COST * (obs["totals"]["attempts"] + obs["totals"]["baseline_attempts"])
    result = dict(room=room["room"], arm=arm, resource=resource, **sides, denials=denials,
                  input=digest(initial.model_dump(mode="json")), snapshot=initial.snapshot_checksum,
                  policy=model["checksum"] if model else None, events=digest(events), event_count=len(events),
                  terminal=digest(sim.final_combatant_states), rng=trace["rng"], ticks=sim.total_ticks,
                  end=sim.end_reason, win=int(sim.winner_team == room["side"]), order=trace["order"],
                  starts=left["starts"], contacts=left["complete"], landed=left["landed"], damaging=left["damaging"],
                  denied_attacks=left["denied_attacks"], incoming=right["damage"], outgoing=left["damage"],
                  denied_dodge_frames=sum(left["low_frames"].get(s, 0) for s in ("guard_floor", "reserve")),
                  score=round(left["damage"] - right["damage"] - .02 * paid, 6),
                  dodge_sta=paid, displaced=displaced, defense=obs["totals"], first_divergence=None)
    if resource == "original":
        original = _old(_arm_path(room, arm))
        assert all(original[k] == result[k] for k in (*KEYS, "input", "policy", "incoming", "outgoing",
                                                     "score", "dodge_sta", "displaced"))
        assert original["duration_ticks"] == result["ticks"] and original["summary"] == result["defense"]
        result["matches_original"] = True
    return result, _projection(events, trace, observer)


def run(emit, check):
    """No outcome-dependent substitutions; validate each control before its pair."""
    protocol, _ = _sources()
    for arm in ARMS:
        for room in protocol["rooms"]:
            original, before = _fight(_snapshot(room, "original"), room, arm, "original", check)
            emit(original)
            lower, after = _fight(_snapshot(room, "lower"), room, arm, "lower", check)
            assert original["rng"]["initial"] == lower["rng"]["initial"] and original["order"] == lower["order"]
            lower["first_divergence"] = {k: _first(before[k], after[k]) for k in before}
            emit(lower)


def summarize(rows):
    """Retain incomplete pairs in the inventory, never impute a missing effect."""
    series = {(r["room"], r["arm"], r["resource"]): r for r in rows}
    jobs = plan()["schedule"]
    assert len(series) == len(rows) and all(list(k) in jobs for k in series)
    matched, policy, pooled = [], [], {}

    def delta(a, b):
        return {k: round(a[k] - b[k], 6) for k in METRICS}

    for room, arm, resource in jobs:
        row = series.get((room, arm, resource))
        if row is None:
            continue
        original = series.get((room, arm, "original"))
        if original and resource == "lower":
            matched.append(dict(room=room, arm=arm, lower_minus_original=delta(row, original)))
        if arm == "384":
            for other in ("ordinary", "contact"):
                control = series.get((room, other, resource))
                if control:
                    policy.append(dict(room=room, resource=resource, comparator=other,
                                       shadow_minus_comparator=delta(row, control)))
    for arm in ARMS:
        group = [r for r in matched if r["arm"] == arm]
        pooled[arm] = dict(pairs=len(group), totals={k: round(sum(r["lower_minus_original"][k]
                              for r in group), 6) for k in METRICS})
    return dict(rows=rows, matched=matched, totals=pooled, policy=policy,
                incomplete=[j for j in jobs if tuple(j) not in series],
                divergence_columns=dict(actions=["tick", "actor", "event_type", "targets", "variant", "reason",
                                                  "amount", "outcome", "to", "movement_reason"],
                    reactions=["tick", "actor", "decision", "selected", "variant", "rejection"],
                    starts=["tick", "actor", "kind", "variant", "cost"],
                    planner=[PROPOSAL[i] for i in (0, 1, 2, 3, 10, 11)]),
                units="denied_attacks=actual unpaid basic requests, not independent missed attacks. "
                      "denied_dodge_frames=visible in-time signals stopped by the physical 10 floor "
                      "or the 12 reserve with no concurrent observed lock; not a claim that the policy would act. "
                      "Under 10 the guard choice was never evaluated. Other rejections are separate, not additive. "
                      "First divergence: raw=full events, actions=event projection without opening or level effects, "
                      "reactions=traced decisions, starts=committed attacks, planner=proposal reasons.")
