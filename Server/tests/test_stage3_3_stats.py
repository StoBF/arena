"""Lightweight regression of fixed mechanics and input receipts. Never run a simulator."""
from pathlib import Path
import math
import pytest

from tests.stage3_3_stats_analysis import digest, read, reduce, sha, vector

D = Path(__file__).resolve().parents[2] / "artifacts/stage3_3_v2-20261220-0700"


@pytest.fixture(scope="module")
def result():
    data = read(D/"stats.json")
    # Source constants contain tuples (the JSON representation is an array).
    assert digest(reduce(D)) == sha(D/"stats.json")
    assert data["protocol_sha256"] == sha(D/"stats-protocol.json")
    return data


def test_archived_quality_is_not_xp(result):
    past = result["rosters"]["stage3.2"]
    assert [r["Q"] for r in past["metadata"]] == [4,1,1,2,2,2,1,1,1,2,1,1]
    assert all(r["Q"] == sum(x["success"] for x in r["layers"]) for r in past["metadata"])
    assert all(r["battle_xp"] == 0 and r["earned_level"] is None for r in past["metadata"])
    assert (past["higher_Q"], past["equal_Q"], past["lower_Q"]) == (7,4,1)
    assert past["higher_Q_and_HP"] == 7 and past["student_higher_accuracy"] == 11


def test_distinct_hero_scopes_and_role_components(result):
    past, new = (result["rosters"][k] for k in ("stage3.2", "stage3.3"))
    assert past["attribute_winners"]["VANGUARD"] == 10
    assert past["primary_roles"] == {"SUPPORT": 12}
    assert new["primary_roles"] == {"SUPPORT": 8, "VANGUARD": 4}
    for a,b in zip(past["metadata"], new["metadata"], strict=True):
        assert a["database"] != b["database"] and a["snapshot_digest"] != b["snapshot_digest"]
        assert not a["equipped"] and not b["equipped"]
    for row in past["roles"] + new["roles"]:
        assert all(math.isclose(row["base"][k]+row["coeff_part"][k], v, abs_tol=.00001)
                   for k,v in row["score"].items())


def test_complete_ordinary_and_dose_inputs(result):
    for name,n in (("stage3.2",12),("stage3.3",12),("dose",6)):
        rows = result["rosters"][name]["pairs"]
        assert len(rows) == len({x["input"] for x in rows}) == n
        for row in rows:
            a,b = row["student"], row["opponent"]
            va,vb = vector(a),vector(b)
            assert all(math.isclose(vb[k]-va[k],x,abs_tol=1e-8) for k,x in row["opponent_minus_student"].items())
            assert a["hero_id"] != b["hero_id"] and a["database"] == b["database"]
            assert a["initial_order_index"] + b["initial_order_index"] == 1
            assert a["participant"] == b["opponent"] and b["participant"] == a["opponent"]
            assert not a["skills"] and a["intellect"] is None


@pytest.mark.parametrize("index,ids,speeds", [(8,(5,11),(6,5)),(11,(6,7),(11,12))])
def test_exemplar_matchups(result,index,ids,speeds):
    row = result["rosters"]["stage3.2"]["pairs"][index]
    pair = row["student"], row["opponent"]
    assert tuple(p["hero_id"] for p in pair) == ids
    assert tuple(p["stats"]["SPD"]["base"] for p in pair) == speeds
    assert all(p["derived"]["basic_attack_interval_ticks"] == 18 for p in pair)
    assert row["baseline"]["won"] == 1


@pytest.mark.parametrize("tape,side", [(n,s) for n in (0,1) for s in ("a","b")])
def test_thresholds_root_provenance_and_geometry(result,tape,side):
    def row(case):
        return result["experiments"][f"mechanical-{tape}-{side}-{case}"]
    def student(case):
        return row(case)["projection"]["student"]
    for key in ("equal","matched"):
        a = student(key)
        assert a["initial_order_index"] == int(side=="b")
        assert a["derived"] == row(key)["projection"]["opponent"]["derived"]
    assert [student(c)["derived"]["basic_attack_interval_ticks"] for c in ("equal","spd")] == [18,17]
    assert [student(c)["delay"] for c in ("equal","spd","agi","weapon","weapon_agi","agi_weapon")] == [3,3,2,3,2,2]
    assert student("helmet_sta")["STA"] == [100,100] and student("sta")["STA"] == [108,108]
    assert student("helmet_sta")["derived"]["attack_power"] == student("sta")["derived"]["attack_power"] == 11
    assert student("quality")["Q"] == 2 and student("quality")["battle_xp"] == 0
    assert student("quality")["HP"][0] == student("equal")["HP"][0]+5
    assert [row(c)["projection"]["distance_cm"] for c in ("distance129","equal","distance131")] == [129,130,131]
    assert all(student(c)["derived"]["basic_attack_range_cm"]==130 for c in ("equal","role","weapon"))
    for gap in (129,130,131):
        case = row("equal" if gap==130 else "distance"+str(gap))
        proposals = case["log"]["proposals"]
        assert proposals[0][0] == 0 and proposals[0][4] == gap
        assert proposals[0][3] == ("approach" if gap>130 else "ordinary")


def test_tiers_fixed_inputs_not_a_win_requirement(result):
    for i in (0,1):
        for side in "ab":
            values=[result["experiments"][f"tier-{i}-{side}-{t}"] for t in ("lower","equal","higher")]
            assert len({v["projection"]["seed"] for v in values}) == 1
            assert len({v["projection"]["input"] for v in values}) == 3
            assert all(v["projection"]["student"]["stats"]==values[0]["projection"]["student"]["stats"] for v in values)
            assert all(v["student"]["outgoing"]==v["opponent"]["incoming"] for v in values)
            assert all(v["log"]["end"]!="time_limit" for v in values)
