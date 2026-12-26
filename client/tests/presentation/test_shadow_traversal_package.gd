extends SceneTree
## Server shadow export only: never enables traversal on the production loader.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
var failed := false

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var path := OS.get_environment("ARENA_TRAVERSAL_FIXTURE")
	var input := FileAccess.open(path, FileAccess.READ)
	if input == null:
		push_error("Cannot open traversal shadow fixture")
		quit(1)
		return
	var package: Variant = JSON.parse_string(input.get_as_text())
	if not package is Dictionary or not package.get("events") is Array or not package.get("checkpoints") is Array or package.checkpoints.is_empty():
		push_error("Malformed traversal shadow fixture")
		quit(1)
		return
	var arena := Arena.instantiate()
	var surface := Control.new()
	var container := Control.new()
	root.add_child(arena)
	root.add_child(surface)
	root.add_child(container)
	var applier: Variant = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
	applier.configure(surface, container, null, null, arena)
	applier.set_experimental_traversal_enabled(true)
	applier.reset_replay(package.initial_state, {})
	await process_frame
	var terminal: Dictionary = {}
	var contract_valid := true
	var compatibility: Variant = load("res://scripts/combat_replay/ReplayCompatibility.gd")
	for event: Dictionary in package.events:
		if str(event.get("event_type", "")).begins_with("TRAVERSAL_"):
			contract_valid = contract_valid and bool(compatibility.validate_experimental_traversal(str(event.event_type), event.get("payload", {})).get("ok", false))
		elif event.get("event_type") == "MOVE" and event.get("payload", {}).has("traversal_id"):
			contract_valid = contract_valid and bool(compatibility.validate_experimental_traversal_move(event.payload).get("ok", false))
		applier.set_replay_time(float(event.get("time_ms", 0)), int(event.get("tick", 0)))
		applier.apply_event(event)
		if event.get("event_type") == "TRAVERSAL_INTERRUPTED" and event.get("payload", {}).get("outcome") == "terminal_airborne":
			terminal = event
	if terminal.is_empty():
		push_error("Shadow fixture missing terminal")
		quit(1)
		return
	var actor_id := str(terminal.actor_combatant_id)
	var payload: Dictionary = terminal.payload
	var tick_ms: float = 1000.0 / float(package.initial_state.tick_rate)
	var sample_ms: float = (float(payload.terminal_tick) + (0.5 if int(payload.settle_tick) > int(payload.terminal_tick) else 0.0)) * tick_ms
	applier.set_replay_time(sample_ms, int(payload.terminal_tick))
	var view: Variant = applier._combatants_by_id[actor_id].get_3d_visual()
	var sequential_position: Vector2 = view.get_render_position_cm(sample_ms)
	var sequential_height: float = view._model_holder.position.y
	var checkpoint: Dictionary = package.checkpoints.back()
	applier.restore_checkpoint(package.initial_state, checkpoint, {})
	applier.rebuild_movement_presentation(package.events, package.events.size(), checkpoint)
	applier.set_replay_time(sample_ms, int(payload.terminal_tick))
	view = applier._combatants_by_id[actor_id].get_3d_visual()
	var sought_position: Vector2 = view.get_render_position_cm(sample_ms)
	var sought_height: float = view._model_holder.position.y
	var equal: bool = sequential_position.distance_to(sought_position) < 0.01 and absf(sequential_height - sought_height) < 0.0001
	var settled_height: float = float(payload.height_cm) * 0.01
	applier.set_replay_time(float(payload.settle_tick) * tick_ms, int(payload.settle_tick))
	var settles: bool = absf(view._model_holder.position.y - settled_height) < 0.0001
	print("[ShadowTraversalPackage] scope=", package.get("scope", "synthetic"), " contract_valid=", contract_valid, " equal=", equal, " settles=", settles, " sequential=", sequential_position, "/", sequential_height, " seek=", sought_position, "/", sought_height)
	arena.free()
	surface.free()
	container.free()
	quit(0 if contract_valid and equal and settles else 1)
