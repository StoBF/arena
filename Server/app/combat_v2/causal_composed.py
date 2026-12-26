"""Independent, bounded proof for real axis-aligned melee engagement.

This extends the U first-contact branch only. It proves the actual kernel
forced-approach branch (not an invented decide_movement call), including its
cardinal A* path, selection, resource transitions and startup/commit join.
General tactical movement, effects, injuries, defense and team composition
remain outside this domain. No gameplay function is called by these oracles.
"""
from fractions import Fraction
from hashlib import sha256
from math import isqrt

from app.services.combat_v2.causal_scope import ALLOWED_OPERATIONS, REQUIRED
from app.services.combat_v2.precision_numeric import PrecisionError, checksum

DOMAIN = "first_axis_approach_basic_contact_v1"
FORCE = "simulation_kernel.CombatV2SimulationKernel._force_engagement_approach"
PATH = "arena.pathfinding_runtime.ArenaPathfinder.find_path"
EXTRA = frozenset({PATH})
REQUIRED_MOVING = REQUIRED | {FORCE, PATH, "targeting_runtime.score_enemy_target",
    "stamina_runtime.can_spend_movement_stamina_with_attack_reserve", "effect_runtime.can_move"}


def number(value):
    if type(value) is int:
        return Fraction(value)
    if isinstance(value, dict) and set(value) == {"integer"}:
        return Fraction(int(value["integer"]))
    if isinstance(value, dict) and set(value) == {"number_kind", "numerator", "denominator"}:
        return Fraction(int(value["numerator"]), int(value["denominator"]))
    raise PrecisionError("INVALID_CAUSAL_COMPOSITION", "untyped exact operand")


def require(condition, detail):
    if not condition:
        raise PrecisionError("INVALID_CAUSAL_COMPOSITION", detail)


def rounded_distance(a, b):
    square = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
    low = isqrt(square)
    return low + (4 * square > (2 * low + 1) ** 2)


def _position(state):
    return state["position_x_cm"], state["position_z_cm"]


def _role(raw):
    role = str(raw or "").strip().lower()
    return next((name for name, aliases in (
        ("vanguard", {"vanguard", "tank", "guardian"}),
        ("striker", {"striker", "dps", "assassin"}),
        ("controller", {"controller", "control"}),
        ("support", {"support", "healer", "transfer"})) if role in aliases), "other")


def _contains(shape, point):
    x, z = point
    if shape["shape"] == "rect":
        return shape["min_x"] <= x <= shape["max_x"] and shape["min_z"] <= z <= shape["max_z"]
    if shape["shape"] == "circle":
        return (x-shape["center_x"])**2 + (z-shape["center_z"])**2 <= shape["radius"]**2
    raise PrecisionError("UNSUPPORTED_CAUSAL_COMPOSITION", "shape outside axis proof")


def _axis_clear(arena, start, end):
    if start[0] != end[0] and start[1] != end[1]:
        return False
    bounds = arena["bounds"]
    if any(not bounds["min_x"] <= p[0] <= bounds["max_x"] or not bounds["min_z"] <= p[1] <= bounds["max_z"] for p in (start,end)):
        return False
    lo_x, hi_x = sorted((start[0], end[0]))
    lo_z, hi_z = sorted((start[1], end[1]))
    for shape in arena["obstacles"]:
        if shape["shape"] == "rect":
            if max(lo_x,shape["min_x"]) <= min(hi_x,shape["max_x"]) and max(lo_z,shape["min_z"]) <= min(hi_z,shape["max_z"]):
                return False
        elif shape["shape"] == "circle":
            point = (max(lo_x,min(hi_x,shape["center_x"])), max(lo_z,min(hi_z,shape["center_z"])))
            if _contains(shape,point):
                return False
        else:
            return False
    return True


