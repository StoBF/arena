"""Synthetic arithmetic and serialization tests. These rows are NOT study evidence."""
from copy import deepcopy
from math import nextafter
from unittest import TestCase

from tests.stage37_model import choose, context, digest, dumps, empty, fit, loads, predict


PAIR = ("jab", "cross")


def trials(hero, values, cell="all"):
    return [dict(id=f"{hero}:{cell}:{i}", learner=hero, cell=cell, delta_cp=value)
            for i, value in enumerate(values)]


class TableLearning(TestCase):
    def setUp(self):
        self.seed = empty(["x", "y", "z"], PAIR)

    def test_empty_under_supported_and_exact_ties_keep_native(self):
        for values in ([], [700] * 7, [-300, 300] * 4):
            model = fit(self.seed, trials("x", values))["final"]["model"]
            for policy in ("C", "G", "P"):
                self.assertIsNone(choose(model, policy, "x", 89, 100, PAIR))
        # A supported personal tie can occur even when the shared mean is positive.
        rows = trials("x", [-100] * 8) + trials("y", [300] * 8)
        p = fit(self.seed, rows)["final"]["predictions"]["x"]["all"]
        self.assertEqual(p["G"]["action"], PAIR[0])
        self.assertEqual((p["P"]["numerator"], p["P"]["action"]), (0, None))

    def test_practice_rewards_alone_can_reverse_a_supported_prediction(self):
        left, right = [fit(self.seed, trials("x", [sign] * 8)) for sign in (1, -1)]
        for policy in ("C", "G", "P"):
            actions = tuple(choose(saved["final"]["model"], policy, "x", 80, 100, PAIR)
                            for saved in (left, right))
            self.assertEqual(actions, PAIR)
        self.assertEqual(self.seed, left["empty"]["model"])
        self.assertEqual(left["history"][-1]["sha256"], left["final"]["sha256"])

    def test_profile_isolation_and_shared_fallback(self):
        rows = trials("x", [900] * 8) + trials("y", [-600] * 8)
        run = fit(self.seed, rows)
        frozen = run["final"]["model"]
        self.assertEqual(frozen["pooled"]["all"], [16, 2400])
        self.assertEqual(frozen["personal"]["z"]["all"], [0, 0])
        self.assertEqual(run["intermediate"]["model"]["personal"]["y"]["all"], [0, 0])
        self.assertEqual(predict(frozen, "P", "x", "all")["action"], "jab")
        y = predict(frozen, "P", "y", "all")
        self.assertEqual((y["numerator"], y["denominator"], y["action"]), (-57600, 256, "cross"))
        z = predict(frozen, "P", "z", "all")
        self.assertEqual((z["reason"], z["action"]), ("shared_fallback", "jab"))
        self.assertIsNone(choose(frozen, "P", "outsider", 90, 100, PAIR))
        self.assertIsNone(choose(frozen, "P", "x", 90, 100, ["jab", "jab", "hook"]))

    def test_future_rows_cannot_affect_prefix_or_earlier_decision(self):
        history = trials("x", [300] * 8)
        before = fit(self.seed, history)["final"]
        for future in (trials("y", [3000] * 8), trials("y", [-3000] * 8)):
            after = fit(self.seed, history + future)
            self.assertEqual(before, after["intermediate"])
            self.assertEqual(after["history"][7]["sha256"], before["sha256"])
            self.assertEqual(choose(before["model"], "P", "x", 90, 100, PAIR), "jab")

    def test_partition_and_constant_use_different_support(self):
        seed = empty(["x"], ("hook", "heavy"), 2)
        run = fit(seed, trials("x", [-200] * 8, "low") + trials("x", [100] * 8, "high"))
        model = run["final"]["model"]
        legal = ["hook", "heavy", "jab", "hook"]
        self.assertEqual(choose(model, "G", "x", nextafter(80.0, 0), 100, legal), "heavy")
        self.assertEqual(choose(model, "G", "x", 80, 100, legal), "hook")
        self.assertEqual(choose(model, "C", "x", 80, 100, legal), "heavy")
        for bad in (None, "80", True, float("nan"), -1, 101):
            self.assertIsNone(context(bad, 100, 2))
            self.assertIsNone(choose(model, "P", "x", bad, 100, legal))

    def test_rebuild_serialize_reload_fail_closed(self):
        rows = trials("x", [800] * 8)
        run = fit(self.seed, rows)
        self.assertEqual(run, fit(self.seed, rows))
        saved = run["final"]
        raw = dumps(saved["model"])
        reloaded = loads(raw, saved["sha256"])
        self.assertEqual(digest(reloaded), saved["sha256"])
        self.assertEqual(choose(reloaded, "P", "x", 90, 100, PAIR), "jab")
        self.assertIsNone(loads(raw, run["empty"]["sha256"]))
        self.assertIsNone(loads(raw[:-1]))
        for bad in (dict(reloaded, schema="other"), dict(reloaded, pair=["jab", "jab"]),
                    dict(reloaded, pooled={"all": [8, 0]}), dict(reloaded, bins=True)):
            self.assertIsNone(choose(bad, "P", "x", 90, 100, PAIR))
        reloaded["personal"]["x"]["all"][1] = -999
        self.assertIsNone(choose(reloaded, "P", "x", 90, 100, PAIR))
        self.assertEqual(dumps(saved["model"]), raw)

    def test_largest_trial_removal_changes_sign_or_loses_support(self):
        run = fit(self.seed, trials("x", [5000] + [-300] * 8))
        result = run["sensitivity"]["x"]["all"]["P"]
        self.assertEqual(result, dict(removed="x:all:0", before="jab", after="cross", changed=True))
        tied = fit(self.seed, trials("x", [-200] * 8))["sensitivity"]["x"]["all"]["G"]
        self.assertEqual(tied, dict(removed="x:all:0", before="cross", after=None, changed=True))

    def test_duplicate_invalid_labels_and_nonempty_initial_rejected_atomically(self):
        row = trials("x", [300])[0]
        original = deepcopy(self.seed)
        for bad in (row, dict(row, id="t", cell="unknown"), dict(row, id="t", learner="foreign"),
                    dict(row, id="t", delta_cp=None), dict(row, id="t", delta_cp=True)):
            with self.assertRaises(ValueError):
                fit(self.seed, [row, bad])
            self.assertEqual(self.seed, original)
        with self.assertRaises(ValueError):
            fit(fit(self.seed, [row])["final"]["model"], [row])
