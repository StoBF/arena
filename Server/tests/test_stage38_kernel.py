"""Synthetic pre-choice and receipt fixtures only: zero kernel executions."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import stage38_kernel as k
from tests import test_stage37_kernel as prior


class FirstOnly(TestCase):
    def setUp(self):
        # The 3.7 fixture is an already-authorized callback with a deterministic
        # seed. It does not construct or run a fight.
        prior.NativeSelectorTests.setUp(self)
        # A first ordinary preview of heavy/hook reads this field even when
        # there is no injury or preceding chain outcome.
        self.actor.chain_previous_outcome = None
        p = k._Opening.__new__(k._Opening)
        p.__dict__.update(self.probe.__dict__)
        p.first_start = None
        p.screening = False
        self.probe = p

    def choose(self, tick):
        self.ctx.current_tick = tick
        self.probe.witness.decided["a"][0] = tick
        return self.probe.select(**self.args).variant

    def test_screen_never_reads_proposal_or_even_computes_its_index(self):
        p = self.probe
        p.screening = True
        p.native_select = Mock(side_effect=AssertionError("proposal leaked"))
        with patch.object(k.old.variants, "_deterministic_index", side_effect=AssertionError("extra draw")):
            with self.assertRaises(k._Screened) as stopped:
                self.choose(13)
        p.native_select.assert_not_called()
        p.policy.assert_not_called()
        x = stopped.exception.args[0]
        self.assertTrue(x["eligible"])
        self.assertNotEqual(len(x["pool"]), len(x["legal"]))
        self.assertTrue(set(x).isdisjoint({"native", "roll", "index", "key_hash", "winner", "attacks", "score"}))
        self.assertIsNone(self.actor.last_basic_attack_variant)
        p.screening = False
        p.native_select = k.old.kernel.select_basic_attack_variant
        self.choose(13)
        p.first["prefix"] = k.old.digest([])
        x["input"] = "mock"
        row = dict(input="mock", focal=p.first)
        self.assertTrue(k.screen_matches(x, row))
        self.assertFalse(k.screen_matches(dict(x, state="different"), row))
        self.assertFalse(k.screen_matches(dict(x, input="other"), row))

    def test_boundary_and_equal_action_consume_one_and_only_one_chance(self):
        self.probe.policy = "same"
        f = k.old.variants._deterministic_index
        before = self.ctx.rng.getstate()
        with patch.object(k.old.variants, "_deterministic_index", wraps=f) as counted:
            self.choose(31)
            w = self.probe.windows[0]
            self.assertTrue(w["applied"])
            self.assertEqual(w["native"], w["selected"])
            self.actor.last_basic_attack_variant = None
            self.probe.policy = Mock(return_value="jab")
            self.choose(31)
            self.probe.policy.assert_not_called()
            self.assertEqual(counted.call_count, 2)
        self.assertEqual(before, self.ctx.rng.getstate())

    def test_single_slot_then_new_legal_options_must_not_reopen(self):
        self.actor.stamina = 10
        self.choose(5)
        self.assertEqual(self.probe.windows[0]["pool"], ["tired_light"])
        self.actor.stamina = 90
        self.actor.last_basic_attack_variant = None
        self.choose(8)
        self.assertTrue(self.probe.windows[1]["eligible"])
        self.assertFalse(self.probe.windows[1]["applied"])
        self.probe.policy.assert_not_called()

    def test_forced_opening_keeps_everything_native(self):
        self.actor.forced_reengage_until_tick = 8
        self.choose(7)
        self.assertEqual(self.probe.windows[0]["gate"], "forced")
        self.actor.last_basic_attack_variant = None
        self.choose(14)
        self.assertFalse(self.probe.windows[1]["applied"])
        self.probe.policy.assert_not_called()

    def test_t32_is_late(self):
        self.choose(32)
        self.assertTrue(self.probe.windows[0]["eligible"])
        self.assertFalse(self.probe.windows[0]["applied"])
        self.probe.policy.assert_not_called()

    def test_prior_nonordinary_start_including_sequence_zero(self):
        self.probe.first_start = 0
        self.choose(9)
        self.probe.policy.assert_not_called()
        self.assertFalse(self.probe.windows[0]["opening_candidate"])
        self.assertFalse(self.probe.windows[0]["applied"])

    def test_anti_repeat_changes_reachability_not_the_raw_pool(self):
        self.actor.last_basic_attack_variant = "jab"
        self.choose(8)
        w = self.probe.windows[0]
        self.assertIn("jab", w["legal"])
        self.assertNotIn("jab", w["slots"])
        self.assertEqual(w["gate"], "repeat")
        self.probe.policy.assert_not_called()

    def test_invalid_request_consumed_no_second_attempt(self):
        self.probe.policy = Mock(return_value="unknown")
        self.choose(7)
        self.assertEqual(self.probe.first["refusal"], "invalid_request")
        self.actor.last_basic_attack_variant = None
        self.choose(14)
        self.assertEqual(self.probe.policy.call_count, 1)
        self.assertFalse(self.probe.windows[1]["applied"])

    def test_callback_fault_restores_selector_counter_and_enrollment(self):
        self.probe.policy.side_effect = RuntimeError("intentional")
        initial = (k.old.variants._deterministic_index, k.old.variants.preview_basic_attack_variant,
                   k.old.kernel.select_basic_attack_variant)
        with self.assertRaisesRegex(RuntimeError, "intentional"):
            with k.old._observer(self.probe):
                self.choose(8)
        self.assertEqual(initial, (k.old.variants._deterministic_index, k.old.variants.preview_basic_attack_variant,
                                   k.old.kernel.select_basic_attack_variant))
        self.assertEqual(self.probe.enroll, 31)
        self.assertIsNone(self.actor.last_basic_attack_variant)

    def test_alias_needs_first_commit_correct_debit_no_later_override(self):
        self.probe.policy = "cross"
        self.choose(8)
        w = self.probe.first
        w.update(realized="cross", start_seq=2, charge_seq=0, cost=7)
        a = [None]*22
        a[:6] = [2,8,10,"a","b","cross"]
        a[14], a[15], a[21] = 7, "ordinary", 0
        paid = [0,8,"a","basic_attack_cross",-7,83.,76.,None]
        r = dict(own="a", pair=list(k.PAIR), focal=w, windows=[w], attacks=[a], flow=[paid])
        self.assertTrue(k.matches(r,"cross"))
        self.assertFalse(k.matches(r,"jab"))
        self.assertFalse(k.matches(r,"unknown"))
        for key,value in (("cost",6),("native_index_calls",2),("rng_stable",False),("charge_seq",1)):
            altered = deepcopy(r)
            altered["windows"][0][key] = value
            self.assertFalse(k.matches(altered,"cross"),key)
        for kind in ("chain","counter","punish"):
            earlier = list(a)
            earlier[0],earlier[15] = 0,kind
            changed = deepcopy(r)
            changed["focal"]["prefix_length"] = 1
            changed["attacks"].insert(0,earlier)
            self.assertFalse(k.matches(changed,"cross"))
        altered = deepcopy(r)
        altered["windows"].append(dict(w, applied=False, request="cross"))
        self.assertFalse(k.matches(altered,"cross"))
        paid[4] = -6
        self.assertFalse(k.matches(r,"cross"))

    def test_terminal_without_attack_not_a_choice(self):
        row = dict(own="a",attacks=[],windows=[],focal=None,end="elimination")
        self.assertEqual(k._opening(row)["reason"],"terminal_before_start")
        self.assertFalse(k._opening(row)["eligible"])