def cardinal_path_oracle(arena, inputs):
    """Prove the unique straight cardinal optimum, without running production A*.

    All source costs are >= their unit cost; each selected step costs exactly
    100. Any non-straight detour costs strictly more. This proves both minimum
    cost and tie independence for this restricted path, including round-even
    world-to-cell coordinates. General diagonal/detour paths are unsupported.
    """
    bounds = arena["bounds"]
    size = 100  # ArenaRuntime constructs the default, source-pinned pathfinder.
    width = (bounds["max_x"]-bounds["min_x"])//size
    depth = (bounds["max_z"]-bounds["min_z"])//size
    def cell(point):
        return (max(0,min(width,round(Fraction(point["x"]-bounds["min_x"],size)))),
                max(0,min(depth,round(Fraction(point["z"]-bounds["min_z"],size)))))
    start, end = cell(inputs["start"]), cell(inputs["goal"])
    if start[0] != end[0] and start[1] != end[1]:
        return None
    for zone in arena["terrain_zones"] + arena["water_zones"]:
        if number(zone["movement_cost_multiplier"]) < 1:
            return None
    options = inputs["options"]
    if options is not None and (options["hazard_cost_weight"] < 0 or options["max_nearest_goal_search_radius_cells"] != 6):
        return None
    count = abs(end[0]-start[0])+abs(end[1]-start[1])
    dx = (end[0]>start[0])-(end[0]<start[0])
    dz = (end[1]>start[1])-(end[1]<start[1])
    waypoints=[]
    for index in range(count+1):
        cx,cz=start[0]+index*dx,start[1]+index*dz
        point=(bounds["min_x"]+size*cx,bounds["min_z"]+size*cz)
        if not _axis_clear(arena,point,point):
            return None
        if any(_contains(z,point) for z in arena["hazard_zones"]+arena["water_zones"]):
            return None
        if any(_contains(z,point) and number(z["movement_cost_multiplier"]) != 1 for z in arena["terrain_zones"]):
            return None
        if waypoints:
            prior=waypoints[-1]["position_cm"]
            if not _axis_clear(arena,(prior["x"],prior["z"]),point):
                return None
        waypoints.append(dict(index=index,position_cm=dict(x=point[0],z=point[1]),grid_cell=dict(x=cx,z=cz)))
    return dict(found=True,waypoints=waypoints,total_cost=count*100,start_cell=dict(x=start[0],z=start[1]),
                goal_cell=dict(x=end[0],z=end[1]),fallback_used=False,failure_reason=None)


