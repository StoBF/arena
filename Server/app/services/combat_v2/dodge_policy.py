"""One optional, versioned choice in the existing basic-attack reaction.

The deterministic classifier receives a visible variant and coarse distance/timing
only. The controller (not the model) owns legality, orders, health and resource
gates. Neither private traces nor simulation outputs are policy inputs.
"""
from __future__ import annotations

import hashlib
import json
import math

from app.services.combat_v2 import defense_config as rules

SCHEMA = "active_dodge_policy_v1"
FEATURES = "visible_windup_v1"
RULESET = "pvp_legacy_r1_5"
METHOD = "paired_sparse_v1"
CAPABILITY = "active_dodge"
MAJOR = 1
VARIANTS = ("hook", "heavy")
TIMED_SCHEMA = "active_dodge_policy_v2"
TIMED_FEATURES = "visible_contact_v2"
TIMED_METHOD = "supported_context_v2"
TIMED_CELLS = tuple(f"{name}:{tick}" for name in VARIANTS for tick in (0, 1))
MIN_CONTEXT_TRIALS = 8
MIN_CONTEXT_SAVES = 2
THRESHOLDS = (0.20, 0.08)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def validate_policy(policy, hero_id):
    """The storage owner separately verifies approval, epoch and current selection."""
    if type(policy) is not dict or type(hero_id) is not int:
        return False
    timed = policy.get("schema") == TIMED_SCHEMA
    try:
        if (set(policy) != {"schema","hero_id","capability","semantic_major","method","features","ruleset",
                            "training_digest","protocol_digest","parent_revision","parameters","checksum"}
            or policy["schema"] not in (SCHEMA, TIMED_SCHEMA)
            or policy["features"] != (TIMED_FEATURES if timed else FEATURES)
            or type(policy["hero_id"]) is not int or policy["hero_id"] != hero_id or hero_id <= 0
            or type(policy["semantic_major"]) is not int or policy["semantic_major"] != MAJOR
            or policy["capability"] != CAPABILITY or policy["method"] != (TIMED_METHOD if timed else METHOD)
            or policy["ruleset"] != RULESET or type(policy["parent_revision"]) is not int
            or policy["parent_revision"] < 0):
            return False
        for key in ("training_digest", "protocol_digest", "checksum"):
            if (not isinstance(policy[key], str) or len(policy[key]) != 64
                    or any(c not in "0123456789abcdef" for c in policy[key])):
                return False
        table = policy["parameters"]
        if not isinstance(table, dict) or set(table) - set(TIMED_CELLS if timed else VARIANTS):
            return False
        for cell in table.values():
            fields = {"n", "score", "saves", "threshold"} if timed else {"n", "score"}
            if (type(cell) is not dict or set(cell) != fields or type(cell["n"]) is not int
                    or not 1 <= cell["n"] <= 256 or type(cell["score"]) not in (int,float)
                    or not math.isfinite(cell["score"]) or abs(cell["score"]) > 10000):
                return False
            if timed and (type(cell["saves"]) is not int or not 0 <= cell["saves"] <= cell["n"]
                          or cell["threshold"] not in THRESHOLDS):
                return False
        return digest({k:v for k,v in policy.items() if k != "checksum"}) == policy["checksum"]
    except (ValueError,TypeError,KeyError,OverflowError):
        return False


def choose(policy, view):
    """Return no proposal on unknown or unsupported situations."""
    if (view["ticks_to_contact"] not in (0,1) or not view["in_reach"]
            or view["variant"] not in VARIANTS or view["reserve"] is False):
        return False
    if policy["schema"] == TIMED_SCHEMA:
        cell = policy["parameters"].get(f"{view['variant']}:{view['ticks_to_contact']}")
        return bool(cell and cell["n"] >= MIN_CONTEXT_TRIALS and cell["saves"] >= MIN_CONTEXT_SAVES
                    and cell["score"] > cell["threshold"])
    cell = policy["parameters"].get(view["variant"])
    return bool(cell and cell["n"] >= 4 and cell["score"] > 0)


def _orders_allow(snapshot, enemy):
    # This first slice never reinterprets a named order, non-default maneuver
    # or unrecognized directive. Numeric target references are server IDs.
    if snapshot.order_stance != "attack" or snapshot.order_primary_action not in ("attack","engage","basic_attack"):
        return False
    if snapshot.order_reactive_trigger or snapshot.order_fallback_rule:
        return False
    allowed = {"", str(enemy.hero_id), enemy.combatant_id}
    directive = snapshot.team_directive or {}
    markers = directive.get("board_markers") or {}
    if (set(directive) - {"board_markers", "priority_target"} or not isinstance(markers, dict)
            or set(markers) - {"primary_target_hero_id"}):
        return False
    return all(str(x or "") in allowed for x in (
        snapshot.order_primary_target, directive.get("priority_target"), markers.get("primary_target_hero_id")))


