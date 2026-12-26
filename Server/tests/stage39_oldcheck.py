"""Recount the self-contained legacy witness, using no other study code or files."""
from collections import Counter
from math import isclose


def _opening(tag, group, columns):
    seen=set()
    debits,credits=Counter(),Counter()
    equality=aliases=ticks=0
    for row in group["rows"]:
        identity=row["id"]
        assert identity.startswith(tag+":") and identity not in seen
        seen.add(identity)
        assert row["logical"]==("A" if tag=="T" else "N")
        aliases+=row["logical"]!=row["physical"]
        cap,balance=row["cap"],row["starting"]
        assert balance==cap and row["first_seq"]>=row["prefix_length"]
        last=-1
        paid_ticks=[]
        for raw in row["flow"]:
            f=dict(zip(columns,raw,strict=True))
            assert last<f["seq"]<row["prefix_length"]
            last=f["seq"]
            assert f["before"]==balance
            balance+=f["delta"]
            assert 0<=balance<=cap and f["after"]==balance
            if f["delta"]<0:
                debits[f["reason"]]-=f["delta"]
                paid_ticks.append(f["tick"])
            else:
                credits[f["reason"]]+=f["delta"]
            assert f["delta"]==-1 and f["reason"] in ("move_engage","move_search")
        assert paid_ticks==list(range(row["tick"]))
        assert balance==row["sta"]
        equality+=cap-balance==row["tick"]
        ticks+=row["tick"]
    missing=set(group["missing"])
    assert not missing & seen and len(missing)==len(group["missing"])
    assert len(seen)+len(missing)==group["rooms"] and len(seen)==group["n"]
    assert group["exact"]==equality==len(seen)
    assert group["debits"]==dict(debits) and group["credits"]==dict(credits)=={}
    assert sum(debits.values())==ticks
    return dict(n=len(seen),rooms=group["rooms"],aliases=aliases,exact=equality,ticks=ticks,
                debits=dict(debits),credits=dict(credits),missing=sorted(missing))


def _windows(group,columns):
    seen,covered,early,late=set(),set(),set(),set()
    n=below=first_low=0
    same=Counter(windows=0,own=0,incoming=0,later_excluded=0)
    for row in group["records"]:
        key,own,other=row["id"],row["own"],row["target"]
        assert key.startswith("R:") and key not in seen and own!=other
        seen.add(key)
        starts,results={},{}
        for raw in row["attacks"]:
            a=dict(zip(columns["attacks"],raw,strict=True))
            seq=a["seq"]
            assert 0<=seq<row["event_count"] and seq not in starts
            assert {a["actor"],a["target"]}=={own,other}
            starts[seq]=a
            end=a["result_seq"]
            if end is None:
                assert a["result_tick"] is None
                continue
            assert seq<end<row["event_count"] and end not in results
            assert a["start"]<=a["result_tick"]
            results[end]=a
        assert not starts.keys() & results.keys()
        boundary=-1
        linked=set()
        for w in row["windows"]:
            edge,t=w["prefix_length"],w["tick"]
            assert boundary<=edge<row["event_count"]
            boundary=edge
            assert (w["own"],w["target"])==(own,other)
            assert w["eligible"]==(w["gate"] is None)
            if w["start_seq"] is not None:
                seq=w["start_seq"]
                assert seq not in linked and starts[seq]["type"]=="ordinary"
                linked.add(seq)
            # Sequence breaks ties: a later effect on this tick must not qualify.
            previous={own:[],other:[]}
            same_tick=[]
            later=0
            for seq,a in sorted(results.items()):
                at=a["result_tick"]
                if seq>=edge:
                    assert at>=t
                    later+=at==t
                    continue
                assert at<=t
                previous[a["actor"]].append(seq)
                if at==t:same_tick.append(a["actor"])
            assert previous[own]==w["prior_own"] and previous[other]==w["prior_incoming"]
            both=all(v in w["pool"] and v in w["legal"] for v in ("jab","cross"))
            accepted=bool(w["eligible"] and both and all(previous.values()))
            assert w["matches"]==accepted
            if not accepted:continue
            assert all(v in w["slots"] for v in ("jab","cross"))
            f=dict(zip(columns["payment"],w["payment"],strict=True))
            a=starts[w["start_seq"]]
            assert a["actor"]==f["actor"]==own and a["target"]==other
            assert w["authorization"]==a["type"]=="ordinary"
            assert f["tick"]==t==a["start"] and w["realized"]==a["variant"]
            assert edge<=f["seq"]==a["charge_seq"]==w["charge_seq"]<a["seq"]
            assert f["before"]==w["sta"] and f["reason"]=="basic_attack_"+a["variant"]
            assert isclose(-f["delta"],a["cost"],abs_tol=1e-8)
            low=w["sta"]/w["cap"]<.60
            n+=1
            below+=low
            first_low+=low and key not in covered
            covered.add(key)
            if 24<=t<=55:early.add(key)
            if 64<=t<=95:late.add(key)
            same["windows"]+=bool(same_tick)
            same["own"]+=same_tick.count(own)
            same["incoming"]+=same_tick.count(other)
            same["later_excluded"]+=later
        assert linked=={q for q,a in starts.items() if a["actor"]==own and a["type"]=="ordinary"}
    summary=dict(windows=n,rooms=len(covered),below60=below,first_below60=first_low,
                 band_rooms=[len(early),len(late)],overlap=len(early&late),union=len(early|late),
                 same_tick=dict(same))
    assert all(group[k]==val for k,val in summary.items())
    assert len(seen)==96 and summary==dict(windows=231,rooms=90,below60=33,first_below60=2,
        band_rooms=[72,75],overlap=61,union=86,same_tick=dict(windows=19,own=0,incoming=19,later_excluded=0))
    return summary


def verify(audit):
    """Validate all emitted rows. This checks forensic timing, not permission to observe."""
    if not __debug__:raise ValueError("assertions required")
    cols=audit["columns"]
    opening={tag:_opening(tag,audit["opening"][tag],cols["opening_flow"]) for tag in "TELRQ"}
    assert [opening[t]["n"] for t in "TELRQ"]==[142,48,12,95,12]
    assert [opening[t]["rooms"] for t in "TELRQ"]==[144,48,12,96,12]
    assert opening["T"]["missing"]==["T:030","T:089"] and opening["R"]["missing"]==["R:046"]
    counts=Counter()
    for row in opening.values():counts.update(row["debits"])
    assert counts=={"move_search":1923,"move_engage":2847}
    return dict(opening=opening,exact=sum(g["exact"] for g in opening.values()),
                debits=dict(counts),native_R=_windows(audit["native_R"],cols))
