"""Independent-reader fixtures; deliberately no game or learner imports."""
from unittest import TestCase

from tests import stage37_verify as read


class Recount(TestCase):
    def test_duplicates_are_weights_not_extra_legal_choices(self):
        self.assertEqual(read._pool("SUPPORT",85,100),["jab","cross","jab","hook"])
        pool=read._pool("STRIKER",20,100)
        self.assertEqual(pool,["tired_light","jab","tired_light"])
        self.assertEqual(read._slots(pool,"jab"),["tired_light"]*3)
        self.assertEqual(read._pool("VANGUARD",14.99,100),["tired_light"])

    def test_same_tick_prefix_and_unresolved_attack(self):
        def attack(seq,result,tick,damage):
            return dict(seq=seq,result_seq=result,start=7,result_tick=tick,actor="H",target="T",
                        damage=damage,hp_loss=damage,type="ordinary",cost=6,outcome="hit")
        rows=dict(attacks=[attack(1,9,7,9),attack(3,10,7,7),attack(13,None,None,0)],
                  flow=[dict(seq=s,actor="H",tick=7,reason="dodge_attempt",delta=-6) for s in (8,12)],
                  proposals=[])
        z=read._score(rows,"H",10,7,31)
        self.assertEqual(z["outgoing"],7)
        self.assertEqual(z["score"],6.88)
        self.assertEqual(z["unresolved_starts"],1)
        self.assertEqual(z["starts"],1)

    def test_true_terminal_or_unobserved(self):
        b=dict(ticks=22,end="time_limit",focal=dict(tick=8,prefix_length=23))
        self.assertIsNone(read._bounds("24",b))
        b["end"]="elimination"
        self.assertEqual(read._bounds("24",b),(23,8,22))

    def test_model_rebuild_and_sensitive_cell(self):
        log=[dict(id=str(n),learner="a" if n<8 else "b",cell="all",
                  delta_cp=-100 if n<8 else 200) for n in range(16)]
        f=read._rebuild(dict(bins=1,pair=["jab","cross"]),log,["a","b"])
        self.assertEqual(f["final"]["model"]["pooled"]["all"],[16,800])
        self.assertEqual(f["intermediate"]["model"]["personal"]["a"]["all"],[8,-800])
        self.assertIsNone(f["empty"]["predictions"]["a"]["all"]["P"]["action"])
        self.assertEqual(f["final"]["predictions"]["a"]["all"]["G"]["action"],"jab")
        self.assertEqual(f["final"]["predictions"]["a"]["all"]["P"]["action"],"cross")
        self.assertTrue(f["sensitivity"]["a"]["all"]["P"]["changed"])
        self.assertEqual(f["sensitivity"]["a"]["all"]["P"]["removed"],"0")
        with self.assertRaises(AssertionError):
            read._rebuild(dict(bins=1,pair=["jab","cross"]),log+log[:1],["a","b"])

    def test_alias_cycles_and_missing_sample_do_not_become_zero(self):
        with self.assertRaises(AssertionError):
            read._resolve(dict(arms={},aliases={"A":"B","B":"A"}),"B")
        self.assertEqual(read._sample(dict(eligible=False),["jab","cross"]),(None,"no_opportunity"))
        row=dict(eligible=True,arms={k:dict(realized=v,values={"24":None})
                                     for k,v in zip("AB",("jab","cross"))})
        self.assertEqual(read._sample(row,["jab","cross"]),(None,"truncated"))

    def test_zero_opportunity_requires_identical_paths(self):
        whole=dict(score=1,win=None,ticks=96,outgoing=1,dodge_sta=0,stalls=0,displaced=0,false_reactions=0)
        row=dict(id="S:0",learner="a",opponent="b",role="r",side="a",eligible=False,
                 disagrees={"P-G":False},arms={k:dict(values={"48":None,"whole":dict(whole)}) for k in "PG"})
        x=read._paired([row],"P-G","48",[[1]])
        self.assertEqual(x["mean"],0)
        self.assertIsNone(x["eligible_mean"])
        row["arms"]["P"]["values"]["whole"]["score"]=2
        with self.assertRaises(AssertionError):
            read._paired([row],"P-G","48",[[1]])

    def test_admission_not_based_on_single_favorable_comparison(self):
        data={k:{p:dict(mean=2,disagreement_n=4,by_learner={"a":2,"b":2,"c":1},safety=True)
                 for p in read.PAIRS} for k in ("24","48")}
        group=dict(n=12,missing=[],contrasts=data)
        self.assertEqual(read._gate(group)["labels"],list("NGP"))
        data["48"]["P-G"]["mean"]=0
        self.assertEqual(read._gate(group)["labels"],list("NCG"))
        data["24"]["G-C"]["mean"]=0
        self.assertFalse(read._gate(group)["labels"])
        data["24"]["G-C"]["mean"]=1
        data["48"]["G-C"]["by_learner"]={"a":1,"b":2,"d":3}
        self.assertFalse(read._gate(group)["labels"])
        group["missing"]=["last"]
        self.assertFalse(read._gate(group)["labels"])
