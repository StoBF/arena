"""Synthetic selector receipts only. No kernel execution and no training samples."""
from math import nextafter
import random
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import stage37_kernel as k


class RestrictionTests(TestCase):
    def setUp(self):
        self.ok=dict(planner=True,ready=True,clear=True,visible=True,line=True,range=True,injured=False,forced=False)

    def test_weighted_pool_kept_and_one_step_not_resampled(self):
        pool=["jab","cross","jab","hook"]
        self.assertEqual(k._slots(pool,"jab"),["cross","cross","hook","hook"])
        self.assertEqual(k._slots(["jab","jab","cross"],"jab"),["jab","cross","cross"])
        self.assertEqual(k._gate(pool,k._slots(pool,"jab"),pool,"cross",k.PAIR,self.ok),"repeat")
        self.assertEqual(k._slots(pool,""),pool)
        self.assertIsNone(k._gate(pool,pool,pool,"hook",k.PAIR,self.ok))

    def test_no_forced_or_single_choice_or_veto(self):
        pool=["jab","cross","heavy"]
        for flag in self.ok:
            veto=dict(self.ok,**{flag:not self.ok[flag]})
            self.assertIsNotNone(k._gate(pool,pool,pool,"cross",k.PAIR,veto))
        for p in ([],["jab"],["tired_light"],["tired_light","jab","tired_light"],["jab","cross","other"]):
            self.assertIsNotNone(k._gate(p,p,p,p[0] if p else "jab",k.PAIR,self.ok))
        self.assertEqual(k._gate(pool,pool,pool[:2],"heavy",k.PAIR,self.ok),"unavailable")

    def test_unchanged_native_and_unknown_request(self):
        self.assertEqual(k._request("N",{},"hook",k.PAIR),(None,None))
        self.assertEqual(k._request("same",{},"hook",k.PAIR),("hook",None))
        for req in ("heavy","wait","hook","counter_punch",[],42):
            self.assertEqual(k._request(lambda v:req,{},"hook",k.PAIR),(None,"invalid_request"))

    def test_prefix_is_event_boundary_not_whole_tick(self):
        payloads=[dict(seq=i,tick=5,value=["і",i]) for i in range(3)]
        events=[NS(model_dump=Mock(return_value=x)) for x in payloads]
        windows=[dict(prefix_length=n) for n in (0,1,1,2,3)]
        k._prefixes(windows,events)
        for w in windows:
            self.assertEqual(w["prefix"],k.digest(payloads[:w["prefix_length"]]))
        s=dict.fromkeys(k.PREFIX,0)
        self.assertTrue(k.same_prefix(s,dict(s)))
        for key in ("prefix","state","rng","pool","legal","slots","deadline","key_hash","native"):
            self.assertFalse(k.same_prefix(s,{**s,key:1}))

    def test_refuse_alias_without_real_commit_and_charge(self):
        w=dict(applied=True,eligible=True,tick=12,own="a",target="b",view={"sta":7,"cap":10},sta=7,
               native="cross",selected="cross",realized="cross",legal=list(k.PAIR),
               start_seq=31,charge_seq=30,prefix_length=30,cost=7)
        a=[None]*22
        a[:6]=[31,12,14,"a","b","cross"]
        a[14],a[15],a[21]=7,"ordinary",30
        f=[30,12,"a","basic_attack_cross",-7,7,0,None]
        r=dict(windows=[w],attacks=[a],flow=[f],pair=k.PAIR)
        self.assertTrue(k.matches(r,"N") and k.matches(r,"cross"))
        self.assertFalse(k.matches(r,"jab"))
        f[4]=-6
        self.assertFalse(k.matches(r,"cross"))
        f[4]=-7
        w["realized"]=None
        self.assertFalse(k.matches(r,"cross"))
        self.assertTrue(k.matches({"windows":[]},"N"))


