"""SHADOW ONLY: authored traversal candidate, not enabled in production.

Ground collision remains authoritative outside a traversal. During the action,
XZ sweeps are checked against every solid and actor; only the declared low
rectangle is passable when the complete parabolic arc clears its height.
"""
from fractions import Fraction
from functools import lru_cache
from math import isqrt
from app.services.combat_v2.footprint_navigation import _hit, _sweeps_overlap
from app.services.combat_v2.qualified_geometry import point_segment_distance_sq
from app.services.combat_v2.traversal_preflight import _interval, _tag_value, validate_link_geometry


def _position(p):
    return (int(p["x"]), int(p["z"]))


def _point(p):
    return {"x": int(p[0]), "z": int(p[1])}


def _link(arena, identifier):
    return next((x for x in arena.arena_definition.jumpable_barriers if x.id == identifier), None)


def _geometry_reason(arena, link, radius, reverse):
    cache = getattr(arena, "_traversal_link_cache", None)
    if cache is None:
        cache = {}
        arena._traversal_link_cache = cache
    key = (link.id, int(radius), bool(reverse))
    if key not in cache:
        cache[key] = validate_link_geometry(arena, link, int(radius), reverse=reverse)
    return cache[key]


def _obstacle_and_height(arena, link_id):
    link = _link(arena, link_id)
    if link is None:
        raise ValueError("Unknown active traversal link")
    target = _tag_value(link.tags, "obstacle.")
    height = int(_tag_value(link.tags, "jump.height_cm."))
    arc = int(_tag_value(link.tags, "jump.arc_height_cm."))
    return target, height, arc


def _arc(arc, tick_fraction):
    return 4 * arc * tick_fraction * (1 - tick_fraction)


def static_sweep_reason(arena, actor, start, end, link_id, t0, t1):
    radius = int(actor.snapshot.occupancy_radius_cm)
    a, b = _position(start), _position(end)
    bounds = arena.get_bounds()
    for x,z in (a,b):
        if not (bounds.min_x + radius <= x <= bounds.max_x - radius and bounds.min_z + radius <= z <= bounds.max_z - radius):
            return "arena_bounds"
    target_id, height, arc = _obstacle_and_height(arena, link_id)
    for shape in sorted(arena.arena_definition.obstacles, key=lambda o: o.id):
        if "blocking" not in shape.tags or not _hit(a,b,shape,radius):
            continue
        if shape.id != target_id or shape.shape != "rect":
            return shape.id
        bounds = shape.bounding_box()
        expanded=(bounds[0]-radius,bounds[1]+radius,bounds[2]-radius,bounds[3]+radius)
        interval=_interval(a,b,expanded)
        if interval is None:
            return shape.id
        times=[t0+(t1-t0)*v for v in interval]
        if min(_arc(arc,t) for t in times) < height:
            return shape.id
    return None


@lru_cache(maxsize=256)
def _remaining_segments_cached(x,z,lx,lz,progress,duration):
    a=(x,z);segments=[]
    for n in range(progress,duration):
        remaining=duration-n
        b=(round(Fraction(a[0]*(remaining-1)+lx,remaining)),
           round(Fraction(a[1]*(remaining-1)+lz,remaining)))
        segments.append((a,b));a=b
    return tuple(segments)


def remaining_segments(position, state):
    """Exact cached future integer segments, including every tick's rounding."""
    return _remaining_segments_cached(int(position[0]),int(position[1]),
        int(state["landing"]["x"]),int(state["landing"]["z"]),
        int(state["progress"]),int(state["duration_ticks"]))


def occupancy_reason(context, actor, start, end, *, reserve_future=False):
    a,b=_position(start),_position(end)
    radius=int(actor.snapshot.occupancy_radius_cm)
    for identifier in sorted(context.combatants_by_id):
        other=context.combatants_by_id[identifier]
        if identifier == actor.snapshot.combatant_id or other.hp <= 0:
            continue
        r=radius+int(other.snapshot.occupancy_radius_cm)+(2 if reserve_future else 0)
        ox,oz=int(other.position_x_cm),int(other.position_z_cm)
        if point_segment_distance_sq(ox,oz,a,b)<r*r:
            return "combatant_occupied"
        other_jump=getattr(other,"active_traversal",None)
        if other_jump and other_jump.get("status") in ("airborne","interrupted"):
            for c,d in remaining_segments((ox,oz),other_jump):
                if _sweeps_overlap(a,b,c,d,r):
                    return "traversal_reserved"
    return None


