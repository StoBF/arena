"""Pure approval-mask and callback tests. There is no battle invocation here."""
from contextlib import ExitStack
import hashlib
import math
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from tests import stage36_kernel as testbed


STRIKES = testbed.STRIKES


def pick(arm, proposal, sta, native="stop", reason="tactical_preference", candidates=STRIKES):
    return testbed.decide(arm,native,proposal,sta,candidates,reason)


class SharedMask(unittest.TestCase):
    def test_only_a_native_tactical_decline_can_be_changed(self):
        for arm in testbed.ARMS:
            for why in ("low_stamina","out_of_range","max_depth","committed","counter_priority",None):
                result = pick(arm,"hook",95,reason=why)
                self.assertFalse(result["mask"] or result["override"])
            for subset in ((),("hook",),("jab","cross"),("cross","hook","jab")):
                self.assertFalse(pick(arm,"jab",95,candidates=subset)["override"])
            self.assertFalse(testbed.decide(arm,"stop","jab",95,STRIKES,"tactical_preference",False)["mask"])
            for malformed in (None, float("nan"), float("inf"), True):
                self.assertFalse(pick(arm,"jab",malformed)["override"])

    def test_native_approvals_do_not_pay_the_experimental_reserve(self):
        for arm in testbed.ARMS:
            for action, cost in testbed.COST.items():
                result = pick(arm,action,cost,native=action,reason=None)
                self.assertFalse(result["mask"] or result["override"])
                self.assertEqual(result["selected"],action)
                self.assertIsNone(result["request"])
                original = {"chain_selected_variant":action}
                self.assertIs(testbed._route(original,result),original)

    def test_exact_cost_and_shared_mask_at_float_neighbors(self):
        for proposal, cost in (("jab",6),("cross",7),("hook",8)):
            threshold = cost + 12
            for value, eligible in ((math.nextafter(threshold,0),False), (threshold,True),
                                    (math.nextafter(threshold,100),True)):
                n,f,j = (pick(arm,proposal,value) for arm in testbed.ARMS)
                for row in (n,f,j):
                    self.assertIs(row["mask"],eligible)
                    self.assertEqual(row["proposal_cost"],cost)
                self.assertEqual(n["selected"],"stop")
                self.assertEqual(f["selected"],proposal if eligible else "stop")
                self.assertEqual(j["selected"],"jab" if eligible else "stop")
                self.assertEqual(f["requested_cost"],cost if eligible else 0)
                self.assertEqual(j["requested_cost"],6 if eligible else 0)
        # A jab could retain 12, but a hook would not; neither arm may act.
        self.assertFalse(pick("J","hook",19.999999999999986)["override"])
        self.assertFalse(pick("F","hook",19.999999999999986)["override"])

    def test_missing_window_and_zero_window_alias(self):
        for arm in testbed.ARMS:
            self.assertIsNone(testbed.projection(None,arm))
            self.assertTrue(testbed.matches(dict(windows=[]),arm))
            self.assertFalse(testbed.matches({},arm))

    def test_alias_needs_a_real_start_and_exact_cost(self):
        w = dict(applied=True, tick=20, own="me", target="op", previous_seq=42, native="stop",
                 proposed="cross", candidates=list(STRIKES), sta=20.25, selected="cross",
                 key_hash="h", realized="cross", prefix_length=50, start_seq=51, charge_seq=50, cost=7)
        row = dict(windows=[w], chains=[[20,"me","op",42,20.25,list(STRIKES),None,"stop_and_guard",
                                        "tactical_preference",True,.45,.83,"h"]],
                   flow=[[50,20,"me","basic_attack_cross",-7,20.25,13.25,None]],attacks=[[None]*22])
        a = row["attacks"][0]
        a[:6] = [51,20,22,"me","op","cross"]
        a[14], a[15], a[21] = 7,"chain",50
        self.assertTrue(testbed.matches(row,"F"))
        self.assertFalse(testbed.matches(row,"J"))
        self.assertFalse(testbed.matches(row,"N"))
        row["flow"][0][4] = -6
        self.assertFalse(testbed.matches(row,"F"))
        w["realized"] = None
        self.assertFalse(testbed.matches(row,"F"))


