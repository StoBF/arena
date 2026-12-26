from fractions import Fraction
from types import SimpleNamespace
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.traversal_runtime import static_sweep_reason, legalize_airborne_impact, can_start


def setup_actor():
 a=ArenaRuntime(load_arena_definition("signal_ring_v1"))
 snap=SimpleNamespace(combatant_id="hero-a",occupancy_radius_cm=60,snapshot_diagnostics={})
 actor=SimpleNamespace(snapshot=snap,hp=100,position_x_cm=-250,position_z_cm=-520,
     is_downed=False,control_state="none",hit_stagger_until_tick=0,stamina=100,
     active_traversal=None)
 return SimpleNamespace(arena_runtime=a,combatants_by_id={"hero-a":actor},current_tick=0,required_capabilities=("arena_traversal_v1",)),actor


def test_arc_exact_sweep_and_invalid_height():
 c,a=setup_actor(); start={"x":-250,"z":-520};end={"x":-250,"z":-200}
 assert static_sweep_reason(c.arena_runtime,a,start,end,"link_northwest",Fraction(0),Fraction(1)) is None
 assert static_sweep_reason(c.arena_runtime,a,start,end,"link_northwest",Fraction(0),Fraction(0))=="northwest_low_block"


def test_start_requires_entry_stamina_control_and_clear_corridor():
 c,a,_,link=full_context()
 assert can_start(c,a,link) is None
 a.stamina=0;assert can_start(c,a,link)=="not_enough_stamina";a.stamina=100
 a.control_state="stun";assert can_start(c,a,link)=="action_controlled";a.control_state="none"
 a.position_x_cm=-251;assert can_start(c,a,link)=="not_at_entry";a.position_x_cm=-250
 other=SimpleNamespace(snapshot=SimpleNamespace(combatant_id="b",occupancy_radius_cm=60),hp=100,position_x_cm=-250,position_z_cm=-200,active_traversal=None)
 c.combatants_by_id["b"]=other
 assert can_start(c,a,link)=="landing_or_corridor_occupied"


def test_airborne_knockback_moves_if_arc_and_reserved_landing_stay_legal():
 c,a=setup_actor();a.position_z_cm=-480
 a.active_traversal={"link_id":"link_northwest","landing":{"x":-250,"z":-200},"progress":1,"duration_ticks":8,"status":"airborne"}
 assert legalize_airborne_impact(c,a,{"x":-230,"z":-480}) == (-230,-480,None)
 # Large displacement toward boundary clips for a documented geometry reason.
 x,z,why=legalize_airborne_impact(c,a,{"x":-1100,"z":-480})
 assert -1100<x<=-250 and z==-480 and why is not None


def full_context():
 import copy,json
 from pathlib import Path
 from app.schemas.combat_v2_replay import InitialBattleState
 from app.services.combat_v2.simulation_context import SimulationContext
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 arena=load_arena_definition("signal_ring_v1");source.update(arena_id=arena.arena_id,arena_version=arena.arena_version,arena_checksum=arena.checksum,required_capabilities=["arena_traversal_v1"])
 source["participants"][0].update(spawn_x_cm=-250,spawn_z_cm=-520)
 source["participants"][1].update(spawn_x_cm=650,spawn_z_cm=0)
 ctx=SimulationContext.from_initial_state(InitialBattleState.model_validate(source))
 actor=ctx.combatants_by_id[source["participants"][0]["combatant_id"]]
 enemy=ctx.combatants_by_id[source["participants"][1]["combatant_id"]]
 link=next(q for q in arena.jumpable_barriers if q.id=="link_northwest")
 return ctx,actor,enemy,link


