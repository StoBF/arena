"""Cross-check archived expenditures and the pre-debit proposal ledger, no simulator."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys


def eligible(p):
    # No event sequence/outcome test. Evaluate the pre-debit gate for a normal
    # choice; movement, counterpunches, forced chains and punishment have
    # different priority. A rounded distance is used only as corroboration.
    return (p[3] in ("ordinary", "insufficient_sta", "not_committed")
            and p[7] == "idle" and p[0] >= max(p[6], p[8])
            and int(p[4]) <= p[5] and p[11] is not None
            and p[9] + 1e-6 >= p[11])


def rows_for(room, actor):
    actions = [dict(zip(room["actions"]["columns"], r, strict=True))
               for r in room["actions"]["rows"]]
    own = [a for a in actions if a["actor"] == actor]
    proposals = [p for p in room["proposals"] if p[1] == actor]
    paid = {r[0]:r for r in room["stamina"] if r[2]==actor and
            (r[3].startswith("basic_attack_") or r[3]=="counter_punch")}
    assert len(own)==len(paid)==room["actors"][actor]["starts"]
    for a in own:
        debit=paid[a["charge"]]
        assert a["seq"]>a["charge"] and debit[1]==a["tick"] and abs(debit[4]+a["cost"])<1e-6
        if a["kind"]=="ordinary":
            p=room["proposals"][a["proposal"]]
            assert eligible(p) and p[12]==a["seq"],p
    first=next((x for x in proposals if eligible(x)),None)
    begin=own[0]["tick"] if own else None
    stats=room["actors"][actor]
    return dict(actor=actor,hero=stats["hero"],first_legal_normal_precharge=first,
        first_swing_any=begin,first_contact=stats["first_contact"],landed=stats["first_landed"],
        damaging=stats["first_damage"],earlier_reason_histogram=dict(Counter(
            p[3] for p in proposals if first is None or p[0]<first[0])),
        approach=sum(p[3]=="approach" for p in proposals),
        rejected_resource=sum(p[3]=="insufficient_sta" for p in proposals),
        still_locked=stats["locked_ticks"],available=stats["available_ticks"],
        actual_basic=stats["basic"],counters=stats["counter"],starts=len(own),
        hit_count=stats["landed"],damage=stats["damage"],
        attack_cost=round(-sum(x[4] for x in paid.values()),7))


def verify(archive, study):
    old={g["key"]:g for g in archive["groups"]}
    results=[]
    for room in study["rooms"]:
        if room["spec"]["kind"]!="ordinary" or room["arm"]!="ordinary":
            continue
        entry=dict(room=room["id"],cohort=room["cohort"],input=room["sha256"],
                   actors=[rows_for(room, actor) for actor in room["order"]])
        assert all(row["first_legal_normal_precharge"] is not None and
                   row["first_legal_normal_precharge"][0]==row["first_swing_any"] for row in entry["actors"])
        if room["cohort"]=="archived":
            basis=old[room["id"]]
            flow=basis["arms"]["ordinary"]["signed_rows"]
            subset=[r for r in room["stamina"] if r[2]==room["student"]]
            assert len(subset)==len(flow)
            for x,y in zip(subset,flow,strict=True):
                assert x[:2]==[y[1],y[0]] and x[3]==y[3] and abs(x[4]-y[2]*y[4])<1e-5
            entry["matching_flow_rows"]=len(flow)
        results.append(entry)
    assert len(results)==24
    return dict(rooms=results,scope="Precharge gate at actual ordinary decision turns, not hypothetical earlier ability during other tasks. It is not inferred solely from the first observed swing.",
                proposal_columns=study["schemas"]["proposals"],actors=48)


if __name__=="__main__":
    d=Path(sys.argv[1]).resolve()
    assert d.parent==Path(__file__).resolve().parents[2]/"artifacts" and d.name.startswith('stage3_3_v2-')
    result=verify(*[json.loads((d/name).read_bytes()) for name in ("baseline-controls.json","strike.json")])
    with (d/'join.json').open("x") as f:json.dump(result,f,indent=2)
    print("first gate cross-checks",result["actors"])
