"""No test here starts a fight. Run the evidence tests with STAGE34C_RUN set."""
from copy import deepcopy
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.stage34c_study import ROOT, Meter, offline, read, check_export_sources, locked, LOCK
from tests.stage34c_census import resolve
from tests.stage34c_verify import verify

# Import under the offline environment without changing other test modules.
with patch.dict(os.environ):
    offline()
    from app.services.combat_v2 import defense_config as rules, guard_runtime as guard
    from app.services.combat_v2.dodge_policy import DodgeLedger
    from tests.stage34c_kernel import blockers, credit, decide, COLUMNS
    from tests.stage34c_analysis import avoidance, equivalent, interval, summarize


def actor(sta=12):
    return SimpleNamespace(hp=50, state="active", is_downed=False, parry_target_id=None,
        parry_recovery_until_tick=0, control_state=None, hit_stagger_until_tick=0,
        knockdown_recovery_until_tick=0, guard_lockout_until_tick=0, current_cast_skill_id=None,
        attack_phase="idle", attack_recovery_until_tick=0, dodge_until_tick=0, stamina=sta,
        posture_current=100, guard_active=False, dodge_cooldown_until_tick=0)


class Mechanics(unittest.TestCase):
    def test_native_boundaries_and_partial_survival(self):
        for sta, ready, veto in [(9.999999, False, ["floor"]), (10, True, ["reserve"]),
                                 (11.99999, True, ["reserve"]), (12, True, [])]:
            a = actor(sta)
            self.assertEqual(guard.can_dodge(a, 2), ready)
            self.assertEqual(blockers(a,2,True,0,2,130**2,130,"hook",0,True), veto)
        self.assertEqual(interval(6), [12,18])
        self.assertEqual(interval(1.125), [12,13.125])
        self.assertIsNone(interval(0))
        self.assertEqual(credit(99.75, .9, 100), .25)
        self.assertEqual(credit(100, .9, 100), 0)

    def test_two_frames_cd_and_commitment(self):
        a = actor()
        self.assertEqual((rules.DODGE_ATTEMPT_COST, rules.DODGE_WINDOW_TICKS, rules.DODGE_COOLDOWN_TICKS),
                         (6,2,12))
        a.dodge_until_tick, a.dodge_cooldown_until_tick = 12,22
        self.assertFalse(guard.can_dodge(a,21))
        self.assertTrue(guard.can_dodge(a,22))
        a.dodge_cooldown_until_tick = 21
        self.assertTrue(guard.can_dodge(a,21))
        for key, value in [("guard_active", True), ("parry_target_id", "other"), ("attack_phase","startup"),
                           ("attack_recovery_until_tick", 23), ("control_state","stun")]:
            b = deepcopy(a)
            setattr(b, key, value)
            self.assertFalse(guard.can_dodge(b,22))

    def test_visibility_range_reaction(self):
        self.assertEqual(blockers(actor(),4,False,3,2,130**2+1,130,"heavy",1,True),
                         ["unseen","reaction","distance"])
        self.assertFalse(blockers(actor(),5,True,3,2,130**2,130,"heavy",0,True))

    def test_no_future_information(self):
        def choose(record):
            current = record["current"]
            return decide("reserve", None, current["remaining"], current["sta"])
        row = dict(current=dict(remaining=0,sta=24), future=dict(variant="jab",roll=0,sta=0))
        self.assertEqual(choose(row), choose(dict(row, future=dict(variant="heavy",roll=1,sta=100))))
        self.assertFalse(decide("reserve", None, 0, 23.99999))
        self.assertTrue(decide("contact", None, 0, 12))
        self.assertFalse(decide("01", 0, 0, 100))
        self.assertFalse(decide("11", 1, 1, 100))
        self.assertFalse(decide("11", None, 0, 100))

    def test_unannounced_data_cannot_change_first_choice(self):
        a,b = actor(18),actor()
        a.snapshot = SimpleNamespace(hero_id=1, combatant_id="a")
        b.snapshot = SimpleNamespace(hero_id=2, combatant_id="b")
        a.position_x_cm = a.position_z_cm = b.position_x_cm = b.position_z_cm = b.attack_start_seq = 0
        event = SimpleNamespace(seq=0,tick=1,event_type="ATTACK_START",actor_combatant_id="b",target_ids=["a"],
            payload=dict(attack_type="basic",active_tick=5,basic_attack_range_cm=130,attack_variant="hook"))
        results=[]
        for future in [{"roll":.01,"variant":"heavy","sta":0},{"roll":.99,"variant":"jab","sta":100}]:
            c=SimpleNamespace(current_tick=5, perception_runtime=SimpleNamespace(seen_this_tick=lambda a,t: {"b"}),
                              events=[event], unannounced=future)
            ledger=DodgeLedger({1:None}, practice="rule_contact")
            with patch("app.services.combat_v2.dodge_policy._orders_allow",return_value=True):
                decision=ledger.propose(c,a,b,"no_guard",legal=True,first_seen=2,delay=2)
            results.append((decision,ledger.pending[1]["view"]))
        self.assertEqual(results[0],results[1])
        self.assertTrue(results[0][0])
        self.assertEqual(set(results[0][1]),{"variant","ticks_to_contact","in_reach","reserve"})

    def test_native_guard_never_displaced(self):
        a, b = actor(), actor()
        a.snapshot = SimpleNamespace(hero_id=1, combatant_id="a")
        b.snapshot = SimpleNamespace(hero_id=2, combatant_id="b")
        b.attack_start_seq = 0
        a.position_x_cm = a.position_z_cm = b.position_x_cm = b.position_z_cm = 0
        c = SimpleNamespace(current_tick=5, perception_runtime=SimpleNamespace(seen_this_tick=lambda a,t: {"b"}),
            events=[SimpleNamespace(seq=0,tick=1,event_type="ATTACK_START",actor_combatant_id="b",target_ids=["a"],
                payload=dict(attack_type="basic",active_tick=5,basic_attack_range_cm=130,attack_variant="hook"))])
        with patch("app.services.combat_v2.dodge_policy._orders_allow",return_value=True):
            for choice in ("guard", "wait_for_perfect", "perfect_block_attempt","dodge","no_guard"):
                ledger = DodgeLedger({1:None}, practice="rule_contact")
                self.assertEqual(ledger.propose(c,a,b,choice,legal=True,first_seen=2,delay=2), choice=="no_guard")

    def test_alias_cycles_and_identity(self):
        sample = dict(aliases={"a":"b","b":"c"}, arms={"c":{"arm":"c"}})
        self.assertEqual(resolve(sample,"a"),"c")
        sample["aliases"]["b"] = "a"
        with self.assertRaises(ValueError):
            resolve(sample,"a")
        with self.assertRaises(ValueError):
            resolve(sample,"absent")

    def test_caps_and_lock(self):
        meter = Meter()
        for kind,n in (("short",1200),("full",36)):
            meter.used[kind] = n
            with self.assertRaises(TimeoutError):
                meter.reserve(kind)
        with patch.object(meter, "cost", return_value={"cpu_s":289, "wall_s":1}):
            meter.used["full"] = 0
            with self.assertRaises(TimeoutError):
                meter.reserve("full")
        with patch.object(meter, "cost", return_value={"cpu_s":1, "wall_s":1390}):
            with self.assertRaises(TimeoutError):
                meter.reserve("full")

    @unittest.skipUnless(os.name=="nt", "Windows named mutex")
    def test_lock(self):
        with locked(LOCK+"-selftest"):
            with self.assertRaises(RuntimeError), locked(LOCK+"-selftest"):
                pass

    def test_horizon_without_choice(self):
        row = dict(focal=[None,None], attacks=[], frames=[], timeline=[[0,12,10,20,10]], flow=[])
        row.update({k:0 for k in ("score","incoming","outgoing","dodge_sta","starts","guards","parries","spent","regen")})
        case = dict(own="a",kind="short",reference=[None,None],arms={"00":row},
                    aliases={k:"00" for k in ("01","10","11","contact","reserve")})
        summarize(case)
        self.assertEqual(case["through"],47)
        self.assertEqual(case["verdict"]["category"],"no_second_chance")
        self.assertFalse(case["verdict"]["net"])
        self.assertTrue(equivalent(row,"11",case["reference"]))