def test_authoritative_action_ticks_stamina_and_control_interruption():
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due
 c,a,_,link=full_context();before=a.stamina
 assert start(c,a,link) and a.stamina==before-link.stamina_cost
 assert a.active_traversal["landing_tick"]==8
 for tick in range(8):
  c.current_tick=tick
  if tick==3:a.control_state="stun"
  assert advance(c,a)
  state=a.active_traversal
  assert state and state["progress"]==tick+1
  assert state["start_tick"]==0 and state["landing_tick"]==8
 c.current_tick=8;assert land_if_due(c,a)
 assert (a.position_x_cm,a.position_z_cm)==(-250,-200) and a.active_traversal is None
 event_types=[e.event_type.value for e in c.events]
 assert event_types.count("TRAVERSAL_START")==1 and event_types.count("TRAVERSAL_INTERRUPTED")==1
 assert event_types.count("TRAVERSAL_LANDED")==1 and event_types.count("MOVE")==8
 interrupt=next(e for e in c.events if e.event_type.value=="TRAVERSAL_INTERRUPTED")
 assert interrupt.payload["outcome"]=="ballistic_landing"


def test_every_airborne_tick_accepts_safe_knockback_and_preserves_landing():
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due,legalize_airborne_impact
 for hit_progress in range(1,8):
  c,a,_,link=full_context();assert start(c,a,link)
  for tick in range(hit_progress):c.current_tick=tick;advance(c,a)
  before=(a.position_x_cm,a.position_z_cm)
  x,z,why=legalize_airborne_impact(c,a,{"x":before[0]+5,"z":before[1]})
  assert (x,z)==(before[0]+5,before[1]) and why is None
  a.position_x_cm=x;a.position_z_cm=z
  for tick in range(hit_progress,8):c.current_tick=tick;advance(c,a)
  c.current_tick=8;assert land_if_due(c,a)
  assert (a.position_x_cm,a.position_z_cm)==(-250,-200)


def test_terminal_airborne_event_keeps_exact_coordinates_and_height():
 from app.services.combat_v2.traversal_runtime import start,advance,terminal_airborne
 c,a,_,link=full_context();assert start(c,a,link)
 c.current_tick=0;advance(c,a);before=(a.position_x_cm,a.position_z_cm)
 outcome=terminal_airborne(c,a)
 assert outcome["outcome"]=="terminal_airborne" and outcome["height_cm"]>0
 assert (a.position_x_cm,a.position_z_cm)==before and a.active_traversal is None


def test_real_kernel_selects_authored_link_and_emits_jump_events():
 import json
 from pathlib import Path
 from app.schemas.combat_v2_replay import InitialBattleState
 from app.services.combat_v2.simulation_kernel import run_battle
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 arena=load_arena_definition("signal_ring_v1");source.update(arena_id=arena.arena_id,arena_version=arena.arena_version,arena_checksum=arena.checksum,required_capabilities=["arena_traversal_v1"])
 source["participants"][0].update(spawn_x_cm=-250,spawn_z_cm=-520,vision_range_cm=5000)
 source["participants"][1].update(spawn_x_cm=-250,spawn_z_cm=-50,vision_range_cm=5000)
 source["seed_fingerprint"]="synthetic-link-seed-0"
 state=InitialBattleState.model_validate(source)
 result=run_battle(state,max_ticks=80)
 repeated=run_battle(state,max_ticks=80)
 assert result.model_dump(mode="json")==repeated.model_dump(mode="json")
 kinds=[e.event_type.value for e in result.events]
 assert "TRAVERSAL_START" in kinds
 assert "TRAVERSAL_LANDED" in kinds
 for e in result.events:
  if e.event_type.value.startswith("TRAVERSAL_"):assert e.importance>=50


def test_reservation_prevents_other_actor_walking_into_corridor():
 from app.services.combat_v2.traversal_runtime import start,advance
 from app.services.combat_v2.movement_legalize import legalize_movement_segment
 c,a,b,link=full_context();assert start(c,a,link);advance(c,a)
 b.position_x_cm=-250;b.position_z_cm=-640
 x,z,why=legalize_movement_segment(context=c,old_x=-250,old_z=-640,new_x=-250,new_z=-590,
     radius_cm=60,actor_id=b.snapshot.combatant_id)
 assert x==-250 and z<=-600 and why=="traversal_reserved"


