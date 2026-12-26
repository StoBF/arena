extends SceneTree
## Exercises the production controller's checkpoint restore and backward seek.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
func _initialize() -> void:
 call_deferred("_run")
func _run() -> void:
 var arena: Node = Arena.instantiate()
 var surface := Control.new()
 var container := Control.new()
 root.add_child(arena)
 root.add_child(surface)
 root.add_child(container)
 var controller: Variant = load("res://scripts/combat_replay/CombatReplayController.gd").new()
 root.add_child(controller)
 controller.setup(surface,container,null,null,arena)
 var hero := {"combatant_id":"hero","team_id":"a","max_hp":100,"starting_hp":100,"spawn_x_cm":100,"spawn_z_cm":100}
 var initial := {"tick_rate":10,"arena_id":"signal_ring_v1","participants":[hero]}
 var first := {"event_type":"MOVE","tick":10,"time_ms":1000.0,"actor_combatant_id":"hero","facing_deg":0,"payload":{"from":{"x":100,"z":100},"to":{"x":120,"z":100},"movement_reason":"engage"}}
 var later := {"event_type":"DECISION_BLOCKED","tick":11,"time_ms":1100.0,"payload":{}}
 var cp := {"tick":10,"seq_after":1,"combatant_states":[{"combatant_id":"hero","hp":100,"max_hp":100,"state":"moving","position_x_cm":120,"position_z_cm":100,"facing_deg":0}]}
 controller.load_replay_package({"ok":true,"initial_state":initial,"events":[first,later],"checkpoints":[cp],"summary":{"total_ticks":11}})
 controller.seek_to_event_index(0)
 var initial_view: Variant = controller._applier._combatants_by_id.hero
 var sequential: Vector2 = initial_view.get_render_position_cm(1000)
 controller.seek_to_event_index(1)
 controller.seek_to_event_index(0)
 var restored: Variant = controller._applier._combatants_by_id.hero
 var after_seek: Vector2 = restored.get_render_position_cm(1000)
 var state_ok: bool = restored.position_cm == Vector2(120,100)
 var view_ok: bool = restored.get_3d_visual().get_render_position_cm(1000) == sequential
 var passed: bool = sequential == Vector2(100,100) and after_seek == sequential and state_ok and view_ok
 print("[CheckpointMovementController] passed=",passed," sequential=",sequential," seek=",after_seek," endpoint=",restored.position_cm)
 controller.free()
 arena.free()
 surface.free()
 container.free()
 quit(0 if passed else 1)
