"""Synthetic data-only checks. No battle and no fitted prediction."""
import math
from unittest import TestCase

from tests import stage38_verify as reader

CELLS={"low":[30,-4800],"high":[112,5600]}


class OpeningReader(TestCase):
    def test_exact_native_boundary_and_coverage_are_separate(self):
        for cap in (94,100,109):
            start=.8*cap
            for value in (math.nextafter(start,0),start,math.nextafter(start,math.inf)):
                window=dict(sta=value,cap=cap)
                self.assertEqual(reader._action("G",window,CELLS),"jab" if value/cap>=.8 else "cross")
        for sta,cap in ((68,94),(100,109)):
            self.assertTrue(reader._energy(dict(sta=sta,cap=cap))[1])
        w=dict(sta=99,cap=100)
        self.assertEqual(reader._energy(w),("high",False))
        self.assertEqual(reader._action("G",w,CELLS),"jab")
        self.assertIsNone(reader._action("G",None,CELLS))

    def test_missing_override_not_a_new_opportunity(self):
        w=dict(eligible=True,tick=31,prefix_length=44)
        self.assertTrue(reader._eligible(0,w,46))
        self.assertFalse(reader._eligible(0,w,42))  # earlier own counter, punish, etc.
        self.assertFalse(reader._eligible(1,w,None))  # previous failed call
        self.assertFalse(reader._eligible(0,dict(w,tick=32),46))
        self.assertFalse(reader._eligible(0,dict(w,eligible=False),46))

    def test_no_alias_for_uncharged_or_changed_path(self):
        b=dict(input="seed",order=["me","you"],rng={"initial":0},windows=[],
               events="events",terminal="state",ticks=96,end="time_limit",event_count=8,
               attacks=[[5]],flow=[[3,-6]],timeline=[])
        self.assertFalse(reader.prior._same_state(b,dict(b)))
        with self.assertRaises(AssertionError):
            reader.prior._same_state(b,dict(b,flow=[]))
        with self.assertRaises(AssertionError):
            reader.prior._resolve(dict(arms={"G":b},aliases={"A":"B","B":"A"}),"A")

    def test_lethal_tick_and_relative_duration(self):
        b=dict(ticks=12,end="elimination",focal=dict(tick=8,prefix_length=100))
        self.assertEqual(reader.prior._bounds("48",b),(100,8,12))
        self.assertIsNone(reader.prior._bounds("48",dict(b,end="time_limit")))
        def arm(t):
            return dict(values={"whole":dict(ticks=t,duration_ticks=t+1)})
        d=reader._duration(dict(arms={"G":arm(12),"N":arm(10)}),"G-N")
        self.assertAlmostEqual(d["relative"],.2)
        self.assertEqual(d["elapsed_delta"],2)

    def test_balance_then_within_hero_then_earliest(self):
        # Even slots can supply the earliest low bin, odd slots the earliest high.
        people={i:"H"+str(i//2)for i in range(12)}
        slots={i:{"low":i+(i%2)*12,"high":i+(1-i%2)*12}for i in people}
        self.assertTrue(reader._feasible(slots,people))
        self.assertEqual(reader._assignment(slots,people),list(range(12)))
        slots[1]={"low":13}
        expected=[12,13]+list(range(2,12))
        self.assertEqual(reader._assignment(slots,people),expected)
        slots[0]={}
        self.assertFalse(reader._feasible(slots,people))
        self.assertEqual(reader._assignment(slots,people),expected[1:])

    def test_screen_never_reads_proposed_action_or_hit(self):
        s=dict(id="p",input="initial",own="actor")
        z=dict(input="initial",own="actor",screen=True,eligible=False,tick=None)
        entry=dict(id="p",screen=z,eligible=False,cell=None)
        self.assertIsNone(reader._screen(s,entry))
        for field in ("native","hit_roll","damage","win","key_hash"):
            with self.assertRaises(AssertionError):
                reader._screen(s,dict(entry,screen=dict(z,**{field:0})))
        sample=dict.fromkeys(reader.SCREEN_STATE,None)
        for key in ("prefix","state","rng","legal","sta"):
            with self.assertRaises(AssertionError):
                reader._link(sample,dict(sample,**{key:"changed"}))

    def test_missing_full_stratum_never_imputed(self):
        short=dict(n=3,by_room=dict(a=dict(cell="low",eligible=True,inside=True),
                                   b=dict(cell="high",eligible=True,inside=False),
                                   c=dict(cell=None,eligible=False,inside=None)))
        full=dict(bins={"low":{"n":0},"high":{"n":0}})
        s=reader._standardize(short,full)
        self.assertEqual(s["known"],0)
        self.assertEqual(s["inside_only"],{})
        self.assertEqual(s["unknown"],dict(low=1,outside=1,no_opportunity=1))

    def test_wrong_version_or_digest_rejected(self):
        with self.assertRaises(AssertionError):
            reader._model(dict(serialized_model='{"schema":"wrong"}',model_sha256=reader.PIN))