def test_real_impact_runtime_pushes_airborne_actor_without_invalidation():
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due
 from app.services.combat_v2.impact_runtime import apply_hit_reaction
 for n in range(1,8):
  c,a,b,link=full_context();assert start(c,a,link)
  for tick in range(n):c.current_tick=tick;advance(c,a)
  # Place source beyond landing so push has a horizontal component; no actors
  # occupy the reserved link and the attack is still targetable while airborne.
  b.position_x_cm=650;b.position_z_cm=a.position_z_cm
  b.snapshot=b.snapshot.model_copy(update={"attack_power":1000})
  before=(a.position_x_cm,a.position_z_cm)
  result=apply_hit_reaction(context=c,source=b,target=a,attack_variant="heavy")
  assert result and result["requested_knockback_cm"]>0 and result["applied_knockback_cm"]>0
  assert (a.position_x_cm,a.position_z_cm)!=before
  for tick in range(n,8):c.current_tick=tick;advance(c,a)
  c.current_tick=8;assert land_if_due(c,a)
  assert (a.position_x_cm,a.position_z_cm)==(-250,-200)


def test_real_kernel_death_emits_terminal_airborne_at_actual_position():
 from app.services.combat_v2.traversal_runtime import start,advance
 from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
 for n in range(1,8):
  c,a,b,link=full_context();assert start(c,a,link)
  for tick in range(n):c.current_tick=tick;advance(c,a)
  before=(a.position_x_cm,a.position_z_cm);a.hp=0
  CombatV2SimulationKernel()._handle_death(context=c,killer=b,target=a)
  assert (a.position_x_cm,a.position_z_cm)==before and a.state=="dead"
  death=next(e for e in c.events if e.event_type.value=="DEATH")
  assert death.payload["terminal_airborne"]["position"]=={"x":before[0],"z":before[1]}
  assert death.payload["terminal_airborne"]["height_cm"]>0


def test_boss_actor_type_rejected_with_noncanonical_identifier():
 c,a,_,link=full_context()
 a.snapshot=a.snapshot.model_copy(update={"combatant_id":"arbitrary-anonymized-boss", "snapshot_diagnostics":{"actor_type":"raid_boss"}})
 assert can_start(c,a,link)=="boss_cannot_jump"


def test_pvp_capability_roundtrip_and_fail_closed():
 import copy,json,pytest
 from pathlib import Path
 from app.schemas.combat_v2_replay import InitialBattleState
 from app.services.combat_v2.room_bridge import CombatV2RoomBridge
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 source["required_capabilities"]=["arena_traversal_v1"]
 state=InitialBattleState.model_validate(source)
 assert state.model_dump(mode="json")["required_capabilities"]==["arena_traversal_v1"]
 manifest=CombatV2RoomBridge(None)._build_prepared_manifest(state)
 assert manifest.model_dump(mode="json")["required_capabilities"]==["arena_traversal_v1"]
 for bad in (["unknown"],["arena_traversal_v1","arena_traversal_v1"]):
  inp=copy.deepcopy(source);inp["required_capabilities"]=bad
  with pytest.raises(ValueError):InitialBattleState.model_validate(inp)
 inp=copy.deepcopy(source);inp["arena_id"]="relay_station_v1"
 with pytest.raises(ValueError):InitialBattleState.model_validate(inp)
 old=copy.deepcopy(source);old.pop("required_capabilities")
 assert "required_capabilities" not in InitialBattleState.model_validate(old).model_dump(mode="json")


def test_no_capability_never_starts_jump():
 c,a,_,link=full_context();c.required_capabilities=()
 assert can_start(c,a,link)=="capability_missing"


