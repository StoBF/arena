"""Pure logic/row tests for 3.4D. Never construct or execute a battle."""
import unittest

from tests.stage3_4d_arms import ARMS, COLUMNS, decide, last_basic, matches, predict, semantic, unique_attack_map


def _row(schema, **fields):
    names = COLUMNS[schema]
    if set(fields).difference(names):
        raise ValueError("unexpected column")
    return tuple(fields.get(name) for name in names)


def _risk(history, t):
    previous = last_basic(history, t)
    return predict(previous[1] if previous else None, previous[4] if previous else None, t)


class History(unittest.TestCase):
    def test_deadline_before_exactly_at_and_after_now(self):
        for interval, expected in ((17, True), (18, True), (19, False)):
            self.assertIs(predict(81, interval, 99), expected)
        self.assertIs(predict(0, 17, 17), True)

    def test_unknown_does_not_impute_ready_or_borrow_an_older_interval(self):
        self.assertIsNone(_risk([], 20))
        for interval in (None, 0, -3, True, 2.5):
            self.assertIsNone(predict(1, interval, 20))
        for start in (None, -1, 20, 21, False):
            self.assertIsNone(predict(start, 18, 20))
        history = [_row("cadence", tick=0, type="basic", interval=17),
                   _row("cadence", tick=18, type="basic", interval=None)]
        self.assertIsNone(_risk(history, 20))
        self.assertFalse(decide("readiness", 1, 40, None))
        self.assertTrue(decide("readiness", 0, 40, None))

    def test_authorized_continuation_counts_even_after_interruption(self):
        initial = _row("cadence", seq=1, tick=0, type="basic", interval=16)
        chain = _row("cadence", seq=7, tick=4, type="basic", authorized=True, previous=1, interval=18)
        # Resolution/cancellation is not part of an already committed start.
        cancelled = _row("cadence", seq=9, tick=5, type="ATTACK_CANCELLED")
        history = [initial, chain, cancelled]
        self.assertIs(last_basic(history, 20), chain)
        self.assertIs(_risk(history, 20), False)
        self.assertIs(_risk(history, 22), True)

    def test_counter_can_shift_diagnostic_deadline_but_is_not_a_basic(self):
        basic = _row("cadence", seq=1, tick=4, type="basic", interval=16, deadline=20)
        counter = _row("cadence", seq=2, tick=13, type="counter", interval=None, deadline=29)
        self.assertIsNone(_risk([counter], 20))
        self.assertIs(_risk([basic, counter], 20), True)
        self.assertGreater(counter[COLUMNS["cadence"].index("deadline")], 20)

    def test_same_tick_and_future_starts_cannot_change_decision(self):
        prefix = [_row("cadence", tick=210, type="basic", interval=18)]
        for t in (227, 228):
            fixed = _risk(prefix, t)
            for interval in (1, 18, 200, None):
                future = [_row("cadence", tick=t, type="basic", interval=interval, seq=566),
                          _row("cadence", tick=t+1, type="basic", interval=interval, seq=570)]
                self.assertIs(_risk(prefix + future, t), fixed)
                self.assertIs(decide("readiness", 1, 20, _risk(prefix + future, t)), fixed)

    def test_no_private_or_diagnostic_inputs_to_decision(self):
        for key in ("seed", "identity", "opponent", "draw", "own_start_at_t", "winner", "deadline"):
            with self.assertRaises(TypeError):
                decide("readiness", 1, 24, False, **{key: 1})
        for seq, deadline in ((7, 0), (999, 3000)):
            history = [_row("cadence", tick=4, type="basic", interval=16, seq=seq, deadline=deadline)]
            self.assertTrue(decide("readiness", 1, 12, _risk(history, 20)))


class Offers(unittest.TestCase):
    def test_reserve_and_legal_contact_defaults(self):
        for risk in (False, None, True):
            self.assertFalse(decide("reserve", 0, 23.999, risk))
            self.assertTrue(decide("reserve", 0, 24, risk))
            self.assertFalse(decide("reserve", 1, 100, risk))
            self.assertFalse(decide("contact", 1, 100, risk))
            self.assertTrue(decide("contact", 0, 12, risk))
            self.assertFalse(decide("ordinary", 0, 12, risk))
            self.assertFalse(decide("ordinary", 1, 12, risk))

    def test_unpaid_request_or_decline_keeps_fallback_but_paid_blocks(self):
        for risk in (False, None, True):
            self.assertIs(decide("readiness", 1, 20, risk), risk is True)
            self.assertTrue(decide("earliest", 1, 20, risk))
            for arm in ("readiness", "earliest"):
                self.assertTrue(decide(arm, 0, 12, risk, paid=False))
            for arm in ARMS:
                for remaining in (0, 1):
                    self.assertFalse(decide(arm, remaining, 50, risk, paid=True))
                for remaining in (-1, 2):
                    self.assertFalse(decide(arm, remaining, 50, risk))
        with self.assertRaises(ValueError):
            decide("early", 1, 20, True)

    def test_alias_proof_uses_every_offer_not_just_successful_debits(self):
        early = _row("choices", seq=7, tick=8, remaining=1, sta=19, risk=False,
                     wanted=False, paid=False, prior_paid=False)
        late = _row("choices", seq=7, tick=9, remaining=0, sta=19, risk=True,
                    wanted=True, paid=True, prior_paid=False)
        ordinary_prefix = {"choices": [early]}
        paired = {"choices": [early, late]}
        self.assertTrue(matches(ordinary_prefix, "ordinary"))
        self.assertFalse(matches(paired, "ordinary"))
        self.assertTrue(matches(paired, "readiness"))
        self.assertTrue(matches(paired, "contact"))
        self.assertFalse(matches(paired, "earliest"))
        self.assertFalse(matches(paired, "reserve"))
        refusal = _row("choices", remaining=1, sta=30, risk=True, wanted=True,
                       paid=False, prior_paid=False)
        self.assertFalse(matches({"choices": [refusal]}, "contact"))
        self.assertTrue(matches({"choices": [refusal]}, "readiness"))
        self.assertFalse(matches({}, "ordinary"))
        for arm in ARMS:
            self.assertTrue(matches({"choices": []}, arm))

    def test_attack_identity_keeps_both_clocks_and_excludes_all_collisions(self):
        one = dict(seq=39, start=12, due=16, actor="a", target="b", type="ordinary", variant="heavy")
        first = _row("attacks", **one)
        shifted = _row("attacks", **dict(one, seq=40, type="chain", hit_roll=.81, damage=6))
        self.assertEqual(semantic(first), semantic(shifted))
        others = [_row("attacks", **dict(one, **{k: v})) for k, v in (
            ("actor", "c"), ("target", "d"), ("type", "counter"),
            ("variant", "hook"), ("start", 13), ("due", 17))]
        unique, collisions = unique_attack_map({"attacks": [first, shifted, *others, first]})
        self.assertEqual(collisions, {semantic(first)})
        self.assertEqual(set(unique.values()), set(others))
        self.assertNotIn(semantic(first), unique)
