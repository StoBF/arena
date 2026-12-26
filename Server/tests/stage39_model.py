"""Two new lab-only tables. No identities, history or simulator passed into prediction."""
import hashlib
import json
from math import isfinite

SCHEMA="stage39_pooled_v1"
CELLS={"F":("damage","zero"),"S":("high","low")}


def feature(name,signal):
    if name=="F":
        return ("damage" if signal else "zero") if type(signal) is bool else None
    if name!="S" or type(signal) is not dict or set(signal)!={"sta","cap"}:return None
    sta,cap=signal["sta"],signal["cap"]
    if any(type(x) not in (int,float) or not isfinite(x) for x in (sta,cap)) or not 0<=sta<=cap or cap<=0:
        return None
    return "high" if sta/cap>=.8 else "low"


def band_of_energy(view):
    key=feature("S",view)
    if not key:return None
    if key=="high":return "at_least_80"
    return "below_60" if view["sta"]/view["cap"]<.60 else "60_to_80"


def cell(n,total,learners,opponents):
    enough=n>=8 and len(learners)>=3 and len(opponents)>=3
    return dict(n=n,sum_cp=total,mean=round(total/(100*n),8) if n else None,learners=sorted(learners),
        opponents=sorted(opponents),supported=enough,action=("jab" if total>0 else "cross") if enough and total else None)


def aggregate(rows):
    return cell(len(rows),sum(r["delta_cp"]for r in rows),{r["learner"]for r in rows},{r["opponent"]for r in rows})


def fit(samples):
    if len({r["id"]for r in samples})!=len(samples):raise ValueError("duplicate room")
    for r in samples:
        if (type(r["delta_cp"]) is not int or any(r[k] not in choices for k,choices in CELLS.items())
            or not all(type(r[k]) is str and r[k] for k in ("id","learner","opponent"))):
            raise ValueError("invalid practice pair")
    return {key:dict(schema=SCHEMA,feature=key,cells={c:aggregate([r for r in samples if r[key]==c])
            for c in options})for key,options in CELLS.items()}


def stability(samples):
    result={}
    for feature_name,cells in CELLS.items():
        result[feature_name]={}
        for label in cells:
            subset=[s for s in samples if s[feature_name]==label]
            total=aggregate(subset)
            groups={}
            for field in ("learner","opponent"):
                omitted={}
                for name in sorted({s[field]for s in samples}):
                    x=aggregate([s for s in subset if s[field]!=name])
                    diff=x["sum_cp"]
                    omitted[name]=dict(n=x["n"],sum_cp=diff,sign=(diff>0)-(diff<0),action=x["action"],
                        same_sign=((diff>0)-(diff<0)==(total["sum_cp"]>0)-(total["sum_cp"]<0)))
                groups[field]=omitted
            result[feature_name][label]=groups
    return result


def practice_gate(models,complete):
    left,right=models["F"]["cells"].values()
    if not complete:reason="incomplete"
    elif not left["supported"] or not right["supported"]:reason="insufficient_support"
    elif not left["action"] or not right["action"]:reason="tie"
    elif left["action"]==right["action"]:reason="constant"
    else:reason=None
    return dict(proceed=reason is None,reason=reason)


def dump(table):
    return json.dumps(table,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":"))


def pin(data):
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def load(data,expected,key):
    if type(data) is not str or pin(data)!=expected or key not in CELLS:raise ValueError("wrong digest or arm")
    x=json.loads(data)
    if (type(x) is not dict or set(x)!={"schema","feature","cells"} or x["schema"]!=SCHEMA or x["feature"]!=key
            or set(x["cells"])!=set(CELLS[key]) or dump(x)!=data):
        raise ValueError("unrecognized table")
    for c in x["cells"].values():
        n,total=c["n"],c["sum_cp"]
        if type(n) is not int or n<0 or type(total) is not int or n==0 and total:
            raise ValueError("invalid count")
        for field in ("learners","opponents"):
            ids=c[field]
            if not all(type(a) is str and a for a in ids) or not int(n>0)<=len(set(ids))<=n:
                raise ValueError("invalid support")
        if dump(c)!=dump(cell(n,total,set(c["learners"]),set(c["opponents"]))):
            raise ValueError("tampered statistics")
    return x


def predict(table,signal):
    if not isinstance(table,dict) or table.get("schema")!=SCHEMA:return None
    key=feature(table.get("feature"),signal)
    if key is None:return None
    row=table["cells"][key]
    return row["action"] if row["supported"] else None


class Decision:
    """A fresh single-use callback, with no simulation handle or clock."""
    def __init__(self,table):
        self.table=table
        self.receipt=None

    def __call__(self,signal):
        if self.receipt is not None:raise AssertionError("policy already consumed")
        name=self.table["feature"]
        chosen=predict(self.table,signal)
        label=feature(name,signal)
        row=self.table["cells"].get(label)
        why="unknown" if not row else "support" if not row["supported"] else "tie" if not chosen else None
        self.receipt=dict(feature=name,signal=signal,cell=label,request=chosen,abstention=why)
        return chosen