def test_checkpoint_contains_airborne_and_terminal_authority():
 from app.services.combat_v2.traversal_runtime import start,advance
 from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
 from app.schemas.combat_v2_replay import ReplayCheckpoint
 c,a,b,link=full_context();kernel=CombatV2SimulationKernel();assert start(c,a,link)
 for tick in range(3):c.current_tick=tick;advance(c,a)
 data=kernel._serialize_combatant_state(a)
 assert data["active_traversal"]["progress"]==3
 cp=ReplayCheckpoint(schema_version=2,checkpoint_schema_version=2,battle_uuid=c.battle_uuid,
     tick=c.current_tick,seq_after=len(c.events),combatant_states=[kernel._serialize_combatant_state(c.combatants_by_id[x]) for x in c.ordered_combatant_ids])
 assert any(row.get("active_traversal",{}).get("progress")==3 for row in cp.combatant_states)
 before=(a.position_x_cm,a.position_z_cm);a.hp=0;kernel._handle_death(context=c,killer=b,target=a)
 terminal=kernel._serialize_combatant_state(a)["terminal_airborne"]
 assert terminal["position"]=={"x":before[0],"z":before[1]} and terminal["terminal_tick"]==c.current_tick
 death=next(e for e in c.events if e.event_type.value=="DEATH")
 interrupt=next(e for e in c.events if e.event_type.value=="TRAVERSAL_INTERRUPTED")
 assert death.payload["terminal_airborne"]==interrupt.payload==terminal


def test_server_replay_critical_payload_contract():
 from app.services.combat_v2.replay_versioning import classify_event_type,validate_event_payload
 for name in ("TRAVERSAL_START","TRAVERSAL_LANDED","TRAVERSAL_INTERRUPTED"):
  assert classify_event_type(name)=="critical"
  assert not validate_event_payload(name,{}).ok


def test_time_limit_during_flight_emits_truthful_living_terminal_pose():
 import json
 from pathlib import Path
 from app.schemas.combat_v2_replay import InitialBattleState
 from app.services.combat_v2.simulation_kernel import run_battle
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 arena=load_arena_definition("signal_ring_v1");source.update(arena_id=arena.arena_id,arena_version=arena.arena_version,arena_checksum=arena.checksum,required_capabilities=["arena_traversal_v1"],seed_fingerprint="synthetic-link-seed-0")
 source["participants"][0].update(spawn_x_cm=-250,spawn_z_cm=-520,vision_range_cm=5000)
 source["participants"][1].update(spawn_x_cm=-250,spawn_z_cm=-50,vision_range_cm=5000)
 result=run_battle(InitialBattleState.model_validate(source),max_ticks=1)
 interrupted=next(e for e in result.events if e.event_type.value=="TRAVERSAL_INTERRUPTED")
 assert interrupted.payload["reason"]=="battle_ended" and interrupted.payload["outcome"]=="terminal_airborne"
 assert interrupted.payload["height_cm"]>0
 final=next(x for x in result.final_combatant_states if x["combatant_id"]==interrupted.actor_combatant_id)
 assert final["hp"]>0 and final["terminal_airborne"]==interrupted.payload
 assert (final["position_x_cm"],final["position_z_cm"])==(interrupted.payload["position"]["x"],interrupted.payload["position"]["z"])


def test_impact_after_final_move_updates_landing_without_teleport():
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due
 from app.services.combat_v2.movement_legalize import legalize_movement_segment
 c,a,_,link=full_context();assert start(c,a,link)
 for tick in range(8):c.current_tick=tick;advance(c,a)
 assert (a.position_x_cm,a.position_z_cm)==(-250,-200)
 x,z,why=legalize_movement_segment(context=c,old_x=-250,old_z=-200,new_x=-240,new_z=-200,
     radius_cm=60,actor_id=a.snapshot.combatant_id)
 assert (x,z,why)==(-240,-200,None)
 a.position_x_cm=x;a.position_z_cm=z
 assert a.active_traversal["landing"]=={"x":-240,"z":-200}
 c.current_tick=8;assert land_if_due(c,a)
 assert (a.position_x_cm,a.position_z_cm)==(-240,-200)
 events=[e.event_type.value for e in c.events]
 assert events.index("TRAVERSAL_INTERRUPTED")<events.index("TRAVERSAL_LANDED")