def reason(context,actor,start,end,link_id,t0,t1):
    return static_sweep_reason(context.arena_runtime,actor,start,end,link_id,t0,t1) or occupancy_reason(context,actor,start,end)


def future_trajectory_reason(context,actor,start,landing,link_id,progress,duration):
    # Validate the exact sequence of rounded per-tick endpoints, not merely a
    # continuous line: integer rounding can otherwise create a 1 cm escape.
    a=dict(start)
    for n in range(progress,duration):
        remaining=duration-n
        b={"x":round(Fraction(a["x"]*(remaining-1)+landing["x"],remaining)),
           "z":round(Fraction(a["z"]*(remaining-1)+landing["z"],remaining))}
        why=reason(context,actor,a,b,link_id,Fraction(n,duration),Fraction(n+1,duration))
        if why:return why
        a=b
    return None


def legalize_airborne_impact(context, actor, destination):
    """Apply an immediate knockback as far as both air and landing remain safe."""
    state=actor.active_traversal
    start={"x":int(actor.position_x_cm),"z":int(actor.position_z_cm)}
    n=int(state["progress"]); duration=int(state["duration_ticks"])
    t=Fraction(n,duration); landing=state["landing"]
    dx,dz=int(destination["x"])-start["x"],int(destination["z"])-start["z"]
    # Common case: an entire push and the resulting exact future trajectory
    # are clear. Check once instead of rebuilding all future ticks for every
    # centimetre; the deterministic impact commits as one atomic segment.
    why=reason(context,actor,start,destination,state["link_id"],t,t)
    if why is None:
        why=future_trajectory_reason(context,actor,destination,landing,state["link_id"],n,duration)
    if why is None:
        return int(destination["x"]),int(destination["z"]),None
    # First find the clear prefix of the atomic push. Only then evaluate
    # landing trajectories, from farthest candidate back toward the origin.
    # This avoids rechecking hundreds of future ticks for every centimetre
    # of a push that is ultimately clipped by an actor or wall.
    limiting_why=why
    count=max(abs(dx),abs(dz),1);candidates=[]
    for i in range(1,count+1):
        p={"x":round(Fraction(start["x"]*count+dx*i,count)),"z":round(Fraction(start["z"]*count+dz*i,count))}
        segment_why=reason(context,actor,start,p,state["link_id"],t,t)
        if segment_why is not None:
            limiting_why=segment_why;break
        candidates.append(p)
    for p in reversed(candidates):
        trajectory_why=future_trajectory_reason(context,actor,p,landing,state["link_id"],n,duration)
        if trajectory_why is None:
            return p["x"],p["z"],limiting_why
        limiting_why=trajectory_why
    return start["x"],start["z"],limiting_why


def _is_non_player_actor(actor):
    diagnostics = dict(actor.snapshot.snapshot_diagnostics or {})
    actor_type = diagnostics.get("actor_type")
    return (actor_type not in (None, "player_hero") or bool(diagnostics.get("canonical_boss_code"))
            or str(actor.snapshot.combatant_id).startswith("raid-boss:"))


