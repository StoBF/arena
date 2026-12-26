"""Pure unit checks: no battles, databases, services, replay or event mutation."""
from copy import deepcopy
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import stage35_kernel as k


class Eligibility(unittest.TestCase):
    def setUp(self):
        self.offer=dict(chain_window_available=True,chain_candidates=list(k.STRIKES),
                        chain_previous_variant="jab",chain_previous_outcome="hit")
        self.parent=dict(seq=24,actor="a",target="b",variant="jab",kind="ordinary",
                         contact=11,outcome="hit",result_event="DAMAGE")
        self.meta=dict(tick=12,own="a",target="b",previous_seq=24,opened=11,until=14)

    def test_exact_parent_and_hard_gate(self):
        self.assertTrue(k.eligible(self.offer,self.parent,**self.meta))
        for field,value in (("actor","other"),("target","other"),("kind","counter"),("seq",25),
                            ("contact",10),("outcome","block"),("variant","cross"),
                            ("result_event","ATTACK_CANCELLED")):
            self.assertFalse(k.eligible(self.offer,dict(self.parent,**{field:value}),**self.meta))
        for field,value in (("chain_window_available",False),("chain_previous_variant","cross"),
                            ("chain_previous_outcome","block"),("chain_candidates",["jab","cross"]),
                            ("chain_candidates",["hook","cross","jab"])):
            self.assertFalse(k.eligible(dict(self.offer,**{field:value}),self.parent,**self.meta))
        self.assertFalse(k.eligible(self.offer,self.parent,**dict(self.meta,until=12)))
        self.assertFalse(k.eligible(self.offer,self.parent,**dict(self.meta,tick=13)))

    def test_only_the_requested_window_is_enrolled(self):
        args=dict(every=False,seen=False,enroll=47)
        self.assertTrue(k.selected_window(self.meta,self.meta,**args))
        for key in ("tick","own","target","previous_seq"):
            self.assertFalse(k.selected_window(self.meta,dict(self.meta,**{key:"other"}),**args))
        self.assertFalse(k.selected_window(self.meta,None,every=False,seen=True,enroll=47))
        self.assertFalse(k.selected_window(dict(self.meta,tick=48),None,**args))
        self.assertTrue(k.selected_window(dict(self.meta,tick=48),None,every=True,seen=True,enroll=47))

    def test_decision_is_before_same_tick_charge(self):
        w=dict(self.meta,prefix_length=44,selected="hook",refusal=None)
        strike=dict(actor="a",target="b",kind="chain",tick=12,previous=24,
                    charge=44,seq=46,variant="hook",cost=8)
        k._outcome(w,[strike])
        self.assertEqual((w["charge_seq"],w["start_seq"],w["cost"]),(44,46,8))
        with self.assertRaises(AssertionError):
            k._outcome(dict(w),[dict(strike,charge=43)])

    def test_late_veto_has_no_synthetic_start_or_debit(self):
        w=dict(self.meta,prefix_length=44,selected="cross",refusal=None)
        k._outcome(w,[])
        self.assertEqual(w["refusal"],"late_noncommit")
        self.assertEqual((w["realized"],w["cost"],w["start_seq"],w["charge_seq"]),(None,0,None,None))


class LocalRouting(unittest.TestCase):
    def test_willingness_reapplied_and_native_declines_retained(self):
        weights=dict(jab=.60,cross=.60,hook=.54)
        table=k.willingness_map(weights,.54,"cross")
        self.assertEqual(table,dict(jab="jab",cross="cross",hook="stop"))
        self.assertEqual(k.route("cross","hook","variant",table),("stop","willingness"))
        self.assertEqual(k.route("cross","hook","choice",table),("hook",None))
        self.assertEqual(k.route("cross","stop","variant",table),("cross","not_a_variant"))
        for request in k.STRIKES:
            self.assertEqual(k.route("stop",request,"variant",table),("stop","native_stop"))
        self.assertEqual(k.route("stop","jab","choice",table),("jab",None))
        self.assertEqual(k.route("jab",None,"choice",table),("jab",None))

    def test_decline_leaves_existing_actor_and_deadlines_untouched(self):
        actor=NS(snapshot=NS(max_hp=140),hp=140,guard_active=False,stamina=35.0,
                 attack_recovery_until_tick=15,next_basic_attack_tick=30)
        initial=deepcopy(actor)
        val={"chain_selected_variant":"jab","chosen_action":"continue_jab"}
        with patch.object(k.sta,"stamina_ratio",return_value=.35):
            stop=k._selected(val,{},"stop",actor)
        self.assertEqual(stop["chosen_action"],"stop_and_guard")
        self.assertEqual(actor,initial)
        self.assertEqual(val["chain_selected_variant"],"jab")
        self.assertIsNone(stop["chain_selected_variant"])
        w=dict(tick=13,target="b",own="a",previous_seq=11,selected="stop")
        k._outcome(w,[])
        self.assertEqual((w["realized"],w["cost"]),("stop",0))

    def test_proposal_preserves_set_and_restores_preview(self):
        native={"chain_candidates":list(k.STRIKES),"chain_window_available":True}
        def choose(context,actor):
            data=k.chain.preview_chain(context,actor)
            return dict(data,chain_selected_variant=data["chain_candidates"][0],chain_roll=.2)
        with patch.object(k.chain,"preview_chain",return_value=native) as original, \
             patch.object(k.chain,"choose_chain",choose):
            answer=k._alternative(None,None,0,"hook")
            self.assertIs(k.chain.preview_chain,original)
            self.assertEqual(answer["chain_selected_variant"],"hook")
            self.assertEqual(tuple(answer["chain_candidates"]),k.STRIKES)
            self.assertEqual(tuple(native["chain_candidates"]),k.STRIKES)

    def test_failure_unwinds_all_scoped_hooks_without_a_draw(self):
        old=(k.kernel.choose_chain,k.kernel.choose_active_defense,
             k.kernel.apply_stamina_regen_for_tick,k.chain.preview_chain)
        rng=random.Random(222)
        before=rng.getstate()
        probe=NS(chain=object(),defense=object(),regen=object())
        with self.assertRaisesRegex(ValueError,"probe sentinel"), k._observer(probe), \
             patch.object(k.chain,"choose_chain",side_effect=ValueError("probe sentinel")):
            k._alternative(NS(rng=rng),None,0,"cross")
        self.assertEqual(before,rng.getstate())
        self.assertEqual(old,(k.kernel.choose_chain,k.kernel.choose_active_defense,
                              k.kernel.apply_stamina_regen_for_tick,k.chain.preview_chain))

    def test_extension_covers_last_tick_and_drops_only_termination(self):
        history=[dict(tick=47,event_type="STAMINA_SPENT",seq=3)]
        short=history+[dict(tick=48,event_type="BATTLE_ENDED")]
        later=history+[dict(tick=48,event_type="ATTACK_START")]
        self.assertEqual(k._prefix(short),k._prefix(later))
        self.assertNotEqual(k._prefix(short),k._prefix([dict(history[0],seq=4)]))
        self.assertNotEqual(k._prefix(short),k._prefix([]))


if __name__=="__main__":
    unittest.main()
