"""Pure controller contract tests. No imports of or calls into the combat engine."""
from math import inf, nan, nextafter
import unittest

from tests.stage35_policy import describe, mature_threat, rule, stamina


class FrozenRequests(unittest.TestCase):
    def test_exact_reserve_boundaries(self):
        for cost in (6, 7, 8):
            floor = 12 + cost
            self.assertLess(nextafter(floor, -inf) - cost, 12)
            self.assertEqual(floor - cost, 12)
            self.assertGreater(nextafter(floor, inf) - cost, 12)
        for sta, expected in ((nextafter(18, 0), "stop"), (18., "jab"), (nextafter(18, inf), "jab"),
                              (nextafter(19, 0), "jab"), (19., "cross"), (nextafter(19, inf), "cross"),
                              (19.999999999999986, "cross")):
            self.assertEqual(stamina(dict(sta=sta), "choice"), expected)
            self.assertEqual(stamina(dict(sta=sta), "variant"), "jab" if expected == "stop" else expected)
        self.assertEqual(rule(dict(sta=19.999999999999986, cap=100, threat=None), "choice"), "jab")

    def test_actual_capacity_not_rounded_or_fixed_at_one_hundred(self):
        for cap in (80, 100):
            cut = .60 * cap + 7
            for sta, action in ((nextafter(cut, 0), "jab"), (cut, "cross"), (nextafter(cut, inf), "cross")):
                self.assertEqual(rule(dict(sta=sta, cap=cap, threat=None), "choice"), action)
        for sta in (nextafter(24, 0), 24, nextafter(24, inf)):
            self.assertEqual(rule(dict(sta=sta, cap=100, threat=None), "choice"), "jab")
            self.assertEqual(stamina(dict(sta=sta), "choice"), "cross")

    def test_observation_boundary(self):
        evidence = dict(visible=True, first_seen=10, delay=2, variant="heavy")
        for tick, remaining in ((11, 3), (12, 2), (13, 1)):
            warning = mature_threat(tick=tick, remaining=remaining, **evidence)
            self.assertEqual(warning is None, tick < 12)
            view = dict(sta=83, cap=100, threat=warning)
            self.assertEqual(rule(view, "choice"), "stop" if tick == 12 else "cross")
            self.assertEqual(rule(view, "variant"), "jab" if tick == 12 else "cross")
            self.assertEqual(stamina(view, "choice"), "cross")

    def test_immature_unseen_absent_indistinguishable(self):
        for changes in (dict(visible=False), dict(first_seen=None), dict(first_seen=11), dict(delay=None)):
            args = dict(visible=True, first_seen=9, tick=12, delay=2, variant="hook", remaining=2)
            warning = mature_threat(**{**args, **changes})
            self.assertIsNone(warning)
            self.assertEqual(rule(dict(sta=80, cap=100, threat=warning), "choice"), "cross")

    def test_unavailable_required_field_retains_native(self):
        for view in ({}, {"sta": 80}, {"sta": 80, "cap": 100}, {"sta": 80, "cap": 0, "threat": None},
                     {"sta": 80, "cap": 100, "threat": {"remaining": 1}}):
            self.assertIsNone(rule(view, "choice"))
        for x in (None, -1, True, nan, inf, "80"):
            self.assertIsNone(stamina({"sta": x}, "choice"))
            self.assertIsNone(rule({"sta": x, "cap": 100, "threat": None}, "variant"))
        with self.assertRaises(ValueError):
            rule({}, "unknown")

    def test_forbidden_fields_cannot_change_requests(self):
        for surface in describe()["surfaces"]:
            for threat in (None, dict(variant="hook", remaining=3)):
                for balance in (13, 19, 68):
                    view = dict(sta=balance, cap=100, threat=threat)
                    for x in (0, 1, None, "opposite"):
                        altered = dict(view, actor=x, target=x, seed=x, seq=x, case_id=x, attack_start_seq=x,
                                       opponent_sta=x, enemy_deadline=x, roll=x, winner=x, proposed=x,
                                       future_attack=x, future_hit=x, native=x, score=x, legal_hidden=x)
                        for decision in (rule, stamina):
                            self.assertEqual(decision(view, surface), decision(altered, surface))
