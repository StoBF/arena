"""Static witnesses for classification, attribution, and split budget gates. No simulator calls."""
import unittest
from types import SimpleNamespace
from tests.stage3_4d_arms import COLUMNS, RhythmProbe, unique_attack_map
from tests.stage3_4d_analysis import status, confusion, focal, triggers
from tests.stage3_4d_study import admit


def vector(table, **fields):
    names=COLUMNS[table]
    assert set(fields)<=set(names)
    return [fields.get(k) for k in names]


def records():
    strike=vector("attacks",seq=3,actor="b",target="a",variant="hook",start=1,due=5,
                  result_tick=5,result_kind="DAMAGE",hp_loss=6,damage=6,hit_key="key",hit_roll=.51,
                  outcome="hit",type="ordinary")
    reply=vector("attacks",seq=6,actor="a",target="b",variant="jab",start=4,due=5,
                 result_tick=5,result_kind="DAMAGE",damage=6,type="ordinary")
    f=vector("frames",seq=3,tick=4,legal=True,visible=True,normal="no_guard",vetoes=[],
             state="p",prefix="e",body="body",rng="r")
    later=vector("frames",seq=3,tick=5,visible=True,legal=False,vetoes=["committed","recovery"])
    return dict(own="a",attacks=[strike,reply],frames=[f,later],end="time_limit",ticks=48,
                flow=[],choices=[vector("choices",seq=3,tick=4,remaining=1,risk=True)],proposals=[])


def observed(a,c,b):
    maps={k:unique_attack_map(r) for k,r in zip(("ordinary","contact","readiness"),(a,c,b))}
    return focal(a,c,b,a["choices"][0],"readiness",maps)


class Study(unittest.TestCase):
    def test_strict_save_rejects_later_draw_and_paths(self):
        a,c,b=records(),records(),records()
        b["attacks"][0]=vector("attacks",seq=3,actor="b",target="a",variant="hook",start=1,due=5,
            result_tick=5,result_kind="DODGE",damage=0,hp_loss=0,hit_key="key",hit_roll=.51,policy_payment_tick=4,
            outcome="dodge",type="ordinary",passive_threshold=.6,in_active_window=True)
        b["choices"][0][6]=True
        self.assertEqual(observed(a,c,b)["saved_hp"],6)
        b["attacks"][0][9]="changed"
        self.assertFalse(observed(a,c,b)["strict"])
        b["attacks"][0][9]="key"
        b["frames"][0][8]="mismatched"
        self.assertFalse(observed(a,c,b)["strict"])
        b["frames"][0][8]="e"
        c["attacks"][0][12]=0
        self.assertFalse(observed(a,c,b)["strict"])
        c["attacks"][0][12]=6
        c["frames"][1][3]=True
        self.assertFalse(observed(a,c,b)["strict"])
        b["attacks"][0][1]=0
        self.assertFalse(observed(a,c,b)["strict"])

    def test_do_not_collapse_alternative_defenses(self):
        x=records()
        a=x["attacks"][0]
        self.assertEqual(status(x,a),"closed")
        x["frames"][-1][5]=["guarding"]
        self.assertEqual(status(x,a),"guard")
        for result,outcome,expected in (("PARRY","parried","parry"),("ATTACK_CANCELLED","whiff","cancelled"),
                ("DAMAGE","hit","other_loss")):
            x["frames"][-1][5]=[]
            a[7],a[18]=result,outcome
            self.assertEqual(status(x,a),expected)
        a[6]=None
        x["ticks"]=5
        self.assertEqual(status(x,a),"censored")
        self.assertEqual(status(x,None),"absent")

    def test_unknowns_have_their_own_denominator(self):
        m=confusion([dict(status=k,risk=r) for k,r in (
            ("retained",None),("retained",True),("closed",False),("censored",True))],"risk")
        self.assertEqual([m[k] for k in ("unknown_retained","FP","FN","censored","TP")],[1,1,1,1,0])

    def test_charge_is_the_ledger_event_not_incoming_seq(self):
        obj=SimpleNamespace(rows={8:dict(start=dict(seq=12,tick=5,cost=6,before=14,after=8,
            until_exclusive=7,cooldown_until=17,policy=True))},offers=[(8,5,0,14,False,True)+
                tuple(None for _ in range(19))],chains=[],cadence=[],mode="contact")
        data=dict(frames=[[8,5,14,True]],ledger=dict(attempts=1))
        RhythmProbe.receipts(obj,data,SimpleNamespace(rows=[]))
        self.assertEqual(data["payments"][0][:4],[8,5,12,6])

    def test_no_batch_on_empty_or_inadequate_slot_budget(self):
        meter=SimpleNamespace(cost=lambda:dict(cpu_s=60,wall_s=80,full=19),
                              status=dict(batch=[]),save=lambda:None)
        self.assertFalse(admit(meter,range(3),"inspected_full",True))
        self.assertFalse(admit(meter,range(1),"full_pilot",False))
        self.assertTrue(admit(meter,range(1),"full_pilot",True))
        self.assertEqual(triggers([]),dict(benefit=[],offense_risk=[]))
