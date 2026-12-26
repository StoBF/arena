"""Offline ordinary-strike intervention at the native selector's return boundary.

Only the return value of the ordinary preview can differ. The kernel still
selects a target, orders/authorizes the action, remembers its variant, sets
all deadlines, pays, commits and resolves it. All trace hashes are diagnostics;
the callback gets a new two-number dict, never a tick, identity, RNG or outcome.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from unittest.mock import patch

from app.services.combat_v2 import attack_variant_runtime as variants
from app.services.combat_v2 import defense_config, effect_runtime, parry_runtime
from app.services.combat_v2 import simulation_kernel as kernel, stamina_runtime as sta
from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
from tests.stage3_1_trace import Trace, _name, _rng
from tests.stage3_3_strikes import StrikeObserver, ident
from tests.stage34c_kernel import project
from tests.stage3_4d_arms import RhythmProbe, _control
from tests.stage35_kernel import COLUMNS as PRIOR, _state


PAIR = ("jab", "cross")
COST = {v: sta.basic_attack_stamina_cost(v) for v in ("jab","cross","hook","heavy","tired_light")}
COLUMNS = {k: PRIOR[k] for k in ("attacks","flow","proposals","timeline","defense","cadence",
                                    "chains","draws","zones","action_timing")}
COLUMNS["windows"] = (
    "Own ordinary selector calls only. pool: native weights before anti-repeat; slots: after the single "
    "native step on a repeated index, before injury preference. legal: unique affordable options in raw "
    "pool. eligible: additional conservative lab gates. applied: enrolled, including N. request: valid "
    "directive or null. selected: passed to executor. realized/start_seq: actual committed action or null. "
    "View = own current STA, capacity only. Prefix is SHA-256 of canonical events before prefix_length; "
    "key_hash/index are post-hoc diagnostics of the ordinary selector, never supplied to a policy.")
COLUMNS["movement"] = ("One movement planner call, pre and post. xy and other_xy are [x,z] in cm. "
    "visible is the perception set at decision time; sight is geometric visibility; line is the kernel "
    "melee/contact test. Distance is the kernel integer, distance_sq is exact squared separation.")
PREFIX = ("tick","own","target","prefix_length","prefix","state","rng","pool","slots","legal","view",
          "deadline","previous","key_hash","index","native","eligible","applied","gate","conditions")


def stamp(row):
    return {k:row[k] for k in ("events","terminal","event_count","ticks","end","rng")}


def same_prefix(a,b):
    if a is None or b is None:
        return a is b
    return all(a[k]==b[k] for k in PREFIX)


def _slots(pool, previous):
    # This is one adjacent step, NOT a rejection sampler. Duplicates may keep
    # a repeated move alive. No counterfactual injury roll is evaluated.
    multiple=len(set(pool))>1
    return [pool[(i+1)%len(pool)] if multiple and v==previous else v for i,v in enumerate(pool)]


def _gate(pool,slots,legal,native,pair,checks):
    if not pool or any(v not in COST for v in pool):return "unknown_pool"
    if native not in legal:return "unavailable"
    if native=="tired_light":return "exhaustion"
    if len(legal)<2:return "no_choice"
    if not all(v in legal for v in pair):return "not_in_pool"
    if not all(v in slots for v in pair):return "repeat"
    if checks["injured"]:return "injury"
    if checks["forced"]:return "forced"
    if not checks["planner"]:return "planner"
    if not all(checks[k] for k in ("ready","visible","line","range","clear")):return "veto"
    return None


def _request(policy,view,native,pair):
    if policy=="N" or policy is None:return None,None
    if policy=="same":return native,None
    value=policy(dict(view)) if callable(policy) else policy
    if value is None:return None,None
    if type(value) is not str or value not in pair:
        return None,"invalid_request"
    return value,None


def matches(row,policy):
    """Same input/horizon required separately. Never alias a failed request."""
    if "windows" not in row:return False
    for w in row["windows"]:
        request=None
        if w["applied"]:
            if not w["eligible"] or not w["realized"]:return False
            request,_=_request(policy,w["view"],w["native"],row["pair"])
        if w["selected"]!=(request or w["native"]):return False
        if w["realized"] is None:
            if w["applied"] or w["start_seq"] is not None or w["charge_seq"] is not None or w["cost"]:
                return False
            continue
        if w["selected"]!=w["realized"] or w["realized"] not in w["legal"]:return False
        if w["cost"]!=COST[w["realized"]]:return False
        attacks=[a for a in row["attacks"] if a[0]==w["start_seq"]]
        debits=[f for f in row["flow"] if f[0]==w["charge_seq"]]
        if len(attacks)!=1 or len(debits)!=1:return False
        a,f=attacks[0],debits[0]
        if not (a[15]=="ordinary" and a[1]==w["tick"]==f[1] and a[3]==w["own"]==f[2]
                and a[4]==w["target"] and a[5]==w["realized"] and w["prefix_length"]<=f[0]<a[0]
                and a[21]==f[0] and f[3]=="basic_attack_"+a[5] and f[5]==w["sta"]
                and a[14]==w["cost"] and abs(f[4]+w["cost"])<1e-8):
            return False
    return True


def _key(context,a,b,previous,pool):
    if len(pool)<=1:return None,0
    fields=(context.seed_fingerprint,context.battle_uuid,context.current_tick,ident(a),ident(b),
            a.next_basic_attack_tick,previous)
    raw=hashlib.sha256("|".join(map(str,fields)).encode()).digest()
    return raw.hex(),int.from_bytes(raw[:8],"big")%len(pool)


def _position(engine,context,a,b):
    def xy(x):return [x.position_x_cm,x.position_z_cm]
    def point(x):return dict(x=x.position_x_cm,z=x.position_z_cm)
    arena=context.arena_runtime
    return dict(xy=xy(a),other_xy=xy(b),distance=engine._distance_cm(a,b),
        distance_sq=(a.position_x_cm-b.position_x_cm)**2+(a.position_z_cm-b.position_z_cm)**2,
        reach=effect_runtime.current_basic_attack_range_cm(a),sta=a.stamina,
        visible=ident(b) in context.perception_runtime.seen_this_tick(a,context.current_tick),
        sight=arena is None or arena.has_line_of_sight(point(a),point(b)),
        line=engine._basic_attack_line_clear(context,a,b))


class _Ordinary(RhythmProbe):
    # Preserve the ordinary, unmodified baseline. Do not call the old
    # experimental defense choices or run a second parry preview.
    propose=Trace.propose

    def __init__(self,engine,hero,policy,pair,enroll,every,movement):
        super().__init__(engine,hero,"ordinary")
        self.engine,self.policy=engine,policy
        self.pair,self.enroll,self.every=pair,enroll,every
        self.windows=[]
        self.first=None
        self.counter_sources={}
        self.native_select=kernel.select_basic_attack_variant
        self.native_preview=variants.preview_basic_attack_variant
        self.native_parry=parry_runtime.preview_parry_decision
        self.witness=StrikeObserver(engine,"ordinary")
        self.movement=[]
        if movement:
            for name in ("_move_for_search_if_needed","_force_engagement_approach","_move_for_positioning"):
                self.watch_move(name)

    def watch_move(self,name):
        native=getattr(self.engine,name)
        def wrapper(*,context,combatant,**kw):
            if ident(combatant)!=self.cid:
                return native(context=context,combatant=combatant,**kw)
            target=next(b for b in context.combatants_by_id.values() if b is not combatant)
            pre=_position(self.engine,context,combatant,target)
            index=len(context.events)
            result=native(context=context,combatant=combatant,**kw)
            post=_position(self.engine,context,combatant,target)
            self.movement.append(dict(tick=context.current_tick,method=name,pre=pre,post=post,
                first_seq=index,end_exclusive=len(context.events),
                reason=getattr(kw.get("options"),"reason_if_no_legal_action",None)))
            return result
        setattr(self.engine,name,wrapper)

    def observe_event(self, **kw):
        e=super().observe_event(**kw)
        if _name(e)=="ATTACK_START" and e.payload.get("attack_type")=="counter":
            self.counter_sources[e.seq]=self.context.combatants_by_id[e.actor_combatant_id].attack_start_seq
        return e

    def parry(self,*,context,actor,source,injury_enabled=True):
        data=self.native_parry(context=context,actor=actor,source=source,injury_enabled=injury_enabled)
        if data and injury_enabled:
            seq=data["attack_seq"]
            key=hashlib.sha256(f"{context.seed_fingerprint}|{ident(actor)}|{seq}|parry".encode()).hexdigest()
            why=data["parry_rejected_reason"]
            self.draws.append([context.current_tick,ident(actor),seq,key,
                why in (None,"tactical_preference","wait_for_window"),data["parry_roll"],
                data["parry_timing_roll"],why,data["selected"],data["parry_willingness"]])
        return data

    def select(self,*,context,attacker,target):
        args=dict(context=context,attacker=attacker,target=target)
        if ident(attacker)!=self.cid or self.witness.in_recovery:
            return self.native_select(**args)
        # Only the production selector called by _resolve_basic_attack, not
        # the tactical AI or a preview used in a recovery-response decision.
        with patch.object(variants,"preview_basic_attack_variant",self.preview):
            return self.native_select(**args)

    def preview(self,*,context,attacker,target,injury_enabled=True):
        native=self.native_preview(context=context,attacker=attacker,target=target,injury_enabled=injury_enabled)
        if not injury_enabled:return native  # native shadow comparison, not another offer
        a,b,t=attacker,target,context.current_tick
        own,opponent=ident(a),ident(b)
        pool=list(variants._variant_pool(a))
        previous=str(a.last_basic_attack_variant or "")
        slots=_slots(pool,previous)
        legal=list(dict.fromkeys(v for v in pool if v in COST and sta.can_spend_stamina(a,COST[v])))
        planner=self.witness.decided.get(own)
        reach=effect_runtime.current_basic_attack_range_cm(a)
        distance=self.engine._distance_cm(a,b)
        conditions=dict(
            planner=bool(planner and planner[:4]==[t,own,opponent,"eligible_pending"]),
            ready=bool(t>=a.next_basic_attack_tick and effect_runtime.can_basic_attack(a,t)
                       and a.current_cast_skill_id is None and not a.is_downed and a.hp>0 and b.hp>0),
            clear=not (a.guard_active or a.parry_target_id is not None or t<a.dodge_until_tick),
            visible=opponent in context.perception_runtime.seen_this_tick(a,t),
            line=self.engine._basic_attack_line_clear(context,a,b),range=distance<=reach,
            injured=bool(a.injuries),forced=bool(a.forced_reengage_until_tick>t or is_warden_r2(a.snapshot)))
        gate=_gate(pool,slots,legal,native.variant,self.pair,conditions)
        eligible=gate is None
        applied=eligible and (self.every or (self.first is None and t<=self.enroll))
        view=dict(sta=a.stamina,cap=sta.stamina_max(a))
        request,refusal=_request(self.policy,view,native.variant,self.pair) if applied else (None,None)
        selected=native
        if request and request!=native.variant:
            if request in legal and request in slots and sta.can_spend_stamina(a,COST[request]):
                selected=variants.BasicAttackVariant(request,variants._ANIMATION_HINT_BY_VARIANT[request])
            else:
                refusal="late_unavailable"
        # Internal receipt only. No callback receives the original index or the key.
        key,index=_key(context,a,b,previous,pool)
        if pool and not conditions["injured"]:assert native.variant==slots[index]
        w=dict(tick=t,own=own,target=opponent,previous=previous,deadline=a.next_basic_attack_tick,
            prefix_length=len(context.events),state=_state(context),rng=_rng(context),
            pool=pool,slots=slots,legal=legal,index=index,key_hash=key,native=native.variant,
            repeat_input=pool[index] if pool else None,gate=gate,conditions=conditions,eligible=eligible,
            applied=applied,request=request,selected=selected.variant,refusal=refusal,
            view=view,sta=view["sta"],cap=view["cap"],distance=distance,reach=reach,
            order=a.snapshot.order_primary_action,stance=a.snapshot.order_stance,role=a.snapshot.primary_role,
            initiative=a.snapshot.initiative,initiative_until=a.initiative_until_tick,
            phase=a.attack_phase,recovery=a.attack_recovery_until_tick,posture=a.posture_current,
            guard=a.guard_active,parry=a.parry_target_id,dodge=a.dodge_until_tick,
            forced_until=a.forced_reengage_until_tick,injuries=dict(a.injuries))
        self.windows.append(w)
        if applied and self.first is None:self.first=w
        return selected


@contextmanager
def _observer(trace):
    with patch.object(kernel,"select_basic_attack_variant",trace.select), \
         patch.object(kernel,"choose_chain",trace.chain), \
         patch.object(parry_runtime,"preview_parry_decision",trace.parry):
        yield


def _prefixes(windows,events):
    # Canonical sibling-list prefix hashing in one pass, also on long paths.
    h=hashlib.sha256(b"[")
    cursor=0
    for w in windows:
        n=w["prefix_length"]
        assert cursor<=n<=len(events)
        while cursor<n:
            if cursor:h.update(b",")
            h.update(json.dumps(events[cursor].model_dump(mode="json"),sort_keys=True,ensure_ascii=False,
                                allow_nan=False,separators=(",",":")).encode())
            cursor+=1
        tail=h.copy()
        tail.update(b"]")
        w["prefix"]=tail.hexdigest()


def _bind(windows,attacks,proposals):
    linked=set()
    for w in windows:
        rows=[p for p in proposals if p[:3]==[w["tick"],w["own"],w["target"]]
              and p[3] in ("ordinary","insufficient_sta","not_committed") and p[10]==w["selected"]]
        p,=rows
        w.update(authorization=p[3],realized=None,start_seq=None,charge_seq=None,cost=0)
        if p[12] is None:
            w["refusal"]=p[3]
            continue
        a,=[a for a in attacks if a[0]==p[12]]
        assert a[0] not in linked and a[15]=="ordinary" and a[5]==w["selected"]
        linked.add(a[0])
        assert a[2]==w["tick"]+defense_config.ATTACK_STARTUP_TICKS[a[5]]
        w.update(realized=a[5],start_seq=a[0],charge_seq=a[21],cost=a[14])
    return linked


def _export(initial,sim,probe,full,fingerprint,limit):
    result=project(initial,sim,probe,probe.witness,full)
    events=sim.events
    _prefixes(probe.windows,events)
    linked=_bind(probe.windows,result["attacks"],result["proposals"])
    assert linked=={a[0] for a in result["attacks"] if a[3]==probe.cid and a[15]=="ordinary"}
    zones,timing=[],[]
    for row,att in zip(probe.witness.rows,result["attacks"],strict=True):
        seq,src,dst=row["seq"],row["actor"],row["target"]
        p=events[seq].payload
        timing.append([seq,row["previous"],p.get("recovery_until_tick"),
            row["tick"]+p["effective_attack_interval_ticks"] if "effective_attack_interval_ticks" in p else None,
            row["release"],row["release_reason"]])
        if row["terminal_seq"] is None:continue
        end=events[row["terminal_seq"]]
        t,payload=end.tick,end.payload
        if row["kind"]=="counter" and row.get("hit_roll") is not None:
            key=f"{initial.seed_fingerprint}|{initial.battle_uuid}|{t}|{src}|{dst}|basic|counter||hit"
            raw=hashlib.sha256(key.encode()).digest()
            assert round(int.from_bytes(raw[:8],"big")/2**64,12)==row["hit_roll"]
            att[9]=raw.hex()
        if payload.get("hit_zone_roll") is not None:
            source_seq=probe.counter_sources.get(seq,seq)
            key=f"{initial.seed_fingerprint}|{initial.battle_uuid}|{t}|{src}|{dst}|{source_seq}|{row['variant']}|hit_location"
            raw=hashlib.sha256(key.encode()).digest()
            roll=int.from_bytes(raw[:8],"big")/2**64
            assert abs(roll-payload["hit_zone_roll"])<1e-10
            zones.append([seq,t,src,dst,row["variant"],raw.hex(),roll,payload.get("hit_zone"),
                          payload.get("hit_side_digest")])
    result.pop("frames")
    result.pop("clipping")
    result.update(input=fingerprint,own=probe.cid,execution_horizon=limit,pair=list(probe.pair),
        every=probe.every,enroll=probe.enroll,actions_covered=len(linked),windows=probe.windows,
        focal=probe.first,movement=probe.movement,chains=probe.chains,
        cadence=[list(x) for x in probe.cadence],action_timing=timing,zones=zones,
        counter_sources={str(k):v for k,v in probe.counter_sources.items()},
        displaced=sum(bool(w["applied"] and w["start_seq"] is not None and
                     (w["guard"] or w["parry"] is not None or w["tick"]<w["dodge"])) for w in probe.windows),
        stalls=int(full and sim.end_reason in ("timeout","time_limit","max_ticks","technical_failure")),
        false_reactions=result["ledger"]["false_reactions"],unknown=result["ledger"]["unknown"])
    if sim.end_reason=="time_limit":
        result["win"]=None
        assert sim.total_ticks==limit
    assert all(w["eligible"] and (probe.every or w["tick"]<=probe.enroll)
               for w in probe.windows if w["applied"])
    assert probe.every or sum(w["applied"] for w in probe.windows)<=1
    return result


def play(initial,own,ticks,policy="N",*,pair=PAIR,enroll=47,every=False,movement=False):
    """Exactly one execution per externally metered call. No fitting or I/O."""
    assert initial.mode=="one_v_one" and initial.combat_profile is None and len(initial.participants)==2
    hero,=[a for a in initial.participants if a.combatant_id==own]
    assert not any(a.skills for a in initial.participants)
    pair=tuple(pair)
    if len(set(pair))!=2 or len(pair)!=2 or not set(pair)<=COST.keys()-{"tired_light"}:
        raise ValueError("unsupported pair")
    limit=1200 if ticks is None else ticks
    assert type(limit) is int and 0<limit<=1200
    engine=kernel.CombatV2SimulationKernel(max_ticks=limit)
    fingerprint=digest(initial.model_dump(mode="json"))
    if policy in ("plain","bare"):
        result=_control(engine,initial,policy=="bare")
    else:
        probe=_Ordinary(engine,hero,policy,pair,enroll,every,movement)
        with _observer(probe):
            sim=engine.run_battle(initial)
        result=_export(initial,sim,probe,limit==1200,fingerprint,limit)
    assert fingerprint==digest(initial.model_dump(mode="json"))
    return result
