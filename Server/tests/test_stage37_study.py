"""Pure dispatch/analysis controls; no study or database access."""
import unittest
from tests.stage37_study import choose_size,admission
from tests.stage37_score import gate


class Dispatch(unittest.TestCase):
    def test_schedule_does_not_depend_on_any_rewards(self):
        cost=dict(short=9,full=0,cpu_s=20,wall_s=40)
        self.assertEqual(choose_size(cost,[.004,.012])["selected"],[24,8])
        self.assertIsNone(choose_size(cost,[.5,2])["selected"])

    def test_count_every_control_and_reserve_cleanup(self):
        available=dict(short=1199,full=34,cpu_s=295,wall_s=1378)
        self.assertFalse(admission(available,"short",2,0,0))
        self.assertFalse(admission(available,"full",3,0,0))
        self.assertFalse(admission(available,"short",1,5,0))
        self.assertFalse(admission(available,"short",1,0,2))
        self.assertTrue(admission(available,"short",1,1,1))

    def test_pilot_needs_gain_over_both_and_personal_advantage(self):
        d=dict(n=48,contrasts={cut:{key:dict(mean=1,safety=True,disagreements=["room"],improved=["a","b","c"])
            for key in ("G-C","G-N","P-N","P-C","P-G")}for cut in ("24","48")})
        self.assertEqual(gate(d,48)["labels"],list("NGP"))
        d["contrasts"]["48"]["P-G"]["mean"]=0
        self.assertEqual(gate(d,48)["labels"],list("NCG"))
        d["contrasts"]["24"]["G-C"]["mean"]=0
        self.assertEqual(gate(d,48)["labels"],[])
        self.assertEqual(gate(d,49)["labels"],[])

    def test_distinct_heroes_cannot_be_pooled_as_same_responders(self):
        d=dict(n=4,contrasts={cut:{key:dict(mean=1,safety=True,disagreements=["a"],
                improved=list("abc") if key.endswith("C") else list("bcd"))
                for key in ("G-C","G-N","P-N","P-C","P-G")} for cut in ("24","48")})
        self.assertEqual(gate(d,4)["labels"],[])
