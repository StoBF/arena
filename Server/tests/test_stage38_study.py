"""No simulator calls. Check the actual pinned table, not a surrogate fit."""
from math import nextafter
import unittest

from tests.stage38_plan import OLD, Shared, load_shared, inside, select, read, classify, model, MODEL_PIN
from tests.stage38_study import affordable


class LockedDecision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=read(OLD/"learning_evidence.json")["serialized"]["final"]
        cls.table=load_shared(cls.raw)

    def test_exact_ratio_in_original_model_including_unsupported_range(self):
        for sta,expected in [(nextafter(80.,0.),"cross"),(80,"jab"),(nextafter(80.,100.),"jab"),
                             (65.5,"cross"),(98,"jab")]:
            for hero in self.table["personal"]:
                rule=Shared(self.table,hero)
                self.assertEqual(rule({"sta":sta,"cap":100}),expected)
                self.assertEqual(rule.receipt["action"],expected)
                self.assertEqual(rule.receipt["sha256"],MODEL_PIN)
        self.assertEqual(model.digest(self.table),MODEL_PIN)

    def test_shared_has_no_second_application(self):
        rule=Shared(self.table,"H1")
        self.assertEqual(rule({"sta":90,"cap":100}),"jab")
        with self.assertRaises(AssertionError):
            rule({"sta":79,"cap":100})

    def test_no_unsigned_model_or_different_sign(self):
        for bad in (self.raw+" ",self.raw.replace("stage37_ordinary_v1","test_v2"),self.raw.replace("-4800","4800")):
            with self.assertRaises(ValueError):load_shared(bad)

    def test_exact_descriptive_bounds_do_not_become_policy_gates(self):
        self.assertTrue(inside(68,94) and inside(100,109))
        self.assertFalse(inside(nextafter(68.,0),94))
        self.assertFalse(inside(nextafter(100.,101),109))


class Screening(unittest.TestCase):
    def test_receipt_rejects_leaked_proposal_or_result(self):
        spec=dict(id="Q:000",input="i",slot=0,round=0)
        data=dict(input="i",screen=True,eligible=True,sta=79,cap=100)
        self.assertTrue(classify(spec,data)["eligible"])
        for k in ("native","index","damage","win","hit_roll","selected"):
            with self.assertRaises(AssertionError):classify(spec,dict(data,**{k:"hidden"}))

    def test_balance_is_fixed_by_support_not_damage(self):
        rows=[dict(id=f"Q:{i:03}",eligible=True,slot=i,cell="high" if i<6 else "low")for i in range(12)]
        rows.append(dict(rows[0],id="Q:012"))
        self.assertEqual(select(rows)["ids"],[x["id"]for x in rows[:12]])
        self.assertTrue(select(rows)["complete"])
        rows[7]["eligible"]=False
        self.assertEqual(select(rows)["low"],5)
        self.assertFalse(select(rows)["complete"])

    def test_dispatch_includes_controls_screens_and_reserves_whole_groups(self):
        used=dict(short=1199,full=34,cpu_s=294,wall_s=1378)
        self.assertFalse(affordable(used,"full",3,1,1))
        self.assertFalse(affordable(used,"short",2,1,1))
        self.assertFalse(affordable(used,"short",1,6,1))
        self.assertFalse(affordable(used,"short",1,1,2))
        self.assertTrue(affordable(used,"short",1,1,1))
