"""Synthetic protocol records only: no combat or application startup."""
import unittest

from tests.stage3_4b_validator import assess, collect, validate_plan


def fixture(n=6):
    roster = {i: ("cohort", i, f"{i:064x}") for i in range(2*n)}
    rooms = []
    for r in range(2*n):
        i, side = divmod(r, 2)
        spec = dict(room=r, student=i, opponent=n + (i + side) % n, frozen_input=f"{r+100:064x}")
        base = dict(events="A", input=spec["frozen_input"], win=0, outgoing=8, incoming=7,
                    dodge_sta=0, spent=0, recovered=0, duration_ticks=100, stall=0,
                    displaced=0, false_reactions=0, opportunities=2)
        arms = dict(ordinary=base, contact=dict(base), candidate=dict(base, events="B", outgoing=9))
        rooms.append(dict(spec=spec, timings=[(1, 0), (2, 1)], arms=arms, aliases={"applied": "candidate"}))
    return roster, rooms


def evaluate(roster, rooms, inspected=False):
    return assess(roster, rooms, treatment="applied", previously_inspected=inspected)


class ProtocolTests(unittest.TestCase):
    def test_pilot_is_not_an_efficacy_plan(self):
        roster, rooms = fixture(3)
        specs = [r["spec"] for r in rooms]
        pilot = validate_plan(roster, specs, purpose="exploratory_pilot")
        self.assertTrue(pilot["feasible"])
        self.assertFalse(pilot["benefit_claim_planned"])
        self.assertFalse(pilot["improvement_count_possible"])
        claim = validate_plan(roster, specs, purpose="efficacy")
        self.assertIn("required_improved_exceeds_enrollment", claim["failures"])
        with self.assertRaises(ValueError):
            validate_plan(roster, specs, purpose="efficacy", required_improved=3)

    def test_aliases_do_not_create_independent_people(self):
        roster, rooms = fixture(3)
        for r, room in enumerate(rooms):
            for key in ("student", "opponent"):
                name = f"{key}-{r}"
                roster[name] = roster[room["spec"][key]]
                room["spec"][key] = name
        outcome = evaluate(roster, rooms)
        self.assertEqual(outcome["plan"]["counts"], dict(learners=3, opponents=3, rooms=6))
        self.assertEqual(len(outcome["improved_vs_both"]), 3)

    def test_minimum_conditions_are_not_power_or_confirmation(self):
        roster, rooms = fixture()
        result = evaluate(roster, rooms)
        self.assertTrue(result["minimum_conditions_met"])
        self.assertEqual(result["joint_power"], "NOT ESTABLISHED")
        self.assertEqual(result["contrasts"]["ordinary"]["interval95"], [1, 1])
        self.assertEqual(len(result["contrasts"]["contact"]["excluding_student"]), 6)
        self.assertIn("not_independent_confirmation", evaluate(roster, rooms, True)["failures"])

    def test_distinct_first_warnings_not_callbacks(self):
        roster, rooms = fixture()
        for room in rooms[:3]:
            room["timings"] = [(1, 0), (2, 0), (2, 0)]
        result = evaluate(roster, rooms)
        self.assertEqual(result["distinct_first_timing"], {"0": 15, "1": 9})
        self.assertIn("timing_1", result["failures"])
        rooms[0]["timings"].append((2, 1))
        with self.assertRaises(ValueError):
            evaluate(roster, rooms)

    def test_paired_arms_only(self):
        roster, rooms = fixture()
        with self.assertRaises(ValueError):
            evaluate(roster, rooms + [rooms[0]])
        rooms[0]["aliases"]["applied"] = "applied"
        with self.assertRaises(ValueError):
            evaluate(roster, rooms)
        rooms[0]["aliases"]["applied"] = "ordinary"
        rooms[0]["arms"]["contact"]["input"] = "other"
        with self.assertRaises(ValueError):
            evaluate(roster, rooms)

    def test_no_credit_for_absent_effect_or_missing_precision(self):
        roster, rooms = fixture()
        for i, room in enumerate(rooms):
            # Mean +1 vs ordinary but a nonpositive lower bound; zero vs contact.
            room["arms"]["candidate"]["outgoing"] = (6 if i < 6 else 12)
            room["arms"]["contact"]["outgoing"] = room["arms"]["candidate"]["outgoing"]
        result = evaluate(roster, rooms)
        self.assertNotIn("ordinary:effect", result["failures"])
        self.assertIn("ordinary:positive_lower95", result["failures"])
        self.assertIn("contact:effect", result["failures"])
        self.assertIn("minimum_students_improved", result["failures"])

    def test_all_safety_limits_against_both_controls(self):
        roster, rooms = fixture()
        for room in rooms:
            room["arms"]["contact"]["win"] = 1
            room["arms"]["candidate"].update(outgoing=6, incoming=0, duration_ticks=106,
                 dodge_sta=18, displaced=1, false_reactions=1, stall=1)
        problems = evaluate(roster, rooms)["failures"]
        for control in ("ordinary", "contact"):
            for guard in ("offense", "dodge_sta", "displaced", "false_reactions", "duration", "stalls"):
                self.assertIn(f"{control}:{guard}", problems)
        self.assertIn("contact:win", problems)
        self.assertNotIn("ordinary:win", problems)

    def test_locked_historical_pilot(self):
        result = collect()
        self.assertEqual(result["unpublished_384"]["distinct_first_timing"], {"0": 4, "1": 12})
        self.assertIn("contact:offense", result["unpublished_384"]["failures"])
        self.assertEqual(result["applied_384"]["contrasts"]["ordinary"]["changed_rooms"], 0)
        self.assertEqual(result["separate_free_attack_warnings"], [["fresh-1-0", 558, 566]])
