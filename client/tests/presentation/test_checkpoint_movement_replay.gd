extends SceneTree
## Synthetic checkpoint regression exercises production applier presentation.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
var checks := 0
var failures: Array[String] = []
func check(v: bool, label: String) -> void:
 checks += 1
 if not v:
  failures.append(label)
  push_error(label)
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
 var hero := {"combatant_id":"hero","team_id":"a","max_hp":100,"starting_hp":100,"spawn_x_cm":100,"spawn_z_cm":100}
 var initial := {"tick_rate":10,"arena_id":"signal_ring_v1","participants":[hero]}
 var event := {"event_type":"MOVE","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","facing_deg":0,"payload":{"from":{"x":100,"z":100},"to":{"x":120,"z":100},"movement_reason":"engage"}}
 var cp := {"tick":10,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"moving","position_x_cm":120,"position_z_cm":100,"facing_deg":0}]}
 applier.reset_replay(initial,{})
 await process_frame
 applier.apply_event(event)
 applier.set_replay_time(1000,10)
 var actor: Variant = applier._combatants_by_id.hero
 var sequential_start: Vector2 = actor.get_render_position_cm(1000)
 applier.set_replay_time(1050,10)
 var sequential_middle: Vector2 = actor.get_render_position_cm(1050)
 check(sequential_start == Vector2(100,100),"sequential starts at event origin")
 check(sequential_middle == Vector2(110,100),"sequential midpoint")
 applier.restore_checkpoint(initial,cp,{})
 applier.rebuild_movement_presentation([event],1,cp)
 applier.set_replay_time(1000,10)
 actor = applier._combatants_by_id.hero
 check(actor.position_cm == Vector2(120,100),"checkpoint gameplay position stays server endpoint")
 check(actor.get_render_position_cm(1000) == sequential_start,"seek and playback start agree")
 check(actor.get_3d_visual().get_render_position_cm(1000) == sequential_start,"3D seek starts at same authoritative segment origin")
 applier.set_replay_time(1050,10)
 check(actor.get_render_position_cm(1050) == sequential_middle,"seek and playback midpoint agree")
 check(actor.get_3d_visual().get_render_position_cm(1050) == sequential_middle,"3D seek follows same segment midpoint")
 applier.set_replay_time(1050,10)
 check(actor.get_render_position_cm(1050) == sequential_middle,"pause holds position")
 applier.set_replay_time(1000,10)
 check(actor.get_render_position_cm(1000) == sequential_start,"backwards time follows same segment")
 applier.set_replay_time(1100,11)
 check(actor.get_render_position_cm(1100) == Vector2(120,100),"interval ends at server endpoint")
 # New arenas ignore planned detour points; legacy arenas retain their paths.
 var path_event: Dictionary = event.duplicate(true)
 path_event.payload.to = {"x":200,"z":100}
 path_event.payload.path_waypoints = [{"x":125,"z":125}]
 var path_cp: Dictionary = cp.duplicate(true)
 path_cp.combatant_states[0].position_x_cm = 200
 var old_initial: Dictionary = initial.duplicate(true)
 old_initial.arena_id = "arena_skirmish_v2"
 applier.reset_replay(old_initial,{})
 applier.apply_event(path_event)
 applier.set_replay_time(1025,10)
 actor = applier._combatants_by_id.hero
 var path_position: Vector2 = actor.get_render_position_cm(1025)
 applier.restore_checkpoint(old_initial,path_cp,{})
 applier.rebuild_movement_presentation([path_event],1,path_cp)
 applier.set_replay_time(1025,10)
 actor = applier._combatants_by_id.hero
 check(actor.get_render_position_cm(1025).distance_to(path_position) < 0.001,"legacy waypoint interpolation survives checkpoint")
 var snap := {"event_type":"ATTACK_START","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","position_x_cm":120,"position_z_cm":100,"payload":{"attack_type":"basic"}}
 applier.restore_checkpoint(initial,cp,{})
 applier.rebuild_movement_presentation([event,snap],2,cp)
 applier.set_replay_time(1000,10)
 actor = applier._combatants_by_id.hero
 check(actor.get_render_position_cm(1000) == Vector2(120,100),"later authoritative snap cancels reconstructed motion")
 # Two distinct displacements in the same tick follow both sides of the
 # corner, including when the second event is a forced knockback.
 var forced := {"event_type":"MOVE","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","facing_deg":90,"payload":{"from":{"x":120,"z":100},"to":{"x":120,"z":120},"movement_reason":"forced_knockback","movement_intent":"forced"}}
 var corner_cp: Dictionary = cp.duplicate(true)
 corner_cp.combatant_states[0].position_z_cm = 120
 applier.reset_replay(initial,{})
 applier.apply_event(event)
 applier.apply_event(forced)
 applier.set_replay_time(1000,10)
 actor = applier._combatants_by_id.hero
 check(actor.get_render_position_cm(1000) == Vector2(100,100),"same-tick chain has no instantaneous jump")
 check(actor.get_3d_visual()._current_logical_action == "knockback","same-tick forced movement keeps hit reaction")
 applier.set_replay_time(1050,10)
 check(actor.get_render_position_cm(1050) == Vector2(120,100),"same-tick path visits actual corner")
 applier.set_replay_time(1075,10)
 var corner_position: Vector2 = actor.get_render_position_cm(1075)
 check(corner_position == Vector2(120,110),"same-tick path follows second segment")
 applier.restore_checkpoint(initial,corner_cp,{})
 applier.rebuild_movement_presentation([event,forced],2,corner_cp)
 applier.set_replay_time(1075,10)
 actor = applier._combatants_by_id.hero
 check(actor.get_render_position_cm(1075) == corner_position,"checkpoint reconstructs both same-tick segments")
 var tiny_first: Dictionary = event.duplicate(true)
 tiny_first.payload.to = {"x":101,"z":100}
 var tiny_forced: Dictionary = forced.duplicate(true)
 tiny_forced.payload.from = {"x":101,"z":100}
 tiny_forced.payload.to = {"x":101,"z":120}
 applier.reset_replay(initial,{})
 applier.apply_event(tiny_first)
 applier.apply_event(tiny_forced)
 applier.set_replay_time(1050,10)
 actor = applier._combatants_by_id.hero
 check(absf(actor.get_render_position_cm(1050).x - 101.0) < 0.001,"one-centimeter corner is not removed")
 check(actor.get_3d_visual()._current_logical_action == "knockback","small first segment preserves forced reaction")
 print("[CheckpointMovementReplay] checks=",checks," failures=",failures)
 arena.free()
 surface.free()
 container.free()
 quit(0 if failures.is_empty() else 1)
