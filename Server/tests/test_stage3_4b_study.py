"""No combat or application startup. Test offline routing and refusal boundaries."""
import unittest
from unittest.mock import patch

from tests.stage3_4b_study import Budget, LIMITS


class Limits(unittest.TestCase):
    def test_exact_caps_not_one_more(self):
        for lane in ("short", "full"):
            b = Budget()
            with patch.object(b, "exhausted", return_value=False):
                b.reserve(lane, LIMITS[lane])
                with self.assertRaises(TimeoutError):
                    b.reserve(lane)
            self.assertEqual(b.started[lane], LIMITS[lane])

    def test_either_clock_stops_both_lanes_before_dispatch(self):
        for cpu, wall in ((325, 1), (10, 1490)):
            b = Budget()
            with patch("tests.stage3_4b_study.START", 0), patch("time.process_time", return_value=cpu), \
                    patch("time.perf_counter", return_value=wall):
                for lane in ("short", "full"):
                    with self.assertRaises(TimeoutError):
                        b.reserve(lane)
            self.assertFalse(any(b.started.values()))


class Choice(unittest.TestCase):
    def test_temporal_order_not_bit_order(self):
        from tests.stage3_4b_choices import route, CELLS
        for variant in ("hook", "heavy"):
            offered = [{"cell": f"{variant}:{t}"} for t in (1, 0)]
            self.assertEqual(route(offered, CELLS), "early")
            self.assertEqual(route(offered, [variant+":0"]), "rule")
            self.assertEqual(route(offered[1:], [variant+":1"]), "base")
            self.assertEqual(route([], CELLS), "base")

    def test_missing_episodes_remain_in_hindsight_bound(self):
        from tests.stage3_4b_choices import summarize
        from tests.stage3_4b_study import OLD
        for item in summarize(OLD, []).values():
            self.assertEqual(item["upper"], 192)
            self.assertFalse(item["masks"])

    def test_mismatched_paths_do_not_match(self):
        from tests.stage3_4b_choices import _audit_paths
        frame = dict(seq=1, tick=4, cell="heavy:0", before=["prefix", "actors", "rng"], choice="baseline")
        base = dict(decisions=[frame], draw="draw", hit_key="key", rng={"initial": "seed"})
        for changes in (dict(draw="different"), dict(hit_key="different"),
                        dict(decisions=[dict(frame, before=["other", "actors", "rng"])])):
            with self.assertRaises(AssertionError):
                _audit_paths(dict(base=base, rule=dict(base, **changes)), ())