def test_one_tick_stagger_after_final_move_interrupts_before_landing():
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due
 from app.services.combat_v2.impact_runtime import apply_hit_reaction
 c,a,b,link=full_context();assert start(c,a,link)
 for tick in range(8):c.current_tick=tick;advance(c,a)
 b.snapshot=b.snapshot.model_copy(update={"attack_power":0})
 apply_hit_reaction(context=c,source=b,target=a,attack_variant="jab",defense={"minimum_stagger_ticks":1})
 assert a.hit_stagger_until_tick==8
 interrupts=[e for e in c.events if e.event_type.value=="TRAVERSAL_INTERRUPTED"]
 assert len(interrupts)==1 and interrupts[0].payload["reason"]=="control_or_hit"
 c.current_tick=8;assert land_if_due(c,a)
 assert [e.event_type.value for e in c.events].index("TRAVERSAL_INTERRUPTED") < [e.event_type.value for e in c.events].index("TRAVERSAL_LANDED")

def test_same_tick_forced_move_preserves_exact_arc_progress_and_terminal_endpoint():
 from app.services.combat_v2.traversal_runtime import start,advance,terminal_airborne
 from app.services.combat_v2.impact_runtime import apply_hit_reaction
 c,a,b,link=full_context();assert start(c,a,link)
 c.current_tick=0;advance(c,a)
 b.position_x_cm=650;b.position_z_cm=a.position_z_cm
 b.snapshot=b.snapshot.model_copy(update={"attack_power":1000})
 apply_hit_reaction(context=c,source=b,target=a,attack_variant="heavy")
 moves=[e for e in c.events if e.event_type.value=="MOVE" and e.actor_combatant_id==a.snapshot.combatant_id]
 assert len(moves)==2
 assert [(e.payload["arc_progress_from"],e.payload["arc_progress_to"],e.payload["arc_progress_denominator"]) for e in moves]==[(0,1,8),(1,1,8)]
 assert moves[0].payload["to"]==moves[1].payload["from"]
 terminal=terminal_airborne(c,a)
 assert terminal["settle_tick"]==1 and terminal["position"]==moves[-1].payload["to"] and terminal["height_cm"]==35

def test_reservation_includes_rounding_margin_before_takeoff():
 from app.services.combat_v2.traversal_runtime import can_start
 c,a,b,link=full_context()
 b.position_x_cm=-129;b.position_z_cm=-520
 assert can_start(c,a,link)=="landing_or_corridor_occupied"


def test_every_knockback_step_reports_a_physically_valid_timed_polyline():
 from fractions import Fraction
 from app.services.combat_v2.traversal_runtime import start,advance,static_sweep_reason
 from app.services.combat_v2.impact_runtime import apply_hit_reaction
 for n in range(1,8):
  c,a,b,link=full_context();assert start(c,a,link)
  for tick in range(n):c.current_tick=tick;advance(c,a)
  b.position_x_cm=650;b.position_z_cm=a.position_z_cm
  b.snapshot=b.snapshot.model_copy(update={"attack_power":1000})
  apply_hit_reaction(context=c,source=b,target=a,attack_variant="heavy")
  for tick in range(n,8):c.current_tick=tick;advance(c,a)
  moves=[e for e in c.events if e.event_type.value=="MOVE" and e.actor_combatant_id==a.snapshot.combatant_id]
  for e in moves:
   p=e.payload;den=p["arc_progress_denominator"]
   assert static_sweep_reason(c.arena_runtime,a,p["from"],p["to"],link.id,Fraction(p["arc_progress_from"],den),Fraction(p["arc_progress_to"],den)) is None
  for earlier,later in zip(moves,moves[1:]):assert earlier.payload["to"]==later.payload["from"]

def test_slow_rounded_future_corridor_reserved_after_lateral_shift():
 from app.services.combat_v2.traversal_runtime import start
 from app.services.combat_v2.footprint_navigation import blocked_by_actors
 c,a,b,link=full_context();assert start(c,a,link)
 # 320 slow steps with a lateral displacement round X independently at every
 # tick, substantially deviating from the straight start-to-landing chord.
 a.active_traversal.update(landing={"x":-150,"z":-200},duration_ticks=320,progress=0,landing_tick=320)
 b.position_x_cm=-500;b.position_z_cm=-400
 why=blocked_by_actors(c,{"x":-500,"z":-400},{"x":-366,"z":-400},60,b.snapshot.combatant_id)
 assert why=="traversal_reserved"

