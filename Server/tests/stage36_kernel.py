"""A single offline decision at the end of the genuine chain chooser.

The metered caller reserves one run per play(). Only native tactical declines
of a complete triple after a landed jab can be treated. No reroll, candidate
permutation, mutation of an actor, synthetic debit, or alternative target.
"""
from __future__ import annotations

from math import isfinite

from app.services.combat_v2 import chain_config, stamina_runtime as sta
from app.services.combat_v2.dodge_policy import digest
from tests import stage35_kernel as k
from tests.stage3_1_trace import _rng
from tests.stage3_3_strikes import ident
from tests.stage3_4d_arms import RhythmProbe


ARMS = ("N", "F", "J")
RESERVE = 12
STRIKES = k.STRIKES
COST = {v: sta.basic_attack_stamina_cost(v) * chain_config.CHAIN_STAMINA_MODIFIER for v in STRIKES}
COLUMNS = dict(k.COLUMNS, acceptance_semantics=(
    "chains: pre-policy native decisions of both actors. windows: only own legal landed-jab triples. "
    "applied=enrolled, including N and preserved approvals. mask=eligible declined proposal with "
    "at least 12 STA left after original cost. override=non-native request, not proof of an actual debit. "
    "proposal_cost is the price checked for BOTH F and J; requested_cost is zero for no intervention. "
    "weights contains only the native proposal; variant_map=null. execution_horizon is the actual kernel "
    "limit independent of input kind. Time-limited short endings are not wins."))


def decide(arm, native, proposed, sta, candidates, reason, eligible=True):
    """Only controller information, after the unchanged game preview and willingness test."""
    if arm not in ARMS:
        raise ValueError("unrecognized arm")
    price = COST.get(proposed)
    if not eligible or tuple(candidates or ()) != STRIKES:
        gate = "not_enrolled_or_unavailable"
    elif native != "stop":
        gate = "native_approval"
    elif reason != "tactical_preference":
        gate = "not_tactical"
    elif price is None or type(sta) not in (int, float) or not isfinite(sta):
        gate = "unknown"
    elif sta - price < RESERVE:
        gate = "reserve"
    else:
        gate = "eligible"
    mask = gate == "eligible"
    request = None
    if arm != "N" and mask:
        request = proposed if arm == "F" else "jab"
        # Candidate membership is guaranteed by the complete native preview.
        # The real executor independently checks the selected action again.
        assert request in candidates and sta >= COST[request]
    return dict(native_reason=reason, mask=mask, mask_reason=gate,
                proposal_cost=price, requested_cost=COST.get(request, 0), request=request,
                selected=request or native, override=request is not None,
                refusal="reserve" if gate == "reserve" and arm != "N" else None)


def projection(w, arm):
    """Frozen-window projection; a missing window is not a request."""
    if not w:
        return None
    # 3.5 recorded the native reason in the chains table, not in windows.
    # A complete eligible native decline had exactly one such reason.
    reason = w.get("native_reason", "tactical_preference" if w["native"] == "stop" else None)
    return decide(arm, w["native"], w["proposed"], w["sta"], w["candidates"], reason,
                  eligible=w["applied"])


def matches(row, arm):
    """Same-input alias predicate; caller must also bind input, horizon and prefix."""
    if arm not in ARMS or "windows" not in row:
        return False
    for w in row["windows"]:
        links = [c for c in row["chains"] if c[:4] == [w["tick"], w["own"], w["target"], w["previous_seq"]]]
        if len(links) != 1:
            return False
        native = links[0]
        if not (native[9] and native[4] == w["sta"] and native[5] == w["candidates"]
                and (native[6] or "stop") == w["native"] and native[12] == w["key_hash"]):
            return False
        info = projection(dict(w, native_reason=native[8]), arm)
        if info["selected"] != w["selected"] or w["realized"] != w["selected"]:
            return False
        if w["realized"] == "stop":
            if w["charge_seq"] is not None or w["start_seq"] is not None or w["cost"] != 0:
                return False
        else:
            moves = [a for a in row["attacks"] if a[0] == w["start_seq"]]
            paid = [f for f in row["flow"] if f[0] == w["charge_seq"]]
            if len(moves) != 1 or len(paid) != 1:
                return False
            a, f = moves[0], paid[0]
            if not (w["prefix_length"] <= f[0] < a[0] and a[21] == f[0] and a[15] == "chain"
                    and f[1] == w["tick"] == a[1] and f[2] == w["own"] == a[3] and a[4] == w["target"]
                    and a[5] == w["realized"] and f[3] == "basic_attack_" + a[5]
                    and f[5] == w["sta"] and a[14] == w["cost"] == COST[a[5]]
                    and abs(f[4] + a[14]) <= 1e-8):
                return False
    return True