class NativeSelectorTests(TestCase):
    def setUp(self):
        # Only the already authorized selector boundary, not a simulator.
        s=NS(combatant_id="a",primary_role="SUPPORT",stamina_base=100,snapshot_diagnostics={},
             order_primary_action="ordinary",order_stance="neutral",initiative=11)
        a=self.actor=NS(snapshot=s,stamina=83.0,injuries={},last_basic_attack_variant=None,next_basic_attack_tick=5,
            guard_active=False,parry_target_id=None,dodge_until_tick=0,forced_reengage_until_tick=0,
            hp=120,current_cast_skill_id=None,is_downed=False,initiative_until_tick=0,attack_phase="idle",
            attack_recovery_until_tick=0,posture_current=44)
        b=self.other=NS(snapshot=NS(combatant_id="b"),hp=120)
        c=self.ctx=NS(seed_fingerprint="fixture",battle_uuid="room",current_tick=8,events=[],rng=random.Random(3),
            perception_runtime=NS(seen_this_tick=lambda a,t:{"b"}),ordered_combatant_ids=["a","b"],
            combatants_by_id={"a":a,"b":b})
        self.args=dict(context=c,attacker=a,target=b)
        p=self.probe=k._Ordinary.__new__(k._Ordinary)
        p.cid,p.enroll,p.every,p.pair,p.windows,p.first="a",31,False,k.PAIR,[],None
        p.witness=NS(in_recovery=False,decided={"a":[8,"a","b","eligible_pending"]})
        p.engine=NS(_distance_cm=lambda a,b:80,_basic_attack_line_clear=lambda *a:True)
        p.native_select=k.kernel.select_basic_attack_variant
        p.native_preview=k.variants.preview_basic_attack_variant
        p.policy=Mock(return_value="cross")
        for name,val in (("current_basic_attack_range_cm",120),("can_basic_attack",True)):
            patcher=patch.object(k.effect_runtime,name,return_value=val)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_single_native_index_decision_and_later_return_to_engine(self):
        p=self.probe
        before=self.ctx.rng.getstate()
        with patch.object(k.variants,"_deterministic_index",wraps=k.variants._deterministic_index) as index:
            selected=p.select(**self.args)
            self.assertEqual(index.call_count,1)
        self.assertEqual((selected.variant,selected.animation_hint),("cross","basic_cross"))
        self.assertEqual(self.actor.last_basic_attack_variant,"cross")
        p.policy.assert_called_once_with({"sta":83.0,"cap":100.0})
        self.assertEqual(self.ctx.rng.getstate(),before)
        self.assertTrue(p.windows[0]["applied"])
        self.actor.last_basic_attack_variant=None
        again=p.select(**self.args)
        self.assertEqual(again.variant,p.windows[0]["native"])
        self.assertFalse(p.windows[1]["applied"])
        self.assertEqual(p.policy.call_count,1)

    def test_float_affordability_and_native_denial(self):
        self.actor.snapshot.stamina_base=10
        self.actor.stamina=nextafter(7.0,0.0)
        self.probe.select(**self.args)
        w=self.probe.windows[-1]
        self.assertNotIn("cross",w["legal"])
        self.assertFalse(w["applied"])
        self.assertEqual(w["selected"],w["native"])
        self.actor.last_basic_attack_variant=None
        self.actor.stamina=7.0
        self.probe.select(**self.args)
        self.assertIn("cross",self.probe.windows[-1]["legal"])

    def test_recovery_response_and_late_windows_are_not_enrolled(self):
        p=self.probe
        p.witness.in_recovery=True
        p.select(**self.args)
        self.assertEqual(p.windows,[])
        p.witness.in_recovery=False
        p.enroll=7
        self.actor.last_basic_attack_variant=None
        p.select(**self.args)
        self.assertTrue(p.windows[0]["eligible"])
        self.assertFalse(p.windows[0]["applied"])
        p.policy.assert_not_called()

    def test_selector_restored_on_callback_exception(self):
        p=self.probe
        before=self.ctx.rng.getstate()
        original=(k.kernel.select_basic_attack_variant,k.kernel.choose_chain,
                  k.parry_runtime.preview_parry_decision,k.variants.preview_basic_attack_variant)
        p.policy.side_effect=RuntimeError("test interruption")
        with self.assertRaisesRegex(RuntimeError,"test interruption"):
            with k._observer(p):
                k.kernel.select_basic_attack_variant(**self.args)
        self.assertEqual(original,(k.kernel.select_basic_attack_variant,k.kernel.choose_chain,
                                   k.parry_runtime.preview_parry_decision,k.variants.preview_basic_attack_variant))
        self.assertEqual(self.ctx.rng.getstate(),before)
        self.assertIsNone(self.actor.last_basic_attack_variant)
