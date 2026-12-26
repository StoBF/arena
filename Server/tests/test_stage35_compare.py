"""Data-only regression fixtures. No kernel invocation or service imports."""
from copy import deepcopy
import unittest

from tests.stage35_compare import compare


def sample():
    strike=[1,3,7,"B","A","hook",7,"DAMAGE",6,"direct",.42,None,6,6,8,"ordinary",.65,.3,"hit",.65,False,0]
    state=[1,7,"B","A",120**2,130,True,90,90,"none","none","idle",5,False,None,0,24,100,"effects",{}]
    window=dict(tick=5,own="A",target="B",previous_seq=2,prefix_length=4,prefix="p",state="body",
                rng="rng",key_hash="hash",roll=.45,native="stop",selected="stop",realized="stop",cost=0)
    return dict(input="input",own="A",order=["A","B"],windows=[window],event_log=[
        [0,2,"B","STAMINA_SPENT"],[1,3,"B","ATTACK_START"],[2,3,"A","ATTACK_START"],
        [3,5,"A","DAMAGE"],[4,5,"A","STAMINA_RESTORED"],[5,7,"B","ATTACK"],[6,7,"B","DAMAGE"]],
        attacks=[strike],contact_state=[state],frames=[
            [1,6,23,False,None,[],None,None,None,"body",0,0,1,True,4,2,14400,130,False,False,
             0,False,.5,.5,None,5,None]],zones=[[1,7,"B","A","hook","zone",.51,"TORSO",None]],
        chains=[],draws=[],defense=[],flow=[],posture=[],timeline=[],proposals=[])


def block(row):
    x=row["attacks"][0]
    x[8]=x[12]=0
    x[18]="perfect_block"
    row["contact_state"][0][13]=True
    row["defense"]=[[5,7,"B","PERFECT_BLOCK",None,1]]


class Comparison(unittest.TestCase):
    def test_decision_is_after_earlier_same_tick_events(self):
        a,b=sample(),sample()
        b["event_log"][4]=[4,5,"A","STAMINA_SPENT"]
        b["windows"][0].update(selected="jab",realized="jab",cost=6)
        c=compare(a,b,"A",5)
        self.assertTrue(c["prefix_equal"])
        self.assertEqual(c["first"]["event"][0],0)
        self.assertEqual(c["first"]["decision"][2][-1],6)
        b["event_log"][3][3]="MISS"
        self.assertFalse(compare(a,b,"A",5)["prefix_equal"])

    def test_matching_exposure_and_hit_required(self):
        a,b=sample(),sample()
        block(b)
        c=compare(a,b,"A",5)
        self.assertEqual((c["strict_rescues"],c["saved_hp"]),(1,6))
        self.assertEqual(compare(b,a,"A",5)["lost_hp"],6)
        for group,index in (("attacks",9),("attacks",10),("zones",5),("contact_state",8)):
            wrong=deepcopy(b)
            wrong[group][0][index]=None
            self.assertEqual(compare(a,wrong,"A",5)["saved_hp"],0)
        b["attacks"][0][18]="parried"
        b["attacks"][0][9]=None
        self.assertEqual(compare(a,b,"A",5)["saved_hp"],0)

    def test_collisions_and_replacements_not_credited(self):
        a,b=sample(),sample()
        block(b)
        b["attacks"].append(b["attacks"][0].copy())
        c=compare(a,b,"A",5)
        self.assertTrue(c["collisions"])
        self.assertFalse(c["protection"])
        b["attacks"].pop()
        b["attacks"][0][5]="cross"
        self.assertEqual(len(compare(a,b,"A",5)["unmatched"]),2)

    def test_key_change_is_not_an_rng_override(self):
        a,b=sample(),sample()
        a["draws"]=[[6,"A",1,"before"]]
        b["draws"]=[[6,"A",2,"after"]]
        res=compare(a,b,"A",5)
        self.assertEqual(res["first"]["rng"],"parry")
        self.assertIsNone(res["first"]["hit"])
        self.assertEqual(b["draws"][0][3],"after")

    def test_raw_threshold_without_matching_refusal_insufficient(self):
        a,b=sample(),sample()
        for row,amount in ((a,20),(b,19.999999999999986)):
            row["posture"]=[[6,"A","attack","idle","idle",0,0,0,amount,90,False,None]]
        self.assertFalse(compare(a,b,"A",5)["resource_link"]["verified"])
        a["posture"][0][8]=6.0
        b["posture"][0][8]=5.999999999999999
        resources=compare(a,b,"A",5)["resource_link"]
        self.assertEqual(resources["crossings"][0][1],6)
        self.assertEqual(resources["verified"],0)

    def test_empty_tick_is_not_a_match(self):
        a,b=sample(),sample()
        a["windows"]=b["windows"]=[]
        self.assertFalse(compare(a,b,"A",None)["prefix_equal"])
