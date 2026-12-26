"""Test-only conditional continuations for the fixed 3.9 ordinary selector.

The 1v1 kernel uses deterministic SHA-256 addresses, not a cursor for these
choices. Run every path from its original snapshot. Keep the unmodified
snapshot, context seed, UUID, random.Random state, native address suffixes,
digest algorithm, thresholds and sampling code. Only an as-yet unqueried
address after the sole handoff can receive the independent seed component.
"""
from collections import Counter
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import hashlib
from importlib import import_module
import json
import re
from unittest.mock import patch

from tests import stage39_kernel as prior
from tests import stage37_kernel as ordinary


PRODUCERS = (
    "attack_variant_runtime", "damage_resolution", "hit_location_runtime",
    "rational_location", "anatomy_policy", "guard_runtime", "parry_runtime",
    "chain_runtime", "recovery_runtime", "injury_ai_runtime", "qualified_ai",
    "tactical_ai", "movement_runtime", "search_runtime",
)
OBSERVERS = ("stage3_1_trace", "stage34c_kernel", "stage3_4d_arms", "stage37_kernel")
RANDOM_COLUMNS = ["module", "native_address", "effective_address", "sha256", "first_query_index"]
COLUMNS = dict(prior.COLUMNS, random_queries=RANDOM_COLUMNS, random=(
    "Raw native address is the exact UTF-8 input to the module-local provider. "
    "Zero-based query index < prefix_count includes the native proposal. The first "
    "query binds the seed for that address through all later uses. Observers are "
    "read-only receipt lookups, not new draws. Off has no address instrumentation."))
PAIR, COST, stamp = prior.PAIR, prior.COST, prior.stamp
same_prefix, matches = prior.same_prefix, prior.matches

ACTOR_FIELDS = (
    "attack_start_seq attack_phase attack_started_tick attack_active_tick attack_recovery_until_tick "
    "next_basic_attack_tick next_decision_tick last_basic_attack_variant last_basic_attack_outcome "
    "last_target_id current_target_id guard_active guard_until_tick guard_lockout_until_tick "
    "parry_target_id parry_start_tick parry_active_until_tick parry_recovery_until_tick "
    "parry_cooldown_until_tick parry_reaction_to_attack_seq parry_reaction_delay_ticks "
    "parry_observed incoming_attack_observed recovery_observed last_parry_outcome "
    "initiative_target_id initiative_reason initiative_until_tick chain_target_id chain_depth "
    "chain_window_opened_tick chain_window_until_tick counter_target_id counter_window_active "
    "counter_window_expires_tick counter_reaction_to_seq dodge_until_tick dodge_cooldown_until_tick "
    "anatomical_attack_index hp stamina posture_current stamina_regen_blocked_until_tick "
    "position_x_cm position_z_cm facing_deg visible_target_ids perception_state"
).split()


def _actor_snapshot(actor, seen):
    """Detached evidence only. No pending dictionary is changed or later reused as input."""
    values = {k:getattr(actor,k) for k in ACTOR_FIELDS}
    values.update(pending=actor.pending_basic_attack, seen=sorted(seen),
                  snapshot_sha256=ordinary.digest(actor.snapshot.model_dump(mode="json")))
    return deepcopy(values)


def _boundary(probe, native):
    c = probe.context
    own = probe.cid
    ids = list(c.ordered_combatant_ids)
    target, = [cid for cid in ids if cid != own]
    assert c.combatants_by_id[own].last_target_id == target
    actors = {cid:_actor_snapshot(a,c.perception_runtime.seen_this_tick(a,c.current_tick))
              for cid,a in c.combatants_by_id.items()}
    return dict(tick=c.current_tick, own=own, target=target, native=native, order=ids,
                prefix_length=len(c.events), state=ordinary._state(c), rng=ordinary._rng(c),
                seed=c.seed_fingerprint, battle=c.battle_uuid, actors=actors)


def _rename(address, seed, label):
    """An injective namespace change, never a transformation of a hit or roll."""
    if address.startswith(seed+"|"):
        return label+address[len(seed):]
    parts = json.loads(address)
    if (not isinstance(parts,list) or len(parts)!=9 or parts[:2]!=["anatomical_side_v1",seed]
            or json.dumps(parts,ensure_ascii=True,separators=(",",":"))!=address):
        raise ValueError("unrecognized native address")
    parts[1] = label
    return json.dumps(parts,ensure_ascii=True,separators=(",",":"))


