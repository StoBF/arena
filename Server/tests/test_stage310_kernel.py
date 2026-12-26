"""Synthetic keys and an authorized selector fixture. No simulation or score."""
from contextlib import nullcontext
import hashlib
import json
from unittest import TestCase
from unittest.mock import patch

from tests import stage310_kernel as k
from tests import test_stage39_kernel as fixture


ORIGINAL = "0123456789abcdef"
FUTURE = "104089da9126b7cd"
OTHER = "b935ce2389107d65"


def key(suffix):
    return (ORIGINAL+"|"+suffix).encode()


def tape(label=FUTURE):
    return k.Tape(ORIGINAL,"sample",label)


class ConditionalAddresses(TestCase):
    def test_identity_is_byte_exact_and_never_arms_a_new_key(self):
        t=k.Tape(ORIGINAL,"identity",None)
        t.mark(dict(seed=ORIGINAL))
        for name in k.PRODUCERS:
            raw=key("a|b|123|"+name)
            self.assertEqual(t.query(name,raw).digest(),hashlib.sha256(raw).digest())
        self.assertTrue(all(x[1]==x[2] for x in t.queries))

    def test_pending_defense_and_parry_keep_queried_values_not_future_hit(self):
        t=tape()
        guard=key("a|b:21|defense")
        parry=key("a|5|parry")
        contact=key("uid|25|b|a|basic|basic||hit")
        before=[t.query(name,raw).digest() for name,raw in (
            ("guard_runtime",guard),("parry_runtime",parry))]
        t.mark(dict(seed=ORIGINAL))
        # A second producer requesting the identical raw bytes is a reuse too.
        self.assertEqual(t.query("qualified_ai",guard).digest(),before[0])
        self.assertEqual(t.query("parry_runtime",parry).digest(),before[1])
        self.assertEqual([x[-1] for x in t.queries],[0,1,0,1])
        self.assertNotEqual(t.query("damage_resolution",contact).digest(),hashlib.sha256(contact).digest())
        self.assertEqual(t.cut,2)

    def test_order_and_arm_independence_on_fresh_keys_and_repeats(self):
        def probe(label,order):
            t=tape(label)
            t.mark(dict(seed=ORIGINAL))
            return {v:t.query("damage_resolution",key(v)).hexdigest() for v in order}
        addresses=["id|25|a|b|basic|basic||hit","id|26|a|b|basic|basic||hit",
                   "id|25|a|b|basic|basic||crit"]
        values=probe(FUTURE,addresses)
        self.assertEqual(len(set(values.values())),3)
        self.assertEqual(values,probe(FUTURE,reversed(addresses*2)))
        self.assertTrue(all(probe(OTHER,addresses)[v]!=values[v] for v in addresses))

    def test_anatomy_retains_domain_uuid_actor_ordinal_family_and_escaping(self):
        fields=["anatomical_side_v1",ORIGINAL,"uid",39,"hero-A","other-\u0410",4,"cross","ARMS"]
        encode=lambda x:json.dumps(x,ensure_ascii=True,separators=(",",":")).encode()
        raw=encode(fields)
        t=tape()
        t.mark(dict(seed=ORIGINAL))
        fields[1]=FUTURE
        self.assertEqual(t.query("anatomy_policy",raw).digest(),hashlib.sha256(encode(fields)).digest())
        self.assertEqual(t.queries[0][2],encode(fields).decode())

    def test_observer_cannot_create_or_move_a_branch_draw(self):
        t=tape()
        raw=key("a|15|chain")
        with self.assertRaises(ValueError):t.lookup("stage3_4d_arms",raw)
        self.assertEqual(t.queries,[])
        actual=t.query("chain_runtime",raw)
        t.mark(dict(seed=ORIGINAL))
        self.assertEqual(t.lookup("stage3_4d_arms",raw).digest(),actual.digest())
        self.assertEqual(t.lookup("stage37_kernel",b"[").digest(),hashlib.sha256(b"[").digest())
        self.assertEqual(len(t.queries),1)
        self.assertEqual(t.observers,{"stage3_4d_arms":1})

    def test_incompatible_seed_mode_and_second_handoff_fail_closed(self):
        for label in (None,ORIGINAL,"fake",FUTURE+"0"):
            with self.assertRaises(ValueError):tape(label)
        with self.assertRaises(ValueError):k.Tape(ORIGINAL,"off",FUTURE)
        t=tape()
        with self.assertRaises(ValueError):t.mark(dict(seed=OTHER))
        t.mark(dict(seed=ORIGINAL))
        with self.assertRaises(ValueError):t.mark(dict(seed=ORIGINAL))

    def test_provider_aba_and_exception_cleanup(self):
        source=k.ordinary.variants
        original=source.hashlib
        request=k.ordinary._request
        observer=k.prior._observer
        address=key("uid|24|a|b|8|jab")
        before=original.sha256(address).digest()
        for label in (FUTURE,OTHER,FUTURE):
            t=tape(label)
            with self.assertRaisesRegex(RuntimeError,"fixture"):
                with k._installed(t):
                    self.assertIsNot(source.hashlib,original)
                    self.assertIs(original,hashlib)
                    t.mark(dict(seed=ORIGINAL))
                    self.assertNotEqual(source.hashlib.sha256(address).digest(),before)
                    self.assertEqual(hashlib.sha256(address).digest(),before)
                    raise RuntimeError("fixture")
            self.assertIs(source.hashlib,original)
            self.assertIs(k.ordinary._request,request)
            self.assertIs(k.prior._observer,observer)
            self.assertEqual(source.hashlib.sha256(address).digest(),before)