def can_start(context,actor,link,reverse=False):
    if context.arena_runtime.arena_definition.arena_id != "signal_ring_v1":return "unsupported_map"
    if "arena_traversal_v1" not in context.required_capabilities:return "capability_missing"
    if _is_non_player_actor(actor):return "boss_cannot_jump"
    if _geometry_reason(context.arena_runtime,link,int(actor.snapshot.occupancy_radius_cm),reverse):return "invalid_link_geometry"
    a=(link.x2,link.z2) if reverse else (link.x1,link.z1)
    b=(link.x1,link.z1) if reverse else (link.x2,link.z2)
    start,end=_point(a),_point(b)
    if (actor.position_x_cm,actor.position_z_cm)!=a:return "not_at_entry"
    if actor.hp<=0 or actor.is_downed or actor.control_state in ("root","stun") or actor.hit_stagger_until_tick>context.current_tick:return "action_controlled"
    from app.services.combat_v2.stamina_runtime import can_spend_stamina
    if not can_spend_stamina(actor,link.stamina_cost):return "not_enough_stamina"
    if occupancy_reason(context,actor,start,end,reserve_future=True):return "landing_or_corridor_occupied"
    from app.services.combat_v2.effect_runtime import current_move_speed_cm_per_tick
    speed=max(1,int(current_move_speed_cm_per_tick(actor)))
    distance=isqrt((end["x"]-start["x"])**2+(end["z"]-start["z"])**2)
    duration=max(8,(distance+speed-1)//speed)
    if future_trajectory_reason(context,actor,start,end,link.id,0,duration):return "invalid_rounded_trajectory"
    return None


def _event(context,actor,event_type,payload):
    from app.schemas.combat_v2_events import CombatV2EventType
    context.emitter.emit(tick=context.current_tick,phase=context.current_phase,
        event_type=getattr(CombatV2EventType,event_type),actor=actor,payload=payload,
        importance=90,cinematic_tags=["traversal"])


def start(context,actor,link,reverse=False):
    why=can_start(context,actor,link,reverse)
    if why:return False
    from app.services.combat_v2.stamina_runtime import spend_stamina
    entry={"x":int(actor.position_x_cm),"z":int(actor.position_z_cm)}
    landing=_point((link.x1,link.z1) if reverse else (link.x2,link.z2))
    from app.services.combat_v2.effect_runtime import current_move_speed_cm_per_tick
    speed=max(1,int(current_move_speed_cm_per_tick(actor)))
    distance=isqrt((landing["x"]-entry["x"])**2+(landing["z"]-entry["z"])**2)
    duration=max(8,(distance+speed-1)//speed)
    arc=int(_tag_value(link.tags,"jump.arc_height_cm."))
    state={"traversal_id":f"{actor.snapshot.combatant_id}:{context.current_tick}:{link.id}",
        "link_id":link.id,"from":entry,"landing":landing,"start_tick":int(context.current_tick),
        "landing_tick":int(context.current_tick)+duration,"arc_height_cm":arc,"duration_ticks":duration,
        "progress":0,"status":"airborne","interrupted":False}
    spend_stamina(context=context,combatant=actor,amount=link.stamina_cost,reason="move_traversal")
    actor.active_traversal=state
    _event(context,actor,"TRAVERSAL_START",{k:state[k] for k in ("traversal_id","link_id","from","landing","start_tick","landing_tick","arc_height_cm")})
    return True


def interrupt_traversal(context,actor,reason):
    state=actor.active_traversal
    if not state or state["interrupted"]:return
    state["interrupted"]=True;state["status"]="interrupted"
    _event(context,actor,"TRAVERSAL_INTERRUPTED",{"traversal_id":state["traversal_id"],
        "landing":dict(state["landing"]),"recovery_until_tick":state["landing_tick"]+1,
        "reason":reason,"outcome":"ballistic_landing"})


def interrupt_for_forced_movement(context,actor):
    interrupt_traversal(context,actor,"forced_knockback")


def advance(context,actor):
    state=actor.active_traversal
    if state is None:return False
    tick=int(context.current_tick);n=int(state["progress"]);duration=int(state["duration_ticks"])
    if n >= duration:
        return True  # landing is committed at the start of its authoritative tick
    controlled=actor.is_downed or actor.control_state in ("stun","root") or actor.hit_stagger_until_tick>tick
    if controlled:
        interrupt_traversal(context,actor,"control_or_hit")
    a={"x":int(actor.position_x_cm),"z":int(actor.position_z_cm)};remaining=duration-n
    b={"x":round(Fraction(a["x"]*(remaining-1)+state["landing"]["x"],remaining)),
       "z":round(Fraction(a["z"]*(remaining-1)+state["landing"]["z"],remaining))}
    why=reason(context,actor,a,b,state["link_id"],Fraction(n,duration),Fraction(n+1,duration))
    if why is not None:raise RuntimeError("Reserved airborne path became invalid: "+why)
    actor.position_x_cm,actor.position_z_cm=b["x"],b["z"]
    from app.services.combat_v2.zone_membership_runtime import update_zone_memberships
    update_zone_memberships(context=context,combatant=actor)
    state["progress"]=n+1;actor.state="moving";actor.ai_state="traversing"
    from app.schemas.combat_v2_events import CombatV2EventType
    context.emitter.emit(tick=tick,phase=context.current_phase,event_type=CombatV2EventType.MOVE,
        actor=actor,payload={"from":a,"to":b,"movement_reason":"traversal",
        "movement_intent":"traversal","movement_duration_ms":round(1000/context.tick_rate),
        "traversal_id":state["traversal_id"], "arc_progress_from":n,
        "arc_progress_to":n+1, "arc_progress_denominator":duration},presentation_hints={"animation_hint":"jump"})
    return True


def land_if_due(context,actor):
    state=actor.active_traversal
    if not state or state["progress"]<state["duration_ticks"] or context.current_tick<state["landing_tick"]:return False
    location={"x":int(actor.position_x_cm),"z":int(actor.position_z_cm)}
    if location!=state["landing"]:raise RuntimeError("Traversal landing diverged")
    actor.traversal_recovery_until_tick=int(context.current_tick)+1
    _event(context,actor,"TRAVERSAL_LANDED",{"traversal_id":state["traversal_id"],"landing":location,
        "recovery_until_tick":actor.traversal_recovery_until_tick})
    actor.active_traversal=None;actor.state="active"
    return True


def terminal_airborne(context,actor,reason="death"):
    state=actor.active_traversal
    if not state:return None
    height=_arc(state["arc_height_cm"],Fraction(state["progress"],state["duration_ticks"]))
    actor_id=actor.snapshot.combatant_id
    last_move_this_tick=any(e.tick == context.current_tick and e.actor_combatant_id == actor_id and e.event_type.value == "MOVE" for e in reversed(context.events) if e.tick == context.current_tick)
    terminal={"traversal_id":state["traversal_id"],"landing":dict(state["landing"]),
        "settle_tick":int(context.current_tick)+(1 if last_move_this_tick else 0),
        "arc_height_cm":int(state["arc_height_cm"]),"arc_progress":int(state["progress"]),
        "arc_progress_denominator":int(state["duration_ticks"]),
        "recovery_until_tick":int(context.current_tick),"reason":reason,"outcome":"terminal_airborne",
        "position":{"x":actor.position_x_cm,"z":actor.position_z_cm},"height_cm":round(height),"terminal_tick":int(context.current_tick)}
    _event(context,actor,"TRAVERSAL_INTERRUPTED",terminal)
    actor.active_traversal=None
    return terminal


def choose_route(context,actor,destination):
    """Choose a shorter legal link approach or return None for ground path."""
    arena=context.arena_runtime
    if arena is None or arena.arena_definition.arena_id!="signal_ring_v1" or "arena_traversal_v1" not in context.required_capabilities:return None
    if actor.hp<=0 or actor.is_downed or actor.control_state in ("root","stun"):return None
    if _is_non_player_actor(actor):return None
    from app.services.combat_v2.stamina_runtime import can_spend_stamina
    from app.services.combat_v2.footprint_navigation import blocked
    radius=int(actor.snapshot.occupancy_radius_cm)
    profile={"tags":list(actor.snapshot.tag_codes),"occupancy_radius_cm":radius}
    origin={"x":int(actor.position_x_cm),"z":int(actor.position_z_cm)}
    # A straight legal ground segment is already no longer than any route via
    # an intermediate link, so do not search when no obstruction exists.
    if blocked(arena,origin,destination,radius) is None:return None
    normal=arena.find_path(origin,destination,movement_profile=profile)
    normal_cost=normal.total_cost if normal.found else 2**31
    candidates=[]
    for link in arena.arena_definition.jumpable_barriers:
        if not can_spend_stamina(actor,link.stamina_cost):continue
        for reverse in (False,True):
            if _geometry_reason(arena,link,radius,reverse):continue
            entry=_point((link.x2,link.z2) if reverse else (link.x1,link.z1))
            landing=_point((link.x1,link.z1) if reverse else (link.x2,link.z2))
            def dist(a,b):return isqrt((a["x"]-b["x"])**2+(a["z"]-b["z"])**2)
            # Grid diagonals use cost 141 rather than sqrt(2)*100; a 100cm
            # margin makes this lower bound conservative for these bounded maps.
            if dist(origin,entry)+dist(entry,landing)+dist(landing,destination)-100>=normal_cost:continue
            if occupancy_reason(context,actor,entry,landing):continue
            before=arena.find_path(origin,entry,movement_profile=profile)
            after=arena.find_path(landing,destination,movement_profile=profile)
            if not before.found or not after.found:continue
            cost=before.total_cost+after.total_cost+isqrt((entry["x"]-landing["x"])**2+(entry["z"]-landing["z"])**2)
            if cost < normal_cost:candidates.append((cost,link.id,reverse,entry,link))
    if not candidates:return None
    _,_,reverse,entry,link=min(candidates,key=lambda value:value[:3])
    return link,reverse,entry