@unittest.skipUnless(os.getenv("STAGE34C_RUN"), "requires exported evidence")
class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = ROOT / "artifacts" / ("stage3_4c-"+os.environ["STAGE34C_RUN"])
        cls.doc = read(out/"learning_evidence.json")
        cls.status = read(out/"verification.json")

    def test_independent_recount_and_sources(self):
        self.assertEqual(verify(self.doc), self.status["independent"])
        check_export_sources(self.doc, self.status)
        self.assertEqual(len(self.doc["census"]["duels"]),30)

    def test_restoration_and_no_instrumentation_effect(self):
        self.assertEqual(len(self.status["controls"]),4)
        for ctrl in self.status["controls"]:
            case, = [c for c in self.doc["cases"] if c["id"] == ctrl["id"]]
            for k in ("events","terminal","ticks"):
                self.assertEqual(case["arms"]["00"][k], ctrl[k])

    def test_changed_prefix_and_passive_miss(self):
        case = next(c for c in self.doc["cases"] if c["id"]=="fresh-4-0:245")
        ref = case["arms"]["00"]
        paid = deepcopy(case["arms"][case["aliases"].get("01","01")])
        self.assertTrue(avoidance(ref,paid,1)["prefix"])
        self.assertFalse(avoidance(ref,paid,1)["saved"])
        for f in paid["frames"]:
            if f[0] == paid["focal"][1]:
                f[8] = "changed"
        self.assertFalse(avoidance(ref,paid,1)["prefix"])

    def test_attacks_flows_frames_and_windows(self):
        for case in self.doc["cases"]:
            for name, row in case["arms"].items():
                self.assertTrue(equivalent(row,name,case["reference"]))
                for table, columns in COLUMNS.items():
                    self.assertTrue(all(len(r)==len(columns) for r in row[table]),table)
                charges = {r[0]:r for r in row["flow"]}
                for a in row["attacks"]:
                    self.assertEqual(charges[a[21]][1:3], [a[1],a[3]])
                    self.assertAlmostEqual(-charges[a[21]][4],a[14])
                for f in row["frames"]:
                    if f[24] == "dodge":
                        self.assertTrue(f[3] and f[13] and not f[5] and f[4]=="no_guard")
                if case["kind"] == "short" and row["end"] == "time_limit":
                    self.assertIsNone(row["win"])
                    self.assertEqual(row["timeline"][-1][0],47)
                if case["kind"] == "full" and name == "00":
                    self.assertEqual(row["events"],case["proof"]["events"])

    def test_automatic_attack_and_delayed_funding(self):
        cases = {c["id"]:c for c in self.doc["cases"]}
        c=cases["control:009"]
        for name, why, sta in (("00","ordinary",7.55),("10","insufficient_sta",1.55)):
            p, = [p for p in c["arms"][name]["proposals"] if p[:2]==[34,c["own"]]]
            self.assertEqual([p[3], *p[9:12]], [why,sta,"tired_light",4])
        c=cases["333002:581"]
        f=[r for r in c["arms"]["00"]["frames"] if r[0]==651 and r[12]<=1]
        self.assertEqual([(r[1],r[3],r[5]) for r in f],[(261,False,["reserve"]),(262,True,[])])

    def test_recovery_clipping_in_export(self):
        case, = [c for c in self.doc["cases"] if c["id"]=="control:068"]
        frames = case["verdict"]["balance"]
        self.assertAlmostEqual(frames[-1]["difference"],3.1)
        self.assertAlmostEqual(frames[-1]["signed_by_reason"]["idle"],-2.9)
        self.assertFalse(frames[-1]["crossed"])
