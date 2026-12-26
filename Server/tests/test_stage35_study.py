"""No kernel calls: exercise accounting, cuts, and the admission decision."""
import math
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from tests.stage35_study import Meter, same_prefix, check48, PREFIX
from tests.stage35_metrics import measure, selection, outcomes
from app.services.combat_v2.stamina_runtime import can_spend_stamina, basic_attack_stamina_cost


class Limits(unittest.TestCase):
    def setUp(self):
        self.m=Meter(None)
        self.m.commit=lambda:None
        self.m.snapshot=lambda:dict(cpu_s=5,wall_s=8)
        self.m.ticks=48
        self.m.cpu=.2
        self.m.wall=.3

    def test_exact_capacity_including_controls(self):
        for kind,n in (("short",1200),("full",36)):
            self.m.used[kind]=n-1
            self.assertFalse(self.m.admit("whole pair",kind,3,72))
            self.m.book(kind,"same","bare",48)
            with self.assertRaises(TimeoutError):self.m.book(kind,"next","restore",48)
            self.assertEqual(self.m.used[kind],n)

    def test_cost_reservation_and_cleanup(self):
        for cpu,wall in ((300,1),(3,1380)):
            self.m.snapshot=lambda:dict(cpu_s=cpu,wall_s=wall)
            self.assertFalse(self.m.admit("case","short",4,72))
            with self.assertRaises(TimeoutError):self.m.book("short","one","native",72)
        self.assertEqual(self.m.used["short"],0)

    def test_incomplete_discovery_cannot_select(self):
        assert all(x["gate"] is None for x in selection([]).values())


class Receipts(unittest.TestCase):
    def test_real_affordability_exact_float_neighbors(self):
        from app.services.combat_v2 import rational_math
        for variant in ("jab","cross","hook"):
            cost=basic_attack_stamina_cost(variant)
            for x,result in ((math.nextafter(cost,0),False),(cost,True),(math.nextafter(cost,100),True)):
                self.assertEqual(can_spend_stamina(SimpleNamespace(stamina=x),cost),result)

    def test_prestate_and_original_trajectory_must_both_match(self):
        start=dict.fromkeys(PREFIX,1)
        self.assertTrue(same_prefix(start,dict(start)))
        for k in ("previous_seq","prefix_length","prefix","state","rng","target","view"):
            self.assertFalse(same_prefix(start,dict(start,**{k:2})))
        base=dict(prefix48="p",state48="s",n48=77,rng48="r",events="old")
        spec=dict(old_stamp=dict(events="old"))
        self.assertTrue(check48(dict(base,events="new"),base,spec))
        self.assertFalse(check48(dict(base,n48=78),base,spec))
        self.assertFalse(check48(base,dict(base,events="unverified"),spec))

    def test_exact_event_edge_natural_death_and_censoring(self):
        def attack(seq,src,tgt,at,damage,loss,terminal):
            return [seq,3,at,src,tgt,"jab",at,"DAMAGE",damage,None,None,None,loss,terminal,6,
                    "ordinary",None,None,"hit",None,False,seq-1]
        r=dict(own="me",end="elimination",ticks=6,stalls=0,displaced=0,false_reactions=0,win=1,
            timeline=[[4,60,8,50,5],[5,60,8,50,5],[6,60,8,50,0]],proposals=[],defense=[],
            attacks=[attack(2,"me","other",4,8,8,10),attack(3,"other","me",5,7,7,11),
                     attack(14,"me","other",6,15,5,16)],
            flow=[[8,4,"me","dodge_attempt",-6],[12,5,"me","dodge_attempt",-6]])
        actual=measure(r,12,5,29)
        self.assertEqual((actual["outgoing"],actual["incoming"],actual["hp_dealt"]),(15,0,5))
        self.assertEqual(actual["score"],14.88)
        self.assertTrue(actual["complete"] and actual["terminal"])
        self.assertEqual(actual["kills"],1)
        clipped=measure(dict(r,ticks=7,win=None,end="time_limit"),12,5,29)
        self.assertFalse(clipped["complete"])
        self.assertIsNone(clipped["win"])