def target_score_oracle(snapshot, target_snapshot, actor, target, preferred_id, purpose):
    """No-directive/no-threat first-contact branch of the bounded scoring sum."""
    role, target_role = _role(snapshot["primary_role"]), _role(target_snapshot["primary_role"])
    distance=rounded_distance(_position(actor),_position(target))
    missing=max(0,target_snapshot["max_hp"]-target["hp"])
    vulnerability=min(160,2*(missing*100//max(1,target_snapshot["max_hp"])))
    vulnerability += 80 if role=="striker" and target_role in {"support","controller"} else 50 if role=="controller" and target_role in {"support","striker"} else 0
    biases={"vanguard":max(0,120-distance//3),"striker":max(0,60-distance//6),
            "controller":80 if purpose=="control" else 40,"support":max(0,40-distance//8),"other":0}
    row=dict(target_id=target_snapshot["combatant_id"],directive_priority=0,directive_control=0,
             continuity=120 if preferred_id==target_snapshot["combatant_id"] else 0,
             self_threat=0,protected_ally_threat=0,role_bias=biases[role],vulnerability=vulnerability,
             casting_bonus=0,distance_penalty=min(180,distance//5))
    row["total"]=sum(row[k] for k in ("continuity","role_bias","vulnerability"))-row["distance_penalty"]
    return row


def _variant_pool(snapshot):
    role=str(snapshot["primary_role"] or "").strip().lower()
    if role in {"vanguard","tank","guardian"}:return ["hook","heavy","cross","jab","heavy","hook"]
    if role in {"controller","support"}:return ["jab","cross","jab","hook"]
    if role in {"striker","assassin","duelist","ranger","ranged"}:return ["jab","cross","hook","jab","cross","heavy"]
    return ["jab","cross","hook","jab","heavy"]


def composed_first_contact(index, contact, closure):
    nodes, initial = index.nodes, index.initial
    participants=initial["participants"]
    if (contact["kind"] != "basic" or contact["zone"] is None or len(participants)!=2
        or {p["team_id"] for p in participants}!={"a","b"} or any(p["skills"] for p in participants)):
        return None
    if not index.contact_ids or nodes[index.contact_ids[0]]["payload"]["contact"]["seq"] != contact["seq"]:
        return None
    preclamp_ref=nodes[index.contact_ids[0]]["payload"]["preclamp"]
    roster={p["combatant_id"]:p for p in participants}
    if any(p.get("team_directive") or p.get("order_primary_target") for p in participants):
        return None
    if any(not 0 < p["max_hp"] <= 2**53-1 or not 0 < p["stamina_base"] <= 2**53-1 for p in participants):
        return None
    start={p["combatant_id"]:(p["spawn_x_cm"],p["spawn_z_cm"]) for p in participants}
    a,b=list(start.values())
    if a==b or (a[0]!=b[0] and a[1]!=b[1]):
        return None
    prefix_calls=index.calls_through(closure)
    called={index.operation_at(r) for r in prefix_calls}
    if not REQUIRED_MOVING <= called or not called <= ALLOWED_OPERATIONS | EXTRA:
        return None
    # A constructed startup or a different kernel never obtains this proof.
    if nodes[0]["payload"]["entrypoint"]!="app.services.combat_v2.simulation_kernel.CombatV2SimulationKernel":
        return None
    # This domain starts with an already perceived sole enemy. Earlier search
    # decisions are legitimate gameplay, but their ancestry is not proved here.
    # Applicability depends on the recorded input state, never on a reported
    # decision result: a missing/wrong result inside the domain remains invalid.
    for ref in prefix_calls:
        field={"decision_runtime.decide_combat_action":"caster",
               "targeting_runtime.select_best_enemy_target":"actor"}.get(index.operation_at(ref))
        returned=index.returns.get(ref)
        if field is None or returned is None or returned>closure:
            continue
        actor_ref=index.payload_field(ref,"inputs",field)
        enemy=next(cid for cid in roster if cid!=actor_ref["actor"])
        if index.state_at(actor_ref["revision"])["visible_target_ids"]!=[enemy]:
            return None
    arena=None
    initialized=set()
    for ref in range(closure+1):
        kind=index.kind_at(ref)
        if kind not in ("blob","state"):
            continue
        node=nodes[ref]
        if kind=="blob":
            value=node["payload"]["value"]
            if isinstance(value,dict) and {"bounds","obstacles","terrain_zones","arena_id"} <= value.keys():
                if arena is not None and arena!=value:return None
                arena=value
        if kind=="state" and node["id"]<=preclamp_ref:
            d=node["payload"]["changes"]
            cid=node["payload"]["actor"]
            if cid not in initialized:
                snapshot=roster[cid]
                require(node["payload"]["previous"] is None and _position(d)==start[cid]
                    and d["hp"]==snapshot["starting_hp"] and number(d["stamina"])==snapshot["starting_stamina"],"frozen actor initialization")
                initialized.add(cid)
            if (d.get("active_effects",[]) or d.get("injuries",{}) or d.get("control_state","none")!="none"
                or d.get("guard_active",False) or d.get("is_downed",False) or d.get("dodge_until_tick",0)
                or d.get("parry_active_until_tick",0) or d.get("current_cast_skill_id") is not None
                or d.get("chain_depth",1)>1 or d.get("is_backpedaling",False) or d.get("retreat_mode_active",False)
                or d.get("counter_window_active",False) or d.get("punish_commit") or d.get("threat_from_combatant_id",{})):
                return None
            if any(abs(d.get(k,0))>2**26 for k in ("position_x_cm","position_z_cm")):
                return None
    if arena is None or arena["arena_id"]!=initial["arena_id"] or arena["checksum"]!=initial["arena_checksum"]:
        return None
    if any(z["shape"] not in ("rect","circle") for key in ("obstacles","terrain_zones","water_zones","hazard_zones") for z in arena[key]):
        return None
    checked, movement_calls, path_calls = [], [], []
    def actor(ref):return index.state_at(ref["revision"])
    def snap(ref):return roster[ref["actor"]]
    for ref in prefix_calls:
        node=nodes[ref];op=node["operation"];args=node["payload"]["inputs"];tick=node["tick"]
        returned=index.returns.get(ref)
        if returned is None or returned>closure:
            continue
        out=index.output(ref)
        if op in ("effect_runtime.expire_due_effects","periodic_runtime.resolve_due_periodic_ticks","projectile_runtime.resolve_due_projectiles","hazard_runtime.resolve_hazard_ticks"):
            require(out==[],"nonempty scheduler")
        elif op=="decision_runtime.select_best_skill_action":require(out is None,"skill choice")
        elif op=="decision_runtime.decide_combat_action":
            cid=args["caster"]["actor"];enemy=next(c for c in roster if c!=cid)
            require(out==dict(enemy_target_id=enemy,skill_action=None),"actual autonomous basic choice")
        elif op=="targeting_runtime.select_best_enemy_target":
            current=actor(args["actor"]);cid=args["actor"]["actor"];enemy=next(c for c in roster if c!=cid)
            require(out is not None and out["actor"]==enemy and current["visible_target_ids"]==[enemy],"visible sole enemy selection")
        elif op=="targeting_runtime.score_enemy_target":
            preferred=args["preferred_target"]
            expected=target_score_oracle(snap(args["actor"]),snap(args["target"]),actor(args["actor"]),actor(args["target"]),preferred["actor"] if preferred else None,args["purpose"])
            require(out==expected,"target score exact sum")
        elif op in ("effect_runtime.can_basic_attack","effect_runtime.can_move"):
            state=actor(args["combatant"]);at=args["current_tick"]
            unlocked=not state["is_downed"] and at>=state["knockdown_recovery_until_tick"] and at>=state["hit_stagger_until_tick"]
            expected=unlocked if op.endswith("can_move") else unlocked and state["pending_basic_attack"] is None and state["parry_target_id"] is None and at>=state["parry_recovery_until_tick"] and at>=state["attack_recovery_until_tick"]
            require(out is expected,"action eligibility")
        elif op in ("stamina_runtime.can_spend_stamina","stamina_runtime.can_spend_movement_stamina_with_attack_reserve"):
            state=actor(args["combatant"]);cost=max(0,number(args["amount"]))
            expected=number(state["stamina"])>=cost
            if op.endswith("with_attack_reserve"):expected=not cost or number(state["stamina"])-cost>=min(6,snap(args["combatant"])["stamina_base"])
            require(out is bool(expected),"stamina eligibility")
        elif op in ("stamina_runtime.spend_stamina","stamina_runtime.restore_stamina"):
            state=actor(args["combatant"]);before=number(state["stamina"]);amount=max(0,number(args["amount"]));maximum=snap(args["combatant"])["stamina_base"]
            after=min(maximum,before+amount) if op.endswith("restore_stamina") else max(0,before-amount)
            if after==before:require(out is None,"empty resource transition")
            else:
                require(out is not None and number(out["before"])==before and number(out["after"])==after and number(out["amount"])==abs(after-before) and out["reason"]==args["reason"],"resource arithmetic")
        elif op in ("attack_variant_runtime._deterministic_index","attack_variant_runtime.select_basic_attack_variant"):
            state=actor(args["attacker"]);snapshot=snap(args["attacker"])
            if number(state["stamina"])/snapshot["stamina_base"]<Fraction(3,5):return None
            pool=_variant_pool(snapshot)
            parts=(initial["seed_fingerprint"],initial["battle_uuid"],str(tick),args["attacker"]["actor"],args["target"]["actor"],str(state["next_basic_attack_tick"]),str(state["last_basic_attack_variant"] or ""))
            size=args.get("pool_size",len(pool));choice=int.from_bytes(sha256("|".join(parts).encode()).digest()[:8],"big")%size if size>1 else 0
            if op.endswith("_deterministic_index"):require(out==choice,"variant RNG")
            else:
                variant=pool[choice]
                if variant==state["last_basic_attack_variant"]:variant=pool[(choice+1)%len(pool)]
                require(out==dict(variant=variant,animation_hint="basic_"+variant),"variant selection")
        elif op==PATH:
            expected=cardinal_path_oracle(arena,args)
            if expected is None:return None
            require(out==expected,"straight path optimality/rounding")
            path_calls.append(ref)
        elif op==FORCE:
            source=actor(args["combatant"]);target=actor(args["target"]);snapshot=snap(args["combatant"])
            old,other=_position(source),_position(target)
            if not _axis_clear(arena,old,other) or source["hp"]!=snapshot["max_hp"]:return None
            distance=rounded_distance(old,other)
            vision=max(400,min(1800,600+(snapshot["vision_base"]+snapshot["equipment_bonus"].get("vision",0))*35+(snapshot["agility_base"]+snapshot["equipment_bonus"].get("agility",0))*5))
            if distance>vision:return None
            options=args["options"]
            expected_options=dict(legal_basic_attack=False,legal_skill_ids=[],legal_projectile_skill_ids=[],best_ready_range_cm=0,
                nearest_required_range_cm=snapshot["basic_attack_range_cm"],has_any_ready_ranged_action=False,has_any_ready_melee_action=False,
                reason_if_no_legal_action="target_outside_melee_range_no_ranged_action",distance_to_target_cm=distance,
                basic_attack_range_cm=snapshot["basic_attack_range_cm"],melee_engage_distance_cm=110,preferred_range_cm=snapshot["preferred_range_cm"])
            require(options==expected_options and distance>snapshot["basic_attack_range_cm"],"forced approach branch")
            required_range=min(110,max(0,options["nearest_required_range_cm"]-20))
            desired=(other[0]-round(Fraction((other[0]-old[0])*required_range,distance)),other[1]-round(Fraction((other[1]-old[1])*required_range,distance)))
            children=[r for r in index.calls_between(ref,returned) if index.operation_at(r)==PATH]
            require(len(children)==1,"one actual navigation path")
            path_args=nodes[children[0]]["payload"]["inputs"]
            require(path_args["goal"]==dict(x=desired[0],z=desired[1]) and path_args["start"]==dict(x=old[0],z=old[1]),"path inputs bound to movement")
            path=index.output(children[0]);point=path["waypoints"][1]["position_cm"] if len(path["waypoints"])>1 else dict(x=desired[0],z=desired[1])
            end=(point["x"],point["z"]);length=rounded_distance(old,end);speed=snapshot["move_speed_cm_per_tick"]
            step=min(length,speed);expected=(old[0]+((end[0]>old[0])-(end[0]<old[0]))*step,old[1]+((end[1]>old[1])-(end[1]<old[1]))*step)
            if old[0]!=end[0] and old[1]!=end[1]:return None
            require(_axis_clear(arena,old,expected),"legal movement segment")
            after_ref=index.payload_field(returned,"arguments_after","combatant")
            after=actor(after_ref)
            require(_position(after)==expected and (after["desired_x_cm"],after["desired_z_cm"])==desired,"exact movement application")
            require(number(after["stamina"])==number(source["stamina"])-((step+99)//100),"movement stamina cost")
            movement_calls.append(ref)
        elif op=="parry_runtime.try_resolve_parry":require(out is False,"no parry branch")
        elif op=="simulation_kernel.CombatV2SimulationKernel._resolve_basic_attack":
            if args["schedule_startup"] is not True or args["chain_variant"] is not None:return None
            from app.services.combat_v2.defense_config import ATTACK_STARTUP_TICKS, ATTACK_ACTIVE_TICKS, ATTACK_RECOVERY_TICKS
            after_ref=index.payload_field(returned,"arguments_after","attacker")
            after=actor(after_ref);pending=after["pending_basic_attack"]
            if pending is None:return None
            variant=pending["attack_variant"];startup=ATTACK_STARTUP_TICKS[variant];recovery=ATTACK_RECOVERY_TICKS[variant]
            interval=max(1,snap(args["attacker"])["basic_attack_interval_ticks"],startup+ATTACK_ACTIVE_TICKS+recovery)
            require(after["attack_started_tick"]==tick and after["attack_active_tick"]==tick+startup
                and after["attack_recovery_until_tick"]==tick+startup+ATTACK_ACTIVE_TICKS+recovery
                and after["next_basic_attack_tick"]==tick+interval and pending["target_id"]==args["target"]["actor"]
                and pending["attack_interval"]==interval,"exact startup and recovery deadlines")
        elif op in ("recovery_runtime.evaluate_punish","tactical_ai.evaluate_punish"):
            state=actor(args["actor"]);target=actor(args["target"]);snapshot=snap(args["actor"])
            remaining=max(0,target["attack_recovery_until_tick"]-tick) if target["attack_phase"]=="recovery" else 0
            key=f'{args["target"]["actor"]}:{target["attack_started_tick"]}:{target["attack_recovery_until_tick"]}'
            first_seen=state["recovery_observed"].get(key)
            agility=number(snapshot["agility_base"])+number(snapshot["equipment_bonus"].get("agility",0))+number(snapshot["perk_bonus"].get("agility",0))
            delay=max(1,min(3,3-int(agility+snapshot["vision_base"])//20))
            if target["chain_window_until_tick"]>tick:return None
            reason=("target_not_recovering" if not remaining or target["hp"]<=0 else
                "not_observed" if args["target"]["actor"] not in state["visible_target_ids"] or first_seen is None else
                "reaction_delay" if tick<first_seen+delay else
                "actor_committed" if state["pending_basic_attack"] is not None or tick<state["attack_recovery_until_tick"] else None)
            if reason is None:return None
            require(out["punish_rejected_reason"]==reason and out["punish_window_available"] is False
                and out["chosen_action"]=="normal_attack" and out["reaction_delay_ticks"]==delay
                and out["observed_since_tick"]==first_seen and out["target_recovery_ticks_remaining"]==remaining,"early recovery control dependency")
        elif op=="chain_runtime.preview_chain":
            if out["chain_window_available"] or out["chain_candidates"] or out["chain_selected_variant"] is not None:return None
        checked.append(ref)
    if not movement_calls:return None
    # The capture must be inside a real delayed melee commit in hard range.
    join=nodes[index.contact_ids[0]];pre=nodes[join["payload"]["preclamp"]]
    source=actor(pre["payload"]["actors"]["source"]);target=actor(pre["payload"]["actors"]["target"])
    if not _axis_clear(arena,_position(source),_position(target)):return None
    require(rounded_distance(_position(source),_position(target))<=roster[contact["source"]]["basic_attack_range_cm"],"commit range")
    require(source["attack_phase"]=="active" and source["attack_active_tick"]<=contact["tick"] and source["pending_basic_attack"]["target_id"]==contact["target"],"startup temporal delivery")
    require(contact["prior_zone_trauma_micro"]=="0" and int(contact["pre_hp"])==roster[contact["target"]]["max_hp"],"first contact exact prior state")
    body=dict(domain=DOMAIN,source_contract="U_local_melee_plus_independent_axis_engagement_v1",
              producer_nodes=checked,movement_nodes=movement_calls,path_nodes=path_calls,
              qualified_operations=sorted(called),movement="ACTUAL_AXIS_ENGAGEMENT_VERIFIED",navigation="CARDINAL_OPTIMUM_PROVEN",
              effects="VALIDATED_EMPTY_HISTORY",control="VALIDATED_NONE_HISTORY",defense="VALIDATED_INACTIVE_HISTORY",
              general_tactical_navigation="UNSUPPORTED",whole_combat_proven=False)
    return {**body,"checksum":checksum(body)}