class Tape:
    """One cache per branch. No address depends on arm, winner or a cursor."""
    def __init__(self, seed, mode, label):
        if not re.fullmatch(r"[a-f0-9]{16}",seed):
            raise ValueError("wrong seed format")
        if mode not in ("off","identity","sample"):
            raise ValueError("unknown continuation mode")
        if mode=="sample":
            if type(label) is not str or not re.fullmatch(r"[a-f0-9]{16}",label) or label==seed:
                raise ValueError("expected a fresh predeclared 16-hex continuation label")
        elif label is not None:
            raise ValueError("no second seed allowed on controls")
        self.seed, self.mode, self.label = seed, mode, label
        self.cache, self.queries = {}, []
        self.observers = Counter()
        self.boundary = self.cut = None

    def mark(self, boundary):
        if self.cut is not None or self.mode=="off" or boundary["seed"]!=self.seed:
            raise ValueError("invalid or repeated random handoff")
        self.boundary, self.cut = boundary, len(self.queries)

    def query(self, module, data):
        if module not in PRODUCERS or self.mode=="off":
            raise ValueError("not a gameplay hash source")
        if data not in self.cache:
            native = data.decode("utf-8")
            future = self.cut is not None and self.mode=="sample"
            chosen = _rename(native,self.seed,self.label if future else self.seed)
            if (chosen!=native)!=future:
                raise ValueError("invalid continuation mapping")
            h = hashlib.sha256(chosen.encode("utf-8"))
            self.cache[data] = (native,chosen,h,len(self.queries))
        raw, effective, h, first = self.cache[data]
        self.queries.append([module,raw,effective,h.hexdigest(),first])
        return h.copy()

    def lookup(self,module,data):
        """Post-hoc witnesses must not extend or influence the native query tape."""
        if module not in OBSERVERS:
            raise ValueError("not an observer")
        if not data.startswith((self.seed+"|").encode()):
            # stage37_kernel also performs plain incremental event-prefix hashing.
            return hashlib.sha256(data)
        if data not in self.cache:
            raise ValueError("observer requested an address not drawn by the game")
        self.observers[module] += 1
        return self.cache[data][2].copy()

    def receipt(self):
        return dict(mode=self.mode,label=self.label,queries=self.queries,boundary=self.boundary,
                    prefix_count=len(self.queries) if self.cut is None else self.cut,
                    observers=dict(self.observers))


class _HashView:
    """Private module-local reference. The global hashlib object is never patched."""
    def __init__(self,name,dispatch):
        self.name,self.dispatch=name,dispatch

    def sha256(self,data=b""):
        return self.dispatch(self.name,data)


@contextmanager
def _installed(tape):
    with ExitStack() as stack:
        for folder,names,dispatch in (("app.services.combat_v2",PRODUCERS,tape.query),
                                      ("tests",OBSERVERS,tape.lookup)):
            for name in names:
                mod=import_module(folder+"."+name)
                if mod.hashlib is not hashlib:raise RuntimeError("another address adapter is installed")
                stack.enter_context(patch.object(mod,"hashlib",_HashView(name,dispatch)))
        original_observer=prior._observer
        original_request=ordinary._request

        @contextmanager
        def observer(probe):
            def request(policy,view,native,pair):
                # Called once, only on the real admitted opportunity, after
                # native preview but before any alternative or payment.
                tape.mark(_boundary(probe,native))
                return original_request(policy,view,native,pair)
            with original_observer(probe),patch.object(ordinary,"_request",request):
                yield

        stack.enter_context(patch.object(prior,"_observer",observer))
        yield


def play(initial,own,ticks,policy="N",*,band,label=None,mode="sample"):
    """One externally booked simulation. Unsupported scopes never change randomness."""
    if policy not in ("plain","bare","same","N",*PAIR):
        raise ValueError("unknown arm")
    if mode=="sample" and policy in ("plain","bare"):
        raise ValueError("a continuation requires a real selection boundary")
    tape=Tape(initial.seed_fingerprint,mode,label)
    if mode=="off":
        b=prior.play(initial,own,ticks,policy,band=band)
    else:
        with _installed(tape):
            b=prior.play(initial,own,ticks,policy,band=band)
    b["random"]=tape.receipt()
    if policy in ("plain","bare") or mode=="off":
        return b
    w,at=b["focal"],tape.boundary
    assert (w is None)==(at is None)
    if at is not None:
        assert all(w[k]==at[k] for k in ("own","target","tick","native","prefix_length","state","rng"))
        assert initial.seed_fingerprint==at["seed"] and initial.battle_uuid==at["battle"]
        assert b["rng"]["initial"]==at["rng"]==b["rng"]["terminal"]
        assert any(q[0]=="attack_variant_runtime" and q[3]==w["key_hash"]
                   for q in tape.queries[:tape.cut])
    if mode=="sample":
        assert at is not None and any(q[1]!=q[2] for q in tape.queries[tape.cut:])
    return b
