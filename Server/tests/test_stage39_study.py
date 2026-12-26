"""Synthetic tests only. Never count fixture labels as evidence."""
import unittest
from math import nextafter

from tests import stage39_model as mdl
from tests.stage39_study import affordable,curve
from tests.stage39_analysis import balance


def examples(people=4,rivals=5,n=8):
    return [dict(id=str(j),learner="a"+str(j%people),opponent="o"+str(j%rivals),
        F="damage" if j<n else "zero",S="low" if j<n else "high",delta_cp=100 if j<n else -100)
        for j in range(2*n)]


class Pooled(unittest.TestCase):
    def test_exact_ratio_and_unknown(self):
        tables=mdl.fit(examples())
        self.assertEqual(curve(tables),dict(F=["jab","cross",None],S=["jab","cross",None]))
        self.assertIsNone(mdl.predict(tables["F"],0))
        self.assertIsNone(mdl.predict(tables["S"],dict(sta=10,cap=0)))
        self.assertEqual(mdl.feature("S",dict(sta=nextafter(80.,0.),cap=100)),"low")
        self.assertEqual(mdl.feature("S",dict(sta=80.,cap=100)),"high")
        self.assertEqual(mdl.band_of_energy(dict(sta=60.,cap=100)),"60_to_80")

    def test_requires_independent_people_and_rooms(self):
        for rows in (examples(2),examples(4,2),examples(n=7)):
            tables=mdl.fit(rows)
            self.assertFalse(mdl.practice_gate(tables,True)["proceed"])
            self.assertIsNone(mdl.predict(tables["F"],True))
        self.assertFalse(mdl.practice_gate(mdl.fit(examples()),False)["proceed"])
        with self.assertRaises(ValueError):mdl.fit(examples()+examples())

    def test_unchanged_prefix_future_and_no_private_features(self):
        rows=examples()
        m=mdl.fit(rows)
        frozen=mdl.dump(m["F"])
        self.assertEqual(mdl.predict(m["F"],True),"jab")
        self.assertIsNone(mdl.predict(m["F"],{"previous":True,"roll":0}))
        self.assertIsNone(mdl.predict(m["S"],{"sta":70,"cap":100,"enemy":0}))
        for x in rows:x["delta_cp"]*=-1
        self.assertEqual(mdl.predict(mdl.fit(rows)["F"],True),"cross")
        self.assertEqual(mdl.dump(m["F"]),frozen)

    def test_tied_and_constant_cells_do_not_assess(self):
        rows=examples()
        for x in rows:x["delta_cp"]=100
        self.assertEqual(mdl.practice_gate(mdl.fit(rows),True)["reason"],"constant")
        rows[0]["delta_cp"]=-700
        m=mdl.fit(rows)
        self.assertEqual(mdl.practice_gate(m,True)["reason"],"tie")
        self.assertIsNone(mdl.predict(m["F"],True))

    def test_reload_checks_wrong_feature_digest_and_version(self):
        m=mdl.fit(examples())
        copy={}
        for k,t in m.items():
            raw=mdl.dump(t)
            copy[k]=mdl.load(raw,mdl.pin(raw),k)
            for bad,key in ((raw,"X"),(raw+" ",k),(raw.replace("pooled_v1","other_v2"),k)):
                with self.assertRaises(ValueError):mdl.load(bad,mdl.pin(bad),key)
            with self.assertRaises(ValueError):mdl.load(raw,"bad",k)
        self.assertEqual(copy,m)
        self.assertEqual(curve(copy),curve(m))

    def test_fallback_is_not_retry(self):
        ask=mdl.Decision(mdl.fit(examples())["F"])
        self.assertIsNone(ask(None))
        with self.assertRaises(AssertionError):ask(True)

    def test_reserve_all_and_recount(self):
        cost=dict(short=1199,full=34,cpu_s=274,wall_s=1288)
        self.assertFalse(affordable(cost,"short",2,1,1))
        self.assertFalse(affordable(cost,"full",3,1,1))
        self.assertFalse(affordable(cost,"full",2,2,1))
        self.assertFalse(affordable(cost,"short",1,1,2))
        self.assertTrue(affordable(cost,"short",1,1,1))

    def test_prechoice_debits_same_tick_postchoice_excluded(self):
        trace=dict(own="a",clipping=[],flow=[[8,9,"a","move_search",-1,90,89,0],
            [11,10,"a","idle",.5,89,89.5,.5],[12,10,"a","basic_attack_jab",-6,89.5,83.5,0]])
        found=balance(trace,dict(prefix_length=12,sta=89.5,tick=10,cap=90),dict(initial_sta=90))
        self.assertEqual(found["debits"]["offense"],0)
        self.assertEqual(found["reconstructed"],89.5)
