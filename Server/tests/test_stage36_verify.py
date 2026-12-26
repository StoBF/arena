"""Pure ledger regressions, independent of application and simulation code."""
from math import nextafter
import unittest

from tests import stage36_verify as v


class Routes(unittest.TestCase):
    def test_reserve_is_the_proposal_price_for_both_arms(self):
        for proposed,price in v.COST.items():
            boundary=price+12.
            permitted=lambda sta:v._masked(False,"tactical_preference",proposed,sta,True)
            self.assertFalse(permitted(nextafter(boundary,0)))
            self.assertTrue(permitted(boundary))
            self.assertTrue(permitted(nextafter(boundary,100)))
            self.assertEqual(v._action("stop",proposed,True,"F"),proposed)
            self.assertEqual(v._action("stop",proposed,True,"J"),"jab")
        self.assertFalse(v._masked(False,"tactical_preference","hook",19.999999999999986,True))

    def test_approval_and_veto_are_not_overrides(self):
        self.assertFalse(v._masked(True,None,"cross",100,True))
        self.assertFalse(v._masked(False,"low_stamina","cross",100,True))
        self.assertFalse(v._masked(False,"tactical_preference","cross",100,False))
        for arm in ("N","F","J"):
            self.assertEqual(v._action("hook","hook",False,arm),"hook")
            self.assertEqual(v._action("stop","hook",False,arm),"stop")

    def test_dangling_and_cyclic_aliases_not_zeroed(self):
        r=dict(aliases=dict(J="F",F="N"),arms=dict(N={}))
        self.assertEqual(v._resolve(r,"J"),"N")
        r["aliases"]["F"]="J"
        with self.assertRaises(AssertionError):
            v._resolve(r,"J")
        r["aliases"]["F"]="absent"
        with self.assertRaises(AssertionError):
            v._resolve(r,"J")


class Accounting(unittest.TestCase):
    def test_terminal_impact_and_earlier_same_tick_excluded(self):
        def attack(seq,src,tgt,impact,when,raw,effective):
            return dict(seq=seq,start=3,actor=src,target=tgt,result_tick=when,result_seq=impact,damage=raw,
                        hp_loss=effective,outcome="hit",type="ordinary")
        rows=dict(attacks=[attack(3,"L","R",11,4,8,8),attack(4,"R","L",12,5,7,7),
                           attack(20,"L","R",26,7,10,3)],
                  flow=[dict(seq=s,actor="L",tick=5,reason="dodge_attempt",delta=-6) for s in (10,13)],
                  proposals=[])
        result=v._cut(rows,"L",13,5,7)
        self.assertEqual((result["outgoing"],result["incoming"],result["hp_dealt"]),(10,0,3))
        self.assertEqual(result["score"],9.88)
        self.assertEqual(v._cut(rows,"L",12,5,7)["incoming"],7)

    def test_late_unresolved_and_early_death(self):
        w=dict(tick=47,prefix_length=183)
        self.assertEqual(v._bounds("fresh","48",96,"time_limit",w),(183,47,95))
        self.assertEqual(v._bounds("fresh","48",55,"elimination",w),(183,47,55))
        self.assertIsNone(v._bounds("fresh","48",95,"time_limit",w))
        self.assertIsNone(v._bounds("fresh","24",96,"time_limit",None))
        self.assertEqual(v._bounds("U","71",72,"time_limit",dict(tick=7,prefix_length=22)),(22,7,71))

    def test_no_window_is_a_paired_zero_not_a_focal_score(self):
        outcome=dict(ticks=96,win=None,score=7,outgoing=7,dodge_sta=0,stalls=0,
                     displaced=0,false_reactions=0)
        branch=dict(values={"whole":outcome,"48":None},changed=0)
        record=dict(id="S:0",learner="a",opponent="b",role="r",side="a",eligible=False,
                    arms=dict(N=branch,F=branch))
        pair=v._paired([record],"F","N","48",[[1]])
        self.assertEqual((pair["n"],pair["mean"],pair["total"]),(1,0,0))
        self.assertIsNone(pair["eligible_mean"])
        self.assertIsNone(pair["override_mean"])
        self.assertEqual(pair["ci95"],[0,0])

    def test_gate_requires_both_horizons_and_multiple_heroes(self):
        a=dict(mean=1.,safety=True,by_learner=dict(A=.3,B=.1,C=1))
        b=dict(a)
        group=dict(n=96,missing=[],contrasts={"24":{"F-N":a},"48":{"F-N":b}})
        self.assertTrue(v._admission(group,"F")["pass_gate"])
        b["by_learner"]["B"]=0.
        self.assertFalse(v._admission(group,"F")["pass_gate"])
        b["by_learner"]["B"]=.1
        a["safety"]=False
        self.assertFalse(v._admission(group,"F")["pass_gate"])
        a["safety"],b["mean"]=True,0
        self.assertFalse(v._admission(group,"F")["pass_gate"])
        b["mean"],group["n"]=1.,95
        self.assertFalse(v._admission(group,"F")["pass_gate"])


if __name__=="__main__":
    unittest.main()