class DodgeLedger:
    """One pending signal per learner in 1v1; totals do not depend on diagnostic caps."""
    def __init__(self, policies, *, practice=None, support=None):
        self.policies = policies
        self.support = support or {}
        self.practice = practice
        self.pending = {}
        self.totals = {str(h): dict(invoked=False, policy_checksum=p.get("checksum") if p else None,
            opportunities=0, choices=0, attempts=0, confirmed=0, blocked=0, unknown=0,
            guarded=0, sample=None, example=None) for h,p in policies.items()}

    def propose(self, context, actor, enemy, current, *, legal, first_seen, delay):
        hid = actor.snapshot.hero_id
        if hid not in self.policies:
            return False
        total = self.totals[str(hid)]
        total["invoked"] = True
        tick = context.current_tick
        seq = enemy.attack_start_seq
        if (not legal or seq is None or not 0 <= seq < len(context.events) or first_seen+delay > tick
                or context.perception_runtime is None
                or enemy.snapshot.combatant_id not in context.perception_runtime.seen_this_tick(actor,tick)
                or not _orders_allow(actor.snapshot, enemy.snapshot)):
            total["blocked"] += 1
            return False
        strike = context.events[seq]
        cid = actor.snapshot.combatant_id
        if (getattr(strike.event_type,"value",strike.event_type) != "ATTACK_START"
                or strike.payload.get("attack_type") != "basic" or strike.actor_combatant_id != enemy.snapshot.combatant_id
                or cid not in strike.target_ids or strike.seq != seq):
            return False
        # The published active tick is a telegraph, not the result of a future hit.
        remaining = strike.payload["active_tick"] - tick
        reach = strike.payload["basic_attack_range_cm"]
        distance2 = (actor.position_x_cm-enemy.position_x_cm)**2 + (actor.position_z_cm-enemy.position_z_cm)**2
        variant = strike.payload.get("attack_variant")
        view = dict(variant=variant, in_reach=distance2 <= reach**2, ticks_to_contact=remaining,
                    reserve=actor.stamina >= rules.DODGE_ATTEMPT_COST + 6)
        if current != "no_guard":
            total["guarded"] += 1
            return False
        # Never take an already selected parry, even if it is not yet committed.
        if remaining > 0:
            from app.services.combat_v2.parry_runtime import preview_parry_decision
            parry = preview_parry_decision(context=context, actor=actor, source=enemy)
            if parry and parry["selected"]:
                total["guarded"] += 1
                return False
        if variant not in VARIANTS or remaining not in (0,1) or not view["in_reach"] or not view["reserve"]:
            total["blocked"] += 1
            return False
        prior = self.pending.get(hid)
        if not prior or prior["attack_seq"] != seq:
            if prior and not prior.get("outcome"):
                total["unknown"] += 1
            total["opportunities"] += 1
            self.pending[hid] = dict(attack_seq=seq,signal_tick=strike.tick,observed_tick=first_seen,
                source=enemy.snapshot.combatant_id,target=cid,active_tick=strike.payload["active_tick"],
                reaction_delay=delay,view=view,opportunity_tick=tick,start=None,outcome=None)
        row = self.pending[hid]
        if self.practice == "explore":
            wanted = True
        elif self.practice == "rule":
            # A resource-conserving legal comparator: prioritize the heavy windup.
            wanted = variant == "heavy"
        elif self.practice == "rule_hook":
            wanted = variant == "hook"
        elif self.practice == "rule_contact":
            wanted = remaining == 0
        else:
            policy = self.policies[hid]
            wanted = choose(policy,view) if policy else False
            if wanted and hid in self.support and f"{variant}:{remaining}" not in self.support[hid]:
                wanted = False
                total["unsupported_context"] = total.get("unsupported_context", 0) + 1
        row.update(choice="dodge" if wanted else "baseline",decision_tick=tick,view=view)
        if wanted:
            total["choices"] += 1
        if total["sample"] is None:
            total["sample"] = row
        return wanted

    def started(self, actor, tick, events):
        hid = actor.snapshot.hero_id
        row = self.pending.get(hid)
        if row is None:
            return
        debit = next((e for e in events if getattr(e.event_type,"value",e.event_type)=="STAMINA_SPENT"
            and e.tick == tick and e.actor_combatant_id == actor.snapshot.combatant_id
            and e.payload.get("reason")=="dodge_attempt" and e.payload.get("amount")==rules.DODGE_ATTEMPT_COST),None)
        if debit is None:
            self.totals[str(hid)]["unknown"] += 1
            return
        row["start"]=dict(seq=debit.seq,tick=tick,cost=debit.payload["amount"],reason="dodge_attempt",
                          until_exclusive=actor.dodge_until_tick)
        total=self.totals[str(hid)]
        total["attempts"] += 1
        if not total["example"]:
            total["example"]=row

    def resolved(self, *, attack_seq, event, source, target, resolution):
        hid = target.snapshot.hero_id
        row = self.pending.get(hid)
        if not row or row["attack_seq"] != attack_seq:
            return
        if (event.actor_combatant_id != row["source"] or row["target"] not in event.target_ids
                or row["active_tick"] != event.tick or row["outcome"] is not None):
            return
        kind = getattr(event.event_type,"value",event.event_type)
        start = row["start"]
        caused = False
        if (kind == "DODGE" and start and start["tick"] <= event.tick < start["until_exclusive"]
                and target.dodge_until_tick == start["until_exclusive"]):
            from app.services.combat_v2.stat_formulas import compute_hit_chance
            from app.services.combat_v2.damage_resolution import BACKPEDAL_EVASION_MULTIPLIER
            multiplier = BACKPEDAL_EVASION_MULTIPLIER if resolution.backpedal_evasion_bonus_applied else 1.0
            without = compute_hit_chance(source.snapshot,target.snapshot,target_evasion_multiplier=multiplier)
            caused = resolution.hit_roll < without
        row["outcome"]=dict(tick=event.tick,seq=event.seq,event=kind,damage=resolution.final_damage,causal=caused)
        if caused:
            total=self.totals[str(hid)]
            total["confirmed"]+=1
            total["example"]=row
        self.pending.pop(hid,None)

    def finish(self):
        for hid in self.pending:
            self.totals[str(hid)]["unknown"] += 1
        self.pending.clear()
        return self.totals
