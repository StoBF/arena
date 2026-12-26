extends SceneTree
## Experimental, synthetic server export. Production loader remains fail-closed.
const Stage := preload("res://tests/presentation/TraversalStagedLoader.gd")
var failures: Array[String] = []
func check(condition: bool, message: String) -> void:
	if not condition:
		failures.append(message)
		push_error(message)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var package_path := OS.get_environment("ARENA_TRAVERSAL_PACKAGE")
	var synthetic: bool = package_path.is_empty()
	if synthetic:
		package_path = "res://../artifacts/distinct-arenas-20261118/traversal-natural-landing-synthetic.json"
	var source: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(package_path))
	var manifest: Dictionary = {}
	if synthetic:
		var baseline: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/navigation-room-replay/one_v_one-replay.json"))
		var initial: Dictionary = source.initial_state
		manifest = baseline.manifest.duplicate(true)
		for field: String in ["battle_uuid", "mode", "arena_id", "arena_version", "arena_checksum", "tick_rate", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "arena_schema_version", "anatomy_version", "zone_order", "sim_version", "engine_version", "snapshot_checksum", "seed_fingerprint"]:
			manifest[field] = initial.get(field)
		manifest.initial_state = initial.duplicate(true)
		manifest.required_capabilities = ["arena_traversal_v1"]
		manifest.event_count = source.events.size()
		manifest.checkpoint_ticks = [3]
		manifest.summary.battle_uuid = initial.battle_uuid
		manifest.summary.total_events = source.events.size()
		manifest.summary.total_ticks = 80
	else:
		manifest = source.manifest
	var loader := Stage.new()
	var package: Dictionary = loader.load_candidate(manifest, source.events, source.checkpoints)
	check(package.get("ok", false), "staging loader accepts natural server export: " + str(package.get("error", "")))
	if not package.get("ok", false):
		quit(1)
		return
	var checkpoint: Dictionary = {}
	var actor_id := ""
	for candidate: Dictionary in package.checkpoints:
		for state: Dictionary in candidate.get("combatant_states", []):
			if state.get("active_traversal") is Dictionary:
				checkpoint = candidate
				actor_id = str(state.combatant_id)
				break
		if not checkpoint.is_empty():
			break
	check(not checkpoint.is_empty() and actor_id != "", "persisted or synthetic airborne checkpoint present")
	if checkpoint.is_empty():
		quit(1)
		return
	var landing_tick := -1
	for event: Dictionary in package.events:
		if event.get("event_type") == "TRAVERSAL_LANDED" and event.get("actor_combatant_id") == actor_id and int(event.tick) > int(checkpoint.tick):
			landing_tick = int(event.tick)
			break
	check(landing_tick > int(checkpoint.tick), "authoritative landing follows checkpoint")
	if landing_tick < 0:
		quit(1)
		return
	var malformed: Dictionary = manifest.duplicate(true)
	malformed.initial_state.required_capabilities = []
	check(not loader.load_candidate(malformed, source.events, source.checkpoints).get("ok", false), "capability mismatch rejected")
	var wrong_map: Dictionary = manifest.duplicate(true)
	wrong_map.arena_id = "relay_station_v1"
	check(not loader.load_candidate(wrong_map, source.events, source.checkpoints).get("ok", false), "wrong arena rejected")
	var bad_events: Array = source.events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "MOVE" and event.payload.has("arc_progress_denominator"):
			event.payload.arc_progress_denominator = 0
			break
	check(not loader.load_candidate(manifest, bad_events, source.checkpoints).get("ok", false), "malformed MOVE arc rejected")
	bad_events = source.events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "MOVE" and event.payload.has("traversal_id"):
			event.payload.erase("traversal_id")
			event.payload.movement_reason = "engage"
			break
	check(not loader.load_candidate(manifest, bad_events, source.checkpoints).get("ok", false), "unmarked MOVE in flight rejected")
	bad_events = source.events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "TRAVERSAL_START":
			event.payload.link_id = "unknown_link"
			break
	check(not loader.load_candidate(manifest, bad_events, source.checkpoints).get("ok", false), "unknown checksum-bound link rejected")
	var bad_checkpoints: Array = source.checkpoints.duplicate(true)
	for candidate: Dictionary in bad_checkpoints:
		for state: Dictionary in candidate.combatant_states:
			if state.get("active_traversal") is Dictionary:
				state.active_traversal.progress = int(state.active_traversal.progress) + 2
	check(not loader.load_candidate(manifest, source.events, bad_checkpoints).get("ok", false), "checkpoint progress mismatch rejected")
	bad_checkpoints = source.checkpoints.duplicate(true)
	for candidate: Dictionary in bad_checkpoints:
		for state: Dictionary in candidate.combatant_states:
			if state.get("active_traversal") is Dictionary:
				state.erase("active_traversal")
	check(not loader.load_candidate(manifest, source.events, bad_checkpoints).get("ok", false), "checkpoint cannot omit airborne state")
	var arena: Node = load("res://scenes/combat/arenas/signal_ring_v1.tscn").instantiate()
	var surface := Control.new()
	var container := Control.new()
	var controller: Variant = load("res://scripts/combat_replay/CombatReplayController.gd").new()
	root.add_child(arena)
	root.add_child(surface)
	root.add_child(container)
	root.add_child(controller)
	controller.setup(surface, container, null, null, arena)
	controller._applier.set_experimental_traversal_enabled(true)
	controller.set_process(false)
	controller.load_replay_package(package)
	await process_frame
	controller.set_replay_speed(1.0)
	controller.play()
	var tick_ms: float = 1000.0 / float(manifest.tick_rate)
	var sample_ms: float = (float(checkpoint.tick) + 0.5) * tick_ms
	controller._process(sample_ms / 1000.0)
	controller.pause()
	var actor: Variant = controller._applier._combatants_by_id[actor_id].get_3d_visual()
	check(actor._hero_visual != null, "hero 3D model loaded without fallback")
	var sequential_xz: Vector2 = actor.get_render_position_cm(sample_ms)
	var sequential_y: float = actor._model_holder.position.y
	check(sequential_y > 0.0, "sequential airborne height")
	controller._process(0.5)
	check(is_equal_approx(controller._playback_time_ms, sample_ms), "pause freezes replay time")
	controller.seek_to_event_index(controller._events.size() - 1)
	controller.seek_to_event_index(int(checkpoint.seq_after) - 1)
	controller.set_replay_speed(0.5)
	controller.play()
	controller._process(tick_ms / 1000.0)
	controller.pause()
	actor = controller._applier._combatants_by_id[actor_id].get_3d_visual()
	check(actor.get_render_position_cm(sample_ms).distance_to(sequential_xz) < 0.01 and absf(actor._model_holder.position.y - sequential_y) < 0.0001, "backward airborne checkpoint seek and 0.5x replay match sequential XYZ")
	controller.set_replay_speed(2.0)
	controller.play()
	var after_landing_ms: float = (float(landing_tick) + 0.5) * tick_ms
	controller._process((after_landing_ms - sample_ms) / 2000.0)
	controller.pause()
	check(controller._playback_time_ms >= after_landing_ms and absf(actor._model_holder.position.y) < 0.0001, "2x playback reaches authoritative landing")
	print("[StagedTraversalController] failures=", failures, " source=", ("synthetic-shadow" if synthetic else "external-persisted-candidate"), " scope=test-only-loader")
	arena.free()
	surface.free()
	container.free()
	controller.free()
	quit(0 if failures.is_empty() else 1)