class OneNativeChoice(unittest.TestCase):
    def setUp(self):
        # A detached prior-decision receipt, not a simulator or generated event.
        self.a = NS(snapshot=NS(combatant_id="me"),attack_start_seq=5,chain_target_id="op",stamina=32.0,
                    chain_window_opened_tick=11,chain_window_until_tick=14,initiative_target_id=None,
                    attack_recovery_until_tick=14,next_basic_attack_tick=27,position_x_cm=0,position_z_cm=0)
        self.b = NS(snapshot=NS(combatant_id="op"),position_x_cm=125,position_z_cm=0)
        self.ctx = NS(current_tick=12,seed_fingerprint="fixture",rng=random.Random(15),events=[],
                      combatants_by_id={"me":self.a,"op":self.b},ordered_combatant_ids=["me","op"])
        raw = hashlib.sha256(b"fixture|me|5|chain").digest()
        self.candidate = STRIKES[int.from_bytes(raw[8:16],"big")%3]
        self.native = dict(chain_candidates=list(STRIKES),chain_window_available=True,
                           chain_previous_variant="jab",chain_previous_outcome="hit",
                           chain_selected_variant=None,chain_rejected_reason="tactical_preference",
                           chosen_action="stop_and_guard",chain_willingness=0,
                           chain_roll=int.from_bytes(raw[:8],"big")/2**64)
        parent = dict(seq=5,actor="me",target="op",contact=11,terminal_seq=9,outcome="hit",
                      result_event="DAMAGE",variant="jab",kind="ordinary")
        probe=self.probe=testbed._Acceptance.__new__(testbed._Acceptance)
        probe.native_chain=Mock(return_value=self.native)
        probe.cid,probe.chains,probe.windows="me",[],[]
        probe.treatment,probe.every,probe.seen,probe.key="F",False,False,None
        probe.witness=NS(by_seq={5:parent})
        probe.k=NS(_basic_attack_line_clear=lambda *a:True)

    def test_single_choice_no_second_draw_and_no_leak_into_later_decision(self):
        before=self.ctx.rng.getstate()
        with ExitStack() as stack:
            for name,value in (("_view",{}),("_body",{}),("_threat",(None,None))):
                stack.enter_context(patch.object(testbed.k,name,return_value=value))
            stack.enter_context(patch.object(testbed.k,"_alternative",side_effect=AssertionError("reroll")))
            selected=self.probe.chain(self.ctx,self.a)
            self.probe.native_chain.assert_called_once_with(self.ctx,self.a)
            self.assertEqual(selected["chain_selected_variant"],self.candidate)
            self.assertIsNone(self.native["chain_selected_variant"])
            self.assertTrue(self.probe.windows[0]["override"])
            self.assertIs(self.probe.chain(self.ctx,self.a),self.native)
            self.assertFalse(self.probe.windows[1]["override"])
        self.assertEqual(self.ctx.rng.getstate(),before)
        self.assertEqual(self.a.stamina,32.0)

    def test_only_owner_and_exact_first_window(self):
        self.probe.cid="other"
        self.assertIs(self.probe.chain(self.ctx,self.a),self.native)
        self.assertEqual(self.probe.windows,[])
        self.probe.cid="me"
        self.probe.key=dict(tick=12,own="me",target="wrong",previous_seq=5)
        with self.assertRaises(ValueError):
            self.probe.chain(self.ctx,self.a)
        self.assertFalse(self.probe.seen)

    def test_scope_and_random_state_restored_on_error(self):
        kernel=testbed.k.kernel
        previous=(kernel.choose_chain,kernel.choose_active_defense,kernel.apply_stamina_regen_for_tick)
        before=self.ctx.rng.getstate()
        self.probe.native_chain.side_effect=RuntimeError("test only")
        with self.assertRaises(RuntimeError),testbed.k._observer(self.probe):
            kernel.choose_chain(self.ctx,self.a)
        self.assertEqual((kernel.choose_chain,kernel.choose_active_defense,kernel.apply_stamina_regen_for_tick),previous)
        self.assertEqual(before,self.ctx.rng.getstate())


if __name__=="__main__":
    unittest.main()
