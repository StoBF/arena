"""Synthetic receipt fixtures. These tests never invoke the simulator."""
from copy import deepcopy
from unittest import TestCase

from tests import stage310_verify as r


def pair(label,value,split="discovery",later=None):
    if later is None:later=value
    def arm(draw):
        def stats(score):
            return dict(score=score,outgoing=10+score,incoming=10,direct=4,follow_score=score-4,
                        ticks=120,dodge_sta=0,stalls=0,displaced=0,false_reactions=0)
        return dict(win=None,cuts={"24":stats(value if draw else 0),"48":stats(later if draw else 0)})
    return dict(id=label,split=split,arms={"jab":arm(False),"cross":arm(True)})


def roster():
    return {f"K:{i}":dict(id=f"K:{i}",learner=f"H{i//3}",opponent=f"O{i%9}",
                    band=[24,55]if i%2 else [64,95],side="ab"[i%2])for i in range(18)}


class FreshPairs(TestCase):
    def test_choice_sign_equal_state_weight_and_ties(self):
        rows=dict(one=[pair("0",1)],two=[pair(str(i),-1)for i in range(5)],three=[pair("a",0)])
        frozen=r._choose(rows)
        self.assertEqual(frozen["states"],dict(one="cross",two="jab",three="jab"))
        self.assertEqual(frozen["global"],"jab")
        self.assertEqual(r._choose(dict(t=[pair("1",.12),pair("2",-.11),pair("3",-.01)]))["global"],"jab")
        with self.assertRaises(AssertionError):
            r._choose(dict(bad=[pair("z",5,"confirmation")]))

    def test_either_half_group_too_small_blocks_efficacy(self):
        self.assertFalse(r._gate(dict(n=18,pairs=89,missing={"K:1":1}),dict(n=0))["proceed"])

    def test_no_reselection_at_later_cutoff(self):
        specs=roster()
        disc={k:[pair(f"{k}:{j}",3 if i%2 else -3,later=-3 if i%2 else 3)for j in range(5)]for i,k in enumerate(specs)}
        conf={k:[pair(f"{k}:{j}",3 if i%2 else -3,"confirmation",-3 if i%2 else 3)for j in range(5)]for i,k in enumerate(specs)}
        choices=r._choose(disc)
        left=r._split(specs,disc,choices)
        right=r._split(specs,conf,choices,left["states"])
        self.assertEqual(left["counts"],dict(cross=9,jab=9))
        self.assertEqual(right["stability"]["24"]["repeat"],18)
        self.assertEqual(right["stability"]["48"]["reverse"],18)
        self.assertEqual(right["same_horizon_stability"]["48"]["repeat"],18)
        self.assertEqual(right["contrasts"]["24"]["state-global"]["mean"],1.5)
        self.assertEqual(right["contrasts"]["48"]["state-global"]["mean"],-1.5)
        self.assertEqual(right["contrasts"]["24"]["state-global"]["n"],18)
        self.assertEqual(right["contrasts"]["24"]["state-global"]["pairs"],90)
        self.assertFalse(r._gate(left,right)["checks"]["persistent"])

    def test_one_state_not_five_independent_clusters(self):
        rows=[dict(learner="a",opponent="x"),dict(learner="b",opponent="y")]
        draws=r._weights(rows)
        self.assertTrue(all(len(w)==2 and sum(w)>0 for w in draws))
        self.assertEqual(draws,r._weights(rows))
        inside,omitted,n=r._participants([dict(x,n=5)for x in rows],[2,-1],"learner")
        self.assertEqual(inside,{"a":2,"b":-1})
        self.assertEqual(omitted,{"b":2,"a":-1})
        self.assertEqual(n["a"],dict(states=1,pairs=5))

    def test_direct_and_following_effect_at_decision_boundary(self):
        def shot(seq,actor,tick,terminal,damage):
            return dict(seq=seq,start=tick-1,type="ordinary",actor=actor,target="other" if actor=="me"else "me",
                cost=6,result_seq=terminal,result_tick=tick,outcome="hit",result_kind="DAMAGE",
                damage=damage,hp_loss=damage)
        focal=shot(32,"me",11,36,7)
        data=dict(attacks=[shot(8,"other",10,28,30),shot(11,"other",10,30,3),focal,
                 shot(43,"me",34,47,5),shot(49,"me",35,54,10)],
                 flow=[dict(seq=31,tick=10,actor="me",reason="basic_attack_jab",delta=-6),
                       dict(seq=37,tick=11,actor="me",reason="dodge_attempt",delta=-6)],proposals=[])
        x=r._cut(data,"me",focal,(30,10,34))
        self.assertEqual(x["direct"],7)
        self.assertEqual(x["follow_outgoing"],5)
        self.assertEqual(x["score"],8.88)
        self.assertEqual(x["follow_score"],1.88)
        self.assertEqual(x["spent"],12)
        self.assertEqual(x["unresolved_starts"],1)

    def test_lethal_tick_and_unknown_impact_are_not_a_miss(self):
        b=dict(focal=dict(tick=8,prefix_length=25),ticks=9,end="elimination")
        self.assertEqual(r.prior._bounds("48",b),(25,8,9))
        self.assertIsNone(r.prior._bounds("48",dict(b,end="time_limit")))
        a=dict(seq=31,start=8,type="ordinary",actor="me",target="other",cost=7,
               result_seq=None,result_tick=None,outcome="earlier_attacker_ko",result_kind=None,damage=0,hp_loss=0)
        x=r._cut(dict(attacks=[a],flow=[],proposals=[]),"me",a,(25,8,9))
        self.assertEqual((x["direct_resolved"],x["direct_miss"],x["direct_positive"]),(0,0,0))

    def test_split_labels_unique_and_tamper_detected(self):
        duplicate=[dict(id="r",label="X"),dict(id="s",label="X")]
        with self.assertRaises(AssertionError):r._index(duplicate,"label")
        p=dict(bootstrap_seed=123)
        expected=r._hash(p)
        with self.assertRaises(AssertionError):
            r.verify(dict(protocol=dict(p,bootstrap_seed=r.SEED),protocol_sha256=expected))
        bad=dict(id="id",state="K",split="discovery",label="abc")
        for key in bad:
            with self.assertRaises(AssertionError):
                r._pair(dict(bad,**{key:"other"}),bad,{},None,None,None)

    def test_tampered_prefix_changes_identity(self):
        w=dict.fromkeys(r.FIELDS,1)
        b=dict(order=[1,2],rng=dict(initial="A"),focal=w)
        original=r._anchor(b)
        for key in ("prefix","state","rng","pool","deadline","native","actor_observation"):
            changed=deepcopy(b)
            changed["focal"][key]=2
            self.assertNotEqual(original,r._anchor(changed))

    def test_safety_and_all_comparators_are_required(self):
        good=dict(mean=2,ci95=[1,4],improved=4,safety=True)
        p=dict(n=18,pairs=90,missing={},counts=dict(jab=7,cross=11))
        q=dict(p,contrasts={cut:{key:good.copy()for key in r.PAIRS}for cut in r.CUTS})
        self.assertTrue(r._gate(p,q)["proceed"])
        q["contrasts"]["48"]["state-cross"]["safety"]=False
        self.assertFalse(r._gate(p,q)["proceed"])
        q["contrasts"]["48"]["state-cross"]["safety"]=True
        q["contrasts"]["24"]["state-jab"]["ci95"]=[0.,3.]
        self.assertFalse(r._gate(p,q)["proceed"])
