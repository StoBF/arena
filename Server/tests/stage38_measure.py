"""Primary measurement from the whole trajectory, never used inside a selector."""
from collections import Counter
from statistics import median

from tests.stage37_score import METRICS, CUTS, physical, branch, outcome, metrics, summary
from tests.stage38_plan import CONTRASTS, ARMS, inside


def same_until_choice(left,right):
    from tests.stage38_kernel import same_prefix,stamp
    assert left["input"]==right["input"] and left["order"]==right["order"]
    assert left["rng"]["initial"]==right["rng"]["initial"]
    assert same_prefix(left["focal"],right["focal"])
    for a,b in zip(left["windows"],right["windows"],strict=True):
        assert same_prefix(a,b)
        if a["selected"]!=b["selected"]:
            assert a["applied"] and b["applied"] and a["eligible"]
            return dict(tick=a["tick"],prefix=a["prefix"],state=a["state"],prefix_length=a["prefix_length"],
                        realized=[a["realized"],b["realized"]],price=[a["cost"],b["cost"]])
        assert all(a[k]==b[k]for k in ("realized","charge_seq","start_seq","cost"))
    assert stamp(left)==stamp(right)
    assert all(left[k]==right[k]for k in ("attacks","timeline","flow","proposals","defense","cadence"))
    return None


def attach(r):
    group=r["group"]
    native=branch(r,"N")
    w=native["focal"]
    r.update(tick=w["tick"] if w else None,cell=r["prediction"]["cell"] if w else None,
             inside=inside(w["sta"],w["cap"]) if w else None,
             excluded=None if w else native["opening"]["reason"],native=w["native"] if w else None,
             outcomes={k:outcome(b,group)for k,b in r["arms"].items()},first_difference={},paired={},duration={})
    assert bool(w)==bool(r["prediction"])
    for pair in CONTRASTS:
        left,right=pair.split("-")
        a,b=branch(r,left),branch(r,right)
        first=r["first_difference"][pair]=same_until_choice(a,b)
        assert bool(first)==bool(w and a["focal"]["realized"]!=b["focal"]["realized"])
        if w and pair in ("G-A","G-B"):
            assert (first is None)==(pair==("G-A" if r["cell"]=="high" else "G-B"))
        r["duration"][pair]=dict(relative=a["ticks"]/max(1,b["ticks"])-1,engine_delta=a["ticks"]-b["ticks"],
            elapsed_delta=len(a["timeline"])-len(b["timeline"]))
        r["paired"][pair]={}
        for cut in CUTS[group]:
            x,y=metrics(r,left,cut),metrics(r,right,cut)
            if x is None or y is None:
                if not w and cut!="whole" and first is None:
                    assert a["events"]==b["events"] and a["terminal"]==b["terminal"]
                    delta=dict.fromkeys(METRICS,0)
                else:delta=None
            else:
                delta={k:round(x[k]-y[k],8)for k in METRICS}
            r["paired"][pair][cut]=delta
    r["status"]="complete"


def lightweight(r):
    # No path splicing: retain the original branch for every query; release
    # large raw arrays only after serializing this room into the journal.
    keys="id group learner opponent side role tick cell inside excluded aliases outcomes paired first_difference duration".split()
    small={k:r[k]for k in keys}
    small["arms"]={k:{field:b[field]for field in ("ticks","win","windows")} for k,b in r["arms"].items()}
    return small


def aggregate(rows,group):
    def one(selected):
        if not selected:return dict(n=0)
        data=summary(selected,group)
        data["counts"]=dict(Counter(r["cell"] or "no_opportunity"for r in selected))
        for cut,table in data["contrasts"].items():
            for pair,x in table.items():
                a,b=pair.split("-")
                x["median_relative_duration"]=round(median(r["duration"][pair]["relative"] for r in selected),8)
                x["added_wins"]=[r["id"]for r in selected if branch(r,a)["win"]==1 and branch(r,b)["win"]!=1]
        return data
    base=one(rows)
    base.update(inside=one([r for r in rows if r["inside"]]),
                bins={k:one([r for r in rows if r["cell"]==k]) for k in ("low","high")},
                outside=one([r for r in rows if r["inside"] is False]),
                exclusions={r["id"]:r["excluded"]for r in rows if r["tick"] is None})
    return base
