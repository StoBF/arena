"""Invocation-owned indexes for already checked causal history.

No index escapes a validator invocation, and no cached verdict can be supplied
by a caller. Only contact-required revisions are retained: storing every full
actor state would turn the delta graph back into an expensive snapshot log.
"""
from app.services.combat_v2.causal_scope import ALLOWED_OPERATIONS, DOMAIN, REQUIRED
from app.services.combat_v2.precision_numeric import checksum


def detached(value):
    """Copy admitted JSON containers without sharing caller-owned mutable state.

    Builtin containers only: a caller's custom copy/iteration protocol cannot
    return an alias. Immutable scalar strings are shared, not reparsed.
    """
    kind = type(value)
    if value is None or kind in (str, bool, int, float):
        return value
    if kind is dict:
        return {key: detached(child) for key, child in value.items()}
    if kind is list:
        return [detached(child) for child in value]
    if kind is tuple:
        return tuple(detached(child) for child in value)
    raise TypeError("non-JSON admission value")


class ValidationWork:
    def __init__(self):
        self.initial_checksum = None
        self.events_checksum = None
        self.participants = {}
        self.contact_states = {}
        self.graph = None
        self.compact = False
        self.initial = None
        self.events = None

    def admit(self, initial, events):
        self.initial, self.events = detached(initial), detached(events)
        self.initial_checksum, self.events_checksum = checksum(self.initial), checksum(self.events)

    def capture(self, pre, states):
        target = pre["payload"]["actors"]["target"]
        # Values are immutable by validator convention; the outer mapping is
        # copied before later state deltas update the live actor dictionary.
        self.contact_states.setdefault(target["revision"], dict(states[target["actor"]]))

    def state_at(self, reference):
        return self.contact_states[reference]


class StationaryScopeIndex:
    """Single forward pass equivalent to U's stationary prefix recognizer.

    This is an optimization of the existing v2 domain, not a new qualification
    rule. Every disqualifying historical state remains sticky for the battle.
    """
    def __init__(self, initial):
        participants = initial["participants"]
        self.valid = (len(participants) == 2
                      and {p["team_id"] for p in participants} == {"a", "b"}
                      and not any(p["skills"] for p in participants))
        self.positions = {p["combatant_id"]: (p["spawn_x_cm"], p["spawn_z_cm"])
                          for p in participants}
        self.called, self.completed = set(), set()
        self.contacts, self.first_seq, self.proof_nodes = 0, None, []

    def observe(self, node):
        if not self.valid:
            return
        kind, op, data = node["kind"], node["operation"], node["payload"]
        if kind == "contact_event":
            self.contacts += 1
            if self.contacts == 1:
                self.first_seq = data["contact"]["seq"]
            else:
                self.valid = False
                return
        if kind in ("call", "query"):
            if op not in ALLOWED_OPERATIONS:
                self.valid = False
                return
            self.called.add(op)
            if op in REQUIRED:
                self.proof_nodes.append(node["id"])
            if (op == "simulation_kernel.CombatV2SimulationKernel._resolve_basic_attack"
                and (data["inputs"].get("schedule_startup") is not True
                     or data["inputs"].get("chain_variant") is not None)):
                self.valid = False
        if kind == "return":
            self.completed.add(op)
            if (op == "effect_runtime.expire_due_effects" and data["outputs"] != []
                or op in ("periodic_runtime.resolve_due_periodic_ticks", "projectile_runtime.resolve_due_projectiles", "hazard_runtime.resolve_hazard_ticks") and data["outputs"] != []
                or op == "parry_runtime.try_resolve_parry" and data["outputs"] is not False):
                self.valid = False
        if kind == "state":
            d = data["changes"]
            x, z = self.positions[data["actor"]]
            if (d.get("position_x_cm", x) != x or d.get("position_z_cm", z) != z
                or d.get("active_effects", []) or d.get("injuries", {}) or d.get("control_state", "none") != "none"
                or d.get("guard_active", False) or d.get("is_downed", False) or d.get("dodge_until_tick", 0) != 0
                or d.get("parry_active_until_tick", 0) != 0 or d.get("current_cast_skill_id") is not None
                or d.get("chain_depth", 1) > 1):
                self.valid = False

    def proof(self, contact):
        if (not self.valid or contact["kind"] != "basic" or contact["zone"] is None
            or self.contacts != 1 or self.first_seq != contact["seq"]
            or not REQUIRED <= self.called
            or not {"effect_runtime.can_basic_attack", "stamina_runtime.spend_stamina", "damage_resolution._deterministic_roll"} <= self.completed):
            return None
        return {"domain": DOMAIN, "producer_nodes": list(self.proof_nodes),
                "source_contract": "R_S_T_bounded_stationary_first_contact",
                "movement": "NOT_APPLICABLE_PROVEN", "effects": "VALIDATED_EMPTY_HISTORY",
                "control": "VALIDATED_NONE_HISTORY"}
