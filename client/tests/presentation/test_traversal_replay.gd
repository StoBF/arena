extends SceneTree
## Contract fixture only; traversal is not claimed live until server emits it.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const Compatibility := preload("res://scripts/combat_replay/ReplayCompatibility.gd")
var failures: Array[String] = []
var checks := 0
func check(value: bool, message: String) -> void:
 checks += 1
 if not value:
  failures.append(message)
  push_error(message)
func _initialize() -> void:
 call_deferred("_run")
func _run() -> void:
 var arena: Node = Arena.instantiate()
 var surface := Control.new()
 var container := Control.new()
 root.add_child(arena)
 root.add_child(surface)
 root.add_child(container)
 var applier: Variant = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
 applier.configure(surface,container,null,null,arena)
 applier.set_experimental_traversal_enabled(true)
 var hero := {"combatant_id":"hero", "team_id":"a", "display_name":"Hero", "max_hp":100, "starting_hp":100, "spawn_x_cm":0, "spawn_z_cm":0}
 var initial := {"tick_rate":10,"arena_id":"signal_ring_v1","participants":[hero]}
 applier.reset_replay(initial,{})
 await process_frame
 var payload := {"traversal_id":"test-1","link_id":"low-1","from":{"x":0,"z":0},"landing":{"x":160,"z":0},"start_tick":10,"landing_tick":18,"arc_height_cm":80}
 var start := {"event_type":"TRAVERSAL_START","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","importance":60,"payload":payload}
 var compatibility := Compatibility.new()
 check(not compatibility.validate_event(start).ok,"production compatibility fails closed until capability")
 var mislabeled: Dictionary = start.duplicate(true)
 mislabeled.importance = 0
 check(not compatibility.validate_event(mislabeled).ok,"noncritical mislabeled traversal also fails closed")
 check(compatibility.validate_experimental_traversal("TRAVERSAL_START",payload).ok,"experimental start accepted")
 var malformed: Dictionary = start.duplicate(true)
 malformed.payload.erase("landing_tick")
 check(not compatibility.validate_experimental_traversal("TRAVERSAL_START",malformed.payload).ok,"malformed start rejected")
 var zero_duration: Dictionary = start.duplicate(true)
 zero_duration.payload.landing_tick = 10
 check(not compatibility.validate_experimental_traversal("TRAVERSAL_START",zero_duration.payload).ok,"zero-duration start rejected")
 applier.set_replay_time(1000,10)
 applier.apply_event(start)
 var actor: Variant = applier._combatants_by_id.hero
 var view: Variant = actor.get_3d_visual()
 check(is_zero_approx(view._model_holder.position.y),"takeoff begins on ground")
 var move := {"event_type":"MOVE","tick":11,"time_ms":1100.0,"actor_combatant_id":"hero","payload":{"from":{"x":0,"z":0},"to":{"x":20,"z":0},"movement_reason":"traversal"}}
 applier.apply_event(move)
 applier.set_replay_time(1150,11)
 check(view.get_render_position_cm(1150).distance_to(Vector2(10,0)) < 0.01,"XZ interpolates only authoritative MOVE")
 check(is_zero_approx(view.global_position.y),"visual arc does not change world root")
 check(view._model_holder.position.y > 0.0,"model is visibly airborne")
 applier.set_replay_time(1400,14)
 check(absf(view._model_holder.position.y - 0.8) < 0.001,"authoritative midair height")
 check(view._hp_back.position.y > 2.6,"health bar follows airborne model")
 var skeleton: Skeleton3D = view._hero_visual._find_traversal_skeleton(view._hero_visual._model_instance)
 var knee_index: int = skeleton.find_bone("calf_l")
 var knee_pose: Quaternion = skeleton.get_bone_pose_rotation(knee_index)
 var pose_progress: float = view._hero_visual._mapper.find_animation_player(view._hero_visual).current_animation_position
 applier.set_replay_time(1400,14)
 check(absf(view._hero_visual._mapper.find_animation_player(view._hero_visual).current_animation_position - pose_progress) < 0.0001,"pause preserves jump pose")
 check(skeleton.get_bone_pose_rotation(knee_index).is_equal_approx(knee_pose),"paused pose has no cumulative bone offsets")
 applier.set_replay_time(1200,12)
 var rewind_height: float = view._model_holder.position.y
 var takeoff_knee: Quaternion = skeleton.get_bone_pose_rotation(knee_index)
 check(not takeoff_knee.is_equal_approx(knee_pose),"takeoff and airborne skeleton poses differ")
 applier.set_replay_time(1400,14)
 check(rewind_height < view._model_holder.position.y,"direct replay time controls arc")
 view.play_timed_action("hit_body", {"event_time_ms":1400.0,"duration_ms":100.0})
 applier.set_replay_time(1450,14)
 check(view._hero_visual._current_action == "hit_body","airborne hit reaction has priority")
 check(view._model_holder.position.y > 0.0,"hit reaction preserves server arc")
 applier.set_replay_time(1850,18)
 check(view._hero_visual._current_action == "traversal","jump pose resumes after hit lock")
 var cp := {"tick":14,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"active","position_x_cm":80,"position_z_cm":0,"active_traversal":payload}]}
 applier.restore_checkpoint(initial,cp,{})
 applier.set_replay_time(1400,14)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(absf(view._model_holder.position.y - 0.8) < 0.001,"checkpoint restores airborne height")
 check(view.position_cm == Vector2(80,0),"checkpoint owns XZ")
 applier.set_replay_time(1500,15)
 var interrupted := {"event_type":"TRAVERSAL_INTERRUPTED","tick":15,"time_ms":1500.0,"actor_combatant_id":"hero","payload":{"traversal_id":"test-1","landing":{"x":80,"z":0},"recovery_until_tick":16,"reason":"control_or_hit","outcome":"ballistic_landing"}}
 check(compatibility.validate_experimental_traversal("TRAVERSAL_INTERRUPTED",interrupted.payload).ok,"experimental interrupt accepted")
 var interrupted_height: float = view._model_holder.position.y
 applier.apply_event(interrupted)
 check(absf(view._model_holder.position.y - interrupted_height) < 0.0001,"interrupt preserves ballistic height")
 check(not view._active_traversal.is_empty() and view._active_traversal.interrupted,"interrupt retains active trajectory")
 check(view.position_cm == Vector2(80,0),"interrupt does not manufacture position")
 view.knockdown_phase = "downed"
 applier.set_replay_time(1600,16)
 check(view._model_holder.position.y > 0.0 and view._model_holder.position.y < interrupted_height,"interrupted trajectory continues descending")
 view.knockdown_phase = ""
 var terminal := {"event_type":"TRAVERSAL_INTERRUPTED","tick":16,"time_ms":1600.0,"actor_combatant_id":"hero","payload":{"traversal_id":"test-1","position":{"x":80,"z":0},"height_cm":35,"terminal_tick":16,"settle_tick":16,"arc_height_cm":80,"arc_progress":1,"arc_progress_denominator":8,"recovery_until_tick":16,"reason":"death","outcome":"terminal_airborne"}}
 check(compatibility.validate_experimental_traversal("TRAVERSAL_INTERRUPTED",terminal.payload).ok,"terminal airborne payload accepted in fixture")
 applier.apply_event(terminal)
 applier.apply_event({"event_type":"DEATH","tick":16,"time_ms":1600.0,"actor_combatant_id":"hero","payload":{"remaining_hp":0}})
 applier.set_replay_time(1700,17)
 check(absf(view._model_holder.position.y - 0.35) < 0.001,"terminal airborne death retains recorded height")
 check(view.position_cm == Vector2(80,0),"terminal death does not invent horizontal position")
 var dead_cp := {"tick":17,"combatant_states":[{"combatant_id":"hero","hp":0,"max_hp":100,"state":"dead","position_x_cm":80,"position_z_cm":0,"terminal_airborne":terminal.payload}]}
 applier.restore_checkpoint(initial,dead_cp,{})
 applier.set_replay_time(1700,17)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(view.is_dead and absf(view._model_holder.position.y - 0.35) < 0.001,"checkpoint restores terminal airborne height")
 var battle_end_terminal: Dictionary = terminal.payload.duplicate(true)
 battle_end_terminal.reason = "battle_ended"
 var live_cp := {"tick":17,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"alive","position_x_cm":80,"position_z_cm":0,"terminal_airborne":battle_end_terminal}]}
 applier.restore_checkpoint(initial,live_cp,{})
 applier.set_replay_time(1700,17)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(not view.is_dead and absf(view._model_holder.position.y - 0.35) < 0.001,"battle-end checkpoint preserves surviving airborne actor")
 live_cp.combatant_states[0].terminal_airborne = terminal.payload
 applier.restore_checkpoint(initial,live_cp,{})
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(is_zero_approx(view._model_holder.position.y),"death terminal rejected for living checkpoint actor")
 applier.reset_replay(initial,{})
 applier.set_replay_time(1000,10)
 applier.apply_event(start)
 applier.set_replay_time(1800,18)
 var landed := {"event_type":"TRAVERSAL_LANDED","tick":18,"time_ms":1800.0,"actor_combatant_id":"hero","payload":{"traversal_id":"test-1","landing":{"x":160,"z":0},"recovery_until_tick":20}}
 check(compatibility.validate_experimental_traversal("TRAVERSAL_LANDED",landed.payload).ok,"experimental landing accepted")
 applier.apply_event(landed)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(is_zero_approx(view._model_holder.position.y),"landing is on ground")
 check(not view._active_traversal.is_empty(),"landing pose held for recovery")
 applier.set_replay_time(2000,20)
 check(view._active_traversal.is_empty(),"recovery returns actor to idle")
 applier.reset_replay(initial,{})
 applier.set_replay_time(1000,10)
 applier.apply_event(start)
 var flight_move := {"event_type":"MOVE","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","payload":{"from":{"x":0,"z":0},"to":{"x":100,"z":0},"movement_reason":"traversal","traversal_id":"test-1","arc_progress_from":0,"arc_progress_to":1,"arc_progress_denominator":8}}
 var forced_move := {"event_type":"MOVE","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","payload":{"from":{"x":100,"z":0},"to":{"x":100,"z":100},"movement_reason":"forced_knockback","traversal_id":"test-1","arc_progress_from":1,"arc_progress_to":1,"arc_progress_denominator":8}}
 check(compatibility.validate_experimental_traversal_move(flight_move.payload).ok and compatibility.validate_experimental_traversal_move(forced_move.payload).ok,"experimental flight and forced segment metadata accepted")
 var invalid_segment: Dictionary = forced_move.payload.duplicate(true)
 invalid_segment.arc_progress_to = 2
 check(not compatibility.validate_experimental_traversal_move(invalid_segment).ok,"forced segment cannot advance arc")
 applier.apply_event(flight_move)
 applier.apply_event(forced_move)
 applier.set_replay_time(1075,10)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(view.get_render_position_cm(1075).distance_to(Vector2(100,50)) < 0.01,"multi-move flight follows both validated segments")
 check(absf(view._model_holder.position.y - 0.35) < 0.001,"forced segment retains verified endpoint elevation")
 var segment_cp := {"tick":10,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"active","position_x_cm":100,"position_z_cm":100,"active_traversal":payload}]}
 applier.restore_checkpoint(initial,segment_cp,{})
 applier.rebuild_movement_presentation([start,flight_move,forced_move],3,segment_cp)
 applier.set_replay_time(1075,10)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(view.get_render_position_cm(1075).distance_to(Vector2(100,50)) < 0.01 and absf(view._model_holder.position.y - 0.35) < 0.001,"checkpoint seek reconstructs same segment-local position and elevation")
 var settling := {"traversal_id":"test-1","position":{"x":100,"z":100},"height_cm":35,"terminal_tick":10,"settle_tick":11,"recovery_until_tick":10,"reason":"death","outcome":"terminal_airborne","arc_height_cm":80,"arc_progress":1,"arc_progress_denominator":8}
 applier.apply_event({"event_type":"TRAVERSAL_INTERRUPTED","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","payload":settling})
 applier.apply_event({"event_type":"DEATH","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","payload":{"remaining_hp":0}})
 applier.set_replay_time(1025,10)
 check(absf(view._model_holder.position.y - 0.1875) < 0.001,"terminal death preserves flight-segment elevation until settle")
 applier.set_replay_time(1075,10)
 check(absf(view._model_holder.position.y - 0.35) < 0.001,"terminal forced segment holds endpoint elevation")
 var terminal_cp := {"tick":10,"combatant_states":[{"combatant_id":"hero","hp":0,"max_hp":100,"state":"dead","position_x_cm":100,"position_z_cm":100,"terminal_airborne":settling}]}
 applier.restore_checkpoint(initial,terminal_cp,{})
 applier.rebuild_movement_presentation([start,flight_move,forced_move],3,terminal_cp)
 applier.set_replay_time(1025,10)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(view.is_dead and view.get_render_position_cm(1025).distance_to(Vector2(50,0)) < 0.01 and absf(view._model_holder.position.y - 0.1875) < 0.001,"terminal checkpoint reconstructs same XYZ during settling")
 applier.set_replay_time(1100,11)
 check(absf(view._model_holder.position.y - 0.35) < 0.001,"terminal settle holds recorded height")
 var ended_alive: Dictionary = settling.duplicate(true)
 ended_alive.reason = "battle_ended"
 var ended_cp := {"tick":10,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"active","position_x_cm":100,"position_z_cm":100,"terminal_airborne":ended_alive}]}
 applier.restore_checkpoint(initial,ended_cp,{})
 applier.rebuild_movement_presentation([start,flight_move,forced_move],3,ended_cp)
 applier.set_replay_time(1025,10)
 actor = applier._combatants_by_id.hero
 view = actor.get_3d_visual()
 check(not view.is_dead and view.get_render_position_cm(1025).distance_to(Vector2(50,0)) < 0.01 and absf(view._model_holder.position.y - 0.1875) < 0.001,"battle-end survivor checkpoint reconstructs same settling XYZ")
 print("[TraversalPresentationFixture] checks=",checks," failures=",failures," scope=proposed-synthetic-contract")
 arena.free()
 surface.free()
 container.free()
 quit(0 if failures.is_empty() else 1)