def test_persisted_relay_replan_does_not_snap_back_to_start_cell():
 from app.services.combat_v2.footprint_navigation import blocked
 from math import hypot
 arena=ArenaRuntime(load_arena_definition("relay_station_v1"))
 goal={"x":775,"z":-866}; origin={"x":-1300,"z":-300}; current=dict(origin)
 trace=[]
 for _ in range(8):
  path=arena.find_path(current,goal,movement_profile={"occupancy_radius_cm":60,"tags":[]})
  assert path.found and len(path.waypoints)>1
  waypoint=path.waypoints[1].position_cm
  dx=waypoint["x"]-current["x"];dz=waypoint["z"]-current["z"];distance=hypot(dx,dz)
  step=min(49,distance)
  following={"x":round(current["x"]+dx*step/distance),"z":round(current["z"]+dz*step/distance)}
  assert blocked(arena,current,following,60) is None
  trace.append(following);current=following
 assert trace[0]=={"x":-1265,"z":-335}
 assert trace[1]!={"x":-1300,"z":-300}
 assert len({(p["x"],p["z"]) for p in trace})>=6

def test_reserved_segment_broadphase_matches_exact_geometry():
 import random
 from app.services.combat_v2.footprint_navigation import _segment_distance_sq,_sweeps_overlap
 rng=random.Random(20261118)
 for _ in range(3000):
  a,b,c,d=[(rng.randrange(-500,501),rng.randrange(-500,501)) for _ in range(4)]
  r=rng.randrange(1,121)
  assert _sweeps_overlap(a,b,c,d,r)==(_segment_distance_sq(a,b,c,d)<r*r)

def test_real_root_effect_blocks_takeoff_and_interrupts_airborne_immediately():
 from app.services.combat_v2.effect_runtime import apply_supported_effects
 from app.services.combat_v2.runtime_models import CompiledEffect,CompiledSkill
 from app.services.combat_v2.traversal_runtime import start,advance,land_if_due
 effect=CompiledEffect(effect_row_id=1,effect_type="root",effect_target="health",magnitude=0,duration_ticks=3,payload={})
 skill=CompiledSkill(skill_instance_id=1,catalog_skill_id=1001,skill_code="test_root",name="root",family="combat",slot_index=0,source_type="hero_skill",target_type="SINGLE",target_team="ENEMY",cast_type="INSTANT",cast_time_ticks=0,cooldown_ticks=5,stamina_cost=0,range_cm=100,radius_cm=0,requires_vision=True,interruptible=True,redirectable=False,control_tier=None,base_power=0,effects=[effect],metadata={})
 c,a,b,link=full_context();assert apply_supported_effects(context=c,source=b,target=a,skill=skill)
 assert a.control_state=="root" and can_start(c,a,link)=="action_controlled"
 c,a,b,link=full_context();assert start(c,a,link)
 for tick in range(8):c.current_tick=tick;advance(c,a)
 assert apply_supported_effects(context=c,source=b,target=a,skill=skill)
 events=[e for e in c.events if e.event_type.value=="TRAVERSAL_INTERRUPTED"]
 assert len(events)==1 and events[0].payload["reason"]=="control_or_hit"
 c.current_tick=8;assert land_if_due(c,a)

def test_traversal_declaration_requires_matching_capability_for_events_and_checkpoints():
 from app.services.combat_v2.replay_versioning import validate_traversal_declaration
 initial={"mode":"one_v_one","arena_id":"signal_ring_v1","required_capabilities":["arena_traversal_v1"]}
 manifest={"mode":"one_v_one","arena_id":"signal_ring_v1","required_capabilities":["arena_traversal_v1"],"initial_state":initial}
 event={"event_type":"MOVE","payload":{"traversal_id":"jump-1"}}
 checkpoint={"combatant_states":[{"terminal_airborne":{"position":{"x":0,"z":0}}}]}
 assert validate_traversal_declaration(manifest,[event],[checkpoint]).ok
 assert validate_traversal_declaration({},[],[]).ok
 for bad in ({}, {**manifest,"required_capabilities":[]}, {**manifest,"initial_state":{**initial,"required_capabilities":[]}}, {**manifest,"mode":"raid"}):
  assert not validate_traversal_declaration(bad,[event],[]).ok
  assert not validate_traversal_declaration(bad,[],[checkpoint]).ok
 assert not validate_traversal_declaration({},[{"event_type":"TRAVERSAL_START","payload":{}}],[]).ok