class SelectorBoundary(TestCase):
    def setUp(self):
        self.configure=fixture.ExchangeSelectorTests.configure.__get__(self)
        fixture.ExchangeSelectorTests.setUp(self)
        self.ctx.seed_fingerprint=ORIGINAL
        self.probe.context=self.ctx
        self.actor.last_target_id="b"
        for a in (self.actor,self.other):
            for field in k.ACTOR_FIELDS:
                if not hasattr(a,field):setattr(a,field,None)
            a.pending_basic_attack=None
            a.snapshot.model_dump=lambda *,mode:{"fixture":True}
        self.other.pending_basic_attack={"target_id":"a","active_tick":26,"timing":[1,2]}
        self.other.attack_start_seq=5

    def choose(self,policy,label):
        t=tape(label)
        # Native selector, native draw and 3.9 pre-choice fixture, with no battle.
        with patch.object(k.prior,"_observer",nullcontext),k._installed(t),k.prior._observer(self.probe):
            selected=fixture.ExchangeSelectorTests.at(self,24,policy)
            self.actor.last_basic_attack_variant=None
            fixture.ExchangeSelectorTests.at(self,25,"jab")
        return t,selected

    def test_branch_after_native_proposal_preserves_clock_and_pending_snapshot(self):
        rng=self.ctx.rng.getstate()
        t,selected=self.choose("cross",FUTURE)
        self.assertEqual(selected,"cross")
        w=self.probe.windows[0]
        self.assertTrue(w["applied"])
        self.assertEqual(w["native"],t.boundary["native"])
        self.assertIn(w["key_hash"],[q[3] for q in t.queries[:t.cut]])
        self.assertTrue(all(q[1]==q[2] for q in t.queries[:t.cut]))
        self.assertTrue(any(q[1]!=q[2]for q in t.queries[t.cut:]))
        self.assertEqual(self.ctx.rng.getstate(),rng)
        self.assertEqual(self.ctx.seed_fingerprint,ORIGINAL)
        self.assertEqual(self.ctx.battle_uuid,t.boundary["battle"])
        self.assertFalse(self.probe.windows[1]["applied"])
        self.assertEqual(self.probe.windows[1]["selected"],self.probe.windows[1]["native"])
        self.other.pending_basic_attack["timing"].append(3)
        self.assertEqual(t.boundary["actors"]["b"]["pending"]["timing"],[1,2])

    def test_native_and_same_handoff_cannot_reselect_initial_proposal(self):
        t,selected=self.choose("N",FUTURE)
        self.assertEqual(selected,t.boundary["native"])
        self.configure((24,55))
        second,identical=self.choose("same",OTHER)
        self.assertEqual(identical,selected)
        self.assertEqual(second.queries[:second.cut],t.queries[:t.cut])
        self.assertEqual(self.probe.windows[0]["request"],selected)
