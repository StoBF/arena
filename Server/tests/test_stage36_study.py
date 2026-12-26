"""No fights or fixture writes: exercise the exact live dispatch and receipt checks."""
from unittest import TestCase

from tests.stage35_study import PREFIX
from tests.stage36_study import Meter, same_prefix
from tests.stage36_analysis import admission


class TestControls(TestCase):
    def setUp(self):
        self.m = Meter(None)
        self.m.commit = lambda: None
        self.clock = dict(cpu_s=0,wall_s=0)
        self.m.snapshot = lambda: dict(self.m.used, **self.clock)

    def test_reserve_the_entire_room_and_cleanup(self):
        self.m.used["full"] = 34
        self.assertFalse(self.m.admit("D","full",3,550))
        self.assertTrue(self.m.admit("D","full",2,550))
        self.clock["cpu_s"] = 295
        self.assertFalse(self.m.admit("D","full",2,550))
        self.clock.update(cpu_s=0,wall_s=1378)
        self.assertFalse(self.m.admit("S","short",4,96))
        self.assertFalse(self.m.status["attempts"])

    def test_book_controls_restore_and_failed_call_before_dispatch(self):
        self.m.used["short"] = 1196
        for arm in ("plain","N","F","restore"):
            self.m.book("short","U",arm,72)
        self.assertEqual(self.m.used["short"],1200)
        with self.assertRaises(TimeoutError):
            self.m.book("short","U","retry",72)
        self.assertEqual(len(self.m.status["attempts"]),4)
        self.clock.update(cpu_s=300)
        with self.assertRaises(TimeoutError):
            self.m.book("full","D","N",1200)

    def test_budget_adapts_to_paid_time(self):
        self.m.charge(self.m.snapshot(),dict(ticks=96,execution_horizon=96))
        self.m.full_costs.append((14,20))
        self.clock.update(cpu_s=257)
        self.assertFalse(self.m.admit("D","full",3,550))

    def test_prefix_checks_order_pointer_state_and_draw(self):
        a = dict.fromkeys(PREFIX,1)
        self.assertTrue(same_prefix(a,dict(a)))
        for k in ("own","target","previous_seq","prefix_length","prefix","state","rng","key_hash","roll"):
            self.assertFalse(same_prefix(a,dict(a,**{k:0})))
        self.assertFalse(same_prefix(None,a))

    def test_partial_never_licenses_a_pilot(self):
        for result in admission([{"status":"complete"}]*95).values():
            self.assertFalse(result["pass_gate"])
            self.assertTrue(result["incomplete"])
