"""Independent, synthetic data-reader controls. No simulation or learned policy."""
from math import nextafter
from unittest import TestCase

from tests import stage39_verify as v


class ReaderBoundaries(TestCase):
    def setUp(self):
        self.z=dict(seq=7,actor="me",target="rival",tick=30,result_seq=17,type="ordinary",
                    seen_before=["rival"],seen_after=["rival"],outcome="miss",available_tick=30)

    def test_strict_same_tick_order_and_pending(self):
        history=[dict(self.z,result_seq=5),self.z,dict(self.z,result_seq=None)]
        self.assertEqual(v._latest(history,"me","rival",17)["result_seq"],5)
        self.assertIs(v._latest(history,"me","rival",18),self.z)
        self.assertEqual(v._visible(self.z,"me","rival",30,17),(None,"pending"))
        self.assertEqual(v._visible(self.z,"me","rival",30,18),(False,"known"))
        self.assertEqual(v._visible(dict(self.z,available_tick=31),"me","rival",30,18),(None,"delayed"))

    def test_no_stale_success_or_hidden_labels(self):
        x=dict(self.z,seq=20,result_seq=27,outcome="perfect_block")
        z=v._latest([self.z,x],"me","rival",34)
        for kwargs,reason in ((dict(),"ambiguous"),(dict(type="counter"),"counter"),
                              (dict(seen_after=[]),"unseen"),(dict(target="other"),"wrong_target")):
            self.assertEqual(v._visible(dict(z,**kwargs),"me","rival",34,34),(None,reason))
        self.assertEqual(v._visible(dict(z,outcome="block"),"me","rival",34,34),(True,"known"))
        self.assertEqual(v._visible(dict(z,outcome="parried"),"me","rival",34,34),(False,"known"))

    def test_assigned_bounds_not_later_opportunity(self):
        for band in v.BANDS:
            for t,ok in ((band[0]-1,False),(band[0],True),(band[1],True),(band[1]+1,False)):
                w=dict(eligible=True,tick=t)
                self.assertEqual(v._eligible(w,band,True,False),ok)
                self.assertFalse(v._eligible(w,band,False,False))
                self.assertFalse(v._eligible(w,band,True,True))

    def test_unknown_feedback_does_not_force_other_arms_to_abstain(self):
        w=dict(sta=80.,cap=100.,feedback=None)
        table={"S":{"cells":{"high":{"action":"jab"},"low":{"action":"cross"}}}}
        self.assertIsNone(v._request(w,"F",table))
        self.assertEqual(v._request(w,"S",table),"jab")
        self.assertEqual(v._request(dict(w,sta=nextafter(80.,0.)),"S",table),"cross")
        self.assertEqual(v._request(w,"B",table),"cross")
        self.assertIsNone(v._request(None,"A",table))

    def test_support_ties_identical_room_and_held_out_sign(self):
        rows=[dict(id=str(j),learner=str(j%3),opponent=str(j%4),F="damage",S="high",delta_cp=100)for j in range(8)]
        self.assertIsNone(v._summary(rows[:7])["action"])
        self.assertIsNone(v._summary([dict(x,learner="alone") for x in rows])["action"])
        self.assertIsNone(v._summary([dict(x,opponent="alone") for x in rows])["action"])
        self.assertIsNone(v._summary([dict(x,delta_cp=0) for x in rows])["action"])
        tables,loo=v._tables(rows)
        self.assertEqual(tables["F"]["cells"]["damage"]["action"],"jab")
        self.assertIsNone(loo["F"]["damage"]["learner"]["1"]["action"])
        self.assertFalse(v._go(tables,96))
        with self.assertRaises(AssertionError):v._tables(rows+[rows[0]])

    def test_complete_practice_needs_two_different_signs(self):
        tables={"F":{"cells":{"zero":{"action":"jab"},"damage":{"action":"jab"}}}}
        self.assertFalse(v._go(tables,96))
        tables["F"]["cells"]["damage"]["action"]="cross"
        self.assertFalse(v._go(tables,95))
        self.assertTrue(v._go(tables,96))

    def test_missing_pair_and_no_opportunity_are_not_training_zeros(self):
        self.assertEqual(v._sample(dict(eligible=False)),(None,"no_opportunity"))
        self.assertEqual(v._sample(dict(eligible=True,F=None)),(None,"unknown"))
        self.assertEqual(v._sample(dict(eligible=True,F="zero",arms={"A":{"realized":None}})),(None,"not_committed"))

    def test_duration_and_primary_require_both_bands_and_all_comparators(self):
        self.assertFalse(v._gate(dict(n=47,missing=[]))["proceed"])
        cs={k:dict(mean=1,safety=True)for k in v.PAIRS}
        g=dict(n=48,missing=[],contrasts={"48":cs},all_behavior={"requests":{"F":dict(jab=7,cross=18)}},
               bands={"early":dict(eligible=10),"late":dict(eligible=15)},
               by_room={"r":dict(decisions={"F":{"realized":"jab"},"S":{"realized":"cross"}})})
        self.assertTrue(v._gate(g)["proceed"])
        cs["F-S"]["mean"]=0
        self.assertFalse(v._gate(g)["proceed"])
        cs["F-S"]["mean"]=1
        g["bands"]["early"]["eligible"]=9
        self.assertFalse(v._gate(g)["proceed"])
        g["bands"]["early"]["eligible"]=10
        cs["F-A"]["safety"]=False
        self.assertFalse(v._gate(g)["proceed"])
