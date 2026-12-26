"""Synthetic diagnostics only: no kernel calls, no playing of the sealed inputs."""
from unittest import TestCase
from tests.stage310_plan import tasks
from tests.stage310_study import affordable
from tests.stage310_score import lock_choices, decision, cut


class ProtocolTests(TestCase):
    def test_strict_partition_and_exact_ties(self):
        plan=tasks([str(i)for i in range(18)])
        self.assertEqual(len(plan),180)
        self.assertEqual(len({x["label"]for x in plan}),180)
        rows=[dict(x,delta={"24":1 if x["state"]=="0" else -1 if x["state"]=="1" else 0,"48":999})for x in plan[:90]]
        choices=lock_choices(rows)
        self.assertEqual(choices["states"]["0"],"cross")
        self.assertEqual(choices["states"]["2"],"jab")
        self.assertEqual(choices["global"],"jab")
        with self.assertRaises(ValueError):lock_choices(rows[:-1])
        with self.assertRaises(ValueError):lock_choices([*rows[:-1],dict(rows[-1],split="confirmation")])

    def test_charge_controls_and_reserve_complete_half_state_and_reader(self):
        used=dict(short=1191,full=0,cpu_s=270,wall_s=1275)
        self.assertFalse(affordable(used,10,1,1))
        self.assertFalse(affordable(used,4,4,1))
        self.assertFalse(affordable(used,4,1,5))
        self.assertTrue(affordable(used,4,1,1))

    def test_direct_is_not_the_exchange_and_unresolved_is_not_a_miss(self):
        # A previous contact on the same tick lies immediately before the edge.
        def shot(seq,source,target,variant,finish,damage):
            x=[None]*22
            x[:9]=[seq,10,12,source,target,variant,12 if finish else None,"DAMAGE" if finish else None,damage]
            x[12:16]=[damage,finish,7,"ordinary"]
            x[18]="hit" if finish else "truncated"
            return x
        prior=shot(1,"a","b","jab",5,15)
        prior[6]=10
        b=dict(own="a",focal=dict(tick=10,prefix_length=6,target="b",start_seq=7),
            attacks=[prior,shot(7,"a","b","cross",9,6),shot(12,"b","a","jab",13,2)],
            flow=[],defense=[],timeline=[[34,60,90,90,80]],proposals=[],end="time_limit",ticks=35,
            stalls=0,displaced=0,false_reactions=0,win=None)
        result=cut(b,24)
        self.assertEqual((result["direct"],result["follow_score"],result["score"]),(6,-2,4))
        b["attacks"][1]=shot(7,"a","b","cross",None,0)
        result=cut(b,24)
        self.assertIsNone(result["strike"]["damage"])
        self.assertEqual((result["direct_miss"],result["unresolved_starts"]),(0,1))
        with self.assertRaises(ValueError):cut(b,48)

    def test_all_comparators_and_safety_are_required(self):
        rows={k:dict(mean=1.,ci95=[.001,2],safety=True,by_learner={str(i):1. for i in range(4)})
              for k in ("state-jab","state-cross","state-global")}
        output=dict(pairs=90,choices=dict(jab=1,cross=17),contrasts={"24":rows,"48":{k:dict(v)for k,v in rows.items()}})
        self.assertTrue(decision(output)["proceed"])
        output["contrasts"]["48"]["state-global"]["mean"]=0
        self.assertFalse(decision(output)["proceed"])
        output["contrasts"]["48"]["state-global"]["mean"]=1
        rows["state-cross"]["safety"]=False
        self.assertFalse(decision(output)["proceed"])