def _route(native, result):
    if not result["override"]:
        return native
    selected = result["request"]
    assert (native["chain_window_available"] and selected in native["chain_candidates"]
            and native["chain_selected_variant"] is None
            and native["chain_rejected_reason"] == "tactical_preference")
    return dict(native, chain_selected_variant=selected,
                chain_rejected_reason=None, chosen_action="continue_" + selected)


class _Acceptance(k._Chain):
    """Reuse the 3.5 passive traces but never call its three-variant exploration."""

    def chain(self, context, actor):
        # RhythmProbe calls the original choose_chain exactly once and records
        # its digest. Native has already decided whether to accept the proposal.
        native = RhythmProbe.chain(self, context, actor)
        if native is None or ident(actor) != self.cid:
            return native
        t = context.current_tick
        parent = self.witness.by_seq.get(actor.attack_start_seq)
        if not k.eligible(native, parent, tick=t, own=self.cid, target=actor.chain_target_id,
                          previous_seq=actor.attack_start_seq, opened=actor.chain_window_opened_tick,
                          until=actor.chain_window_until_tick):
            return native
        target = context.combatants_by_id[actor.chain_target_id]
        identity = dict(tick=t, own=self.cid, target=ident(target), previous_seq=actor.attack_start_seq)
        enrolled = k.selected_window(identity, self.key, every=self.every, seen=self.seen, enroll=47)
        if not self.every and not self.seen and t <= 47 and not enrolled:
            raise ValueError("expected first triple differs from native history")
        if enrolled:
            self.seen = True
        # An engine-private reconstruction of the existing proposal, not
        # another draw or a feature that may be exposed to a learned selector.
        key_hash = self.chains[-1][-1]
        candidates = native["chain_candidates"]
        proposed = candidates[int.from_bytes(bytes.fromhex(key_hash)[8:16], "big") % len(candidates)]
        accepted = native["chain_selected_variant"] or "stop"
        roll, willingness = native["chain_roll"], native["chain_willingness"]
        assert accepted == (proposed if roll < willingness else "stop")
        if accepted == "stop":
            assert native["chain_rejected_reason"] == "tactical_preference"
        result = decide(self.treatment, accepted, proposed, actor.stamina, candidates,
                        native["chain_rejected_reason"], eligible=enrolled)
        selected = _route(native, result)
        # This is still before the executor. All diagnostics below are read
        # after the request and do not enter F, J or the approval mask.
        threat, diag = k._threat(context, actor, target)
        advantage = actor.initiative_target_id == ident(target) and t < actor.initiative_until_tick
        self.windows.append(dict(**identity, **result, applied=enrolled, native=accepted,
            native_action=native["chosen_action"], action=selected["chosen_action"], proposed=proposed,
            key_hash=key_hash, roll=roll, willingness=willingness, weights={proposed:willingness},
            variant_map=None, candidates=list(candidates), sta=actor.stamina,
            parent_result_seq=parent["terminal_seq"], opened=actor.chain_window_opened_tick,
            until=actor.chain_window_until_tick, prior_recovery=actor.attack_recovery_until_tick,
            prior_deadline=actor.next_basic_attack_tick, distance_sq=k._distance2(actor, target),
            view=k._view(actor, threat, t, advantage), threat_diag=diag,
            line=self.k._basic_attack_line_clear(context, actor, target),
            prefix_length=len(context.events), state=k._state(context), rng=_rng(context),
            actors={ident(x):k._body(self.k,x,t) for x in (actor,target)}))
        return selected


def play(initial, own, ticks, arm, key=None, every=False):
    """One invocation; the outer runner owns both mutexes and reserves it first."""
    if arm not in (*ARMS, "bare", "plain"):
        raise ValueError("unknown arm")
    assert initial.mode == "one_v_one" and initial.combat_profile is None and len(initial.participants) == 2
    assert not (every and key is not None)
    if key is not None:
        assert key["own"] == own and key["tick"] <= 47
    limit = 1200 if ticks is None else ticks
    assert limit in (72, 96, 1200)
    engine = k.kernel.CombatV2SimulationKernel(max_ticks=limit)
    if arm in ("bare", "plain"):
        return dict(k._bare(engine,initial,arm=="bare"),execution_horizon=limit)
    hero, = [a for a in initial.participants if a.combatant_id == own]
    fingerprint = digest(initial.model_dump(mode="json"))
    probe = _Acceptance(engine,hero,arm,key,"choice",every,47)
    probe.witness = k._Witness(engine)
    with k._observer(probe):
        sim = engine.run_battle(initial)
    assert digest(initial.model_dump(mode="json")) == fingerprint
    result = k._export(sim,initial,probe)
    result.update(input=fingerprint,execution_horizon=limit)
    assert sum(w["applied"] for w in result["windows"]) == (
        len(result["windows"]) if every else int(result["focal"] is not None))
    if key is not None:
        assert result["focal"] is not None
    if limit < 1200 and result["end"] == "time_limit":
        assert result["win"] is None and result["ticks"] == limit
    return result