def test_real_kernel_emits_persistable_airborne_checkpoint_at_event_boundary():
 import json
 from pathlib import Path
 from app.schemas.combat_v2_replay import InitialBattleState,ReplayCheckpoint
 from app.services.combat_v2.simulation_kernel import run_battle
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 arena=load_arena_definition("signal_ring_v1");source.update(arena_id=arena.arena_id,arena_version=arena.arena_version,arena_checksum=arena.checksum,required_capabilities=["arena_traversal_v1"],seed_fingerprint="synthetic-link-seed-0")
 source["participants"][0].update(spawn_x_cm=-250,spawn_z_cm=-520,vision_range_cm=5000)
 source["participants"][1].update(spawn_x_cm=-250,spawn_z_cm=-50,vision_range_cm=5000)
 result=run_battle(InitialBattleState.model_validate(source),max_ticks=80)
 assert result.traversal_checkpoints and len(result.traversal_checkpoints)==1
 cp=ReplayCheckpoint.model_validate(result.traversal_checkpoints[0])
 assert cp.tick==1 and cp.seq_after>0
 assert all(e.tick<cp.tick for e in result.events[:cp.seq_after])
 assert result.events[cp.seq_after].tick>=cp.tick
 assert any(row.get("active_traversal",{}).get("progress")==1 for row in cp.combatant_states)
 assert any(e.event_type.value=="TRAVERSAL_LANDED" for e in result.events[cp.seq_after:])

def test_rollout_gate_is_frozen_in_snapshot_checksum(monkeypatch):
 import json
 from pathlib import Path
 from app.core.config import settings
 from app.schemas.combat_v2_replay import InitialBattleState
 from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder,_traversal_capabilities
 source=json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
 initial=InitialBattleState.model_validate(source);builder=CombatSnapshotBuilder(None,arena_id="signal_ring_v1")
 args=dict(room_id=initial.room_id,mode="one_v_one",arena_id=builder.arena_id,arena_version=builder.arena_version,
           arena_checksum=builder.arena_checksum,tick_rate=10,sim_version=initial.sim_version,
           team_directives=initial.team_directives,participants=initial.participants)
 monkeypatch.setattr(settings,"COMBAT_V2_ARENA_TRAVERSAL_ENABLED",False)
 off=_traversal_capabilities("signal_ring_v1","one_v_one");assert off==[]
 checksum_off=builder._generate_snapshot_checksum(**args,required_capabilities=off)
 assert checksum_off==builder._generate_snapshot_checksum(**args)
 monkeypatch.setattr(settings,"COMBAT_V2_ARENA_TRAVERSAL_ENABLED",True)
 on=_traversal_capabilities("signal_ring_v1","one_v_one");assert on==["arena_traversal_v1"]
 assert _traversal_capabilities("relay_station_v1","five_v_five")==[]
 assert builder._generate_snapshot_checksum(**args,required_capabilities=on)!=checksum_off
 assert off==[]  # previously frozen capability remains unchanged by later setting changes


def test_traversal_is_enabled_by_default_and_can_be_explicitly_disabled():
 import os,subprocess,sys
 env=os.environ.copy();env.pop("COMBAT_V2_ARENA_TRAVERSAL_ENABLED",None)
 code="from app.core.config import settings; print(settings.COMBAT_V2_ARENA_TRAVERSAL_ENABLED)"
 default=subprocess.run([sys.executable,"-c",code],env=env,text=True,capture_output=True,check=True)
 assert default.stdout.strip().endswith("True")
 env["COMBAT_V2_ARENA_TRAVERSAL_ENABLED"]="false"
 disabled=subprocess.run([sys.executable,"-c",code],env=env,text=True,capture_output=True,check=True)
 assert disabled.stdout.strip().endswith("False")
