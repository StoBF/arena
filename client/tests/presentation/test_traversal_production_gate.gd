extends SceneTree
## Real PG/auth replay plus adversarial mutations; uses production loader.
var failures: Array[String] = []
var checks := 0
func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var path := OS.get_environment("ARENA_TRAVERSAL_PACKAGE")
	var source: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var loader: Variant = load("res://scripts/combat_replay/CombatReplayLoader.gd").new()
	var original: Dictionary = source.manifest
	var events: Array = source.events
	var checkpoints: Array = source.checkpoints
	check(loader.load_replay_package(original, events, checkpoints).get("ok", false), "valid persisted traversal accepted")
	var manifest: Dictionary = original.duplicate(true)
	manifest.initial_state.required_capabilities = []
	check(not loader.load_replay_package(manifest, events, checkpoints).get("ok", false), "manifest capability mismatch rejected")
	manifest = original.duplicate(true)
	manifest.required_capabilities = ["unknown_v1"]
	manifest.initial_state.required_capabilities = ["unknown_v1"]
	check(not loader.load_replay_package(manifest, events, checkpoints).get("ok", false), "unknown mandatory capability rejected")
	manifest = original.duplicate(true)
	manifest.erase("required_capabilities")
	manifest.initial_state.erase("required_capabilities")
	check(not loader.load_replay_package(manifest, events, checkpoints).get("ok", false), "stripped capability rejected")
	manifest = original.duplicate(true)
	manifest.event_count = int(manifest.event_count) + 1
	check(not loader.load_replay_package(manifest, events, checkpoints).get("ok", false), "event count mismatch rejected")
	var bad_events: Array = events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "MOVE" and event.payload.has("traversal_id"):
			event.payload.arc_progress_denominator = 0
			break
	check(not loader.load_replay_package(original, bad_events, checkpoints).get("ok", false), "invalid progress rejected")
	bad_events = events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "TRAVERSAL_START":
			event.payload.link_id = "not_authored"
			break
	check(not loader.load_replay_package(original, bad_events, checkpoints).get("ok", false), "unauthored link rejected")
	bad_events = events.duplicate(true)
	for event: Dictionary in bad_events:
		if event.event_type == "MOVE" and event.payload.has("traversal_id"):
			event.payload.erase("traversal_id")
			event.payload.movement_reason = "engage"
			break
	check(not loader.load_replay_package(original, bad_events, checkpoints).get("ok", false), "unmarked airborne MOVE rejected")
	var bad_checkpoints: Array = checkpoints.duplicate(true)
	for cp: Dictionary in bad_checkpoints:
		for state: Dictionary in cp.combatant_states:
			if state.get("active_traversal") is Dictionary:
				state.active_traversal.progress = int(state.active_traversal.progress) + 2
	check(not loader.load_replay_package(original, events, bad_checkpoints).get("ok", false), "checkpoint progress mismatch rejected")
	bad_checkpoints = checkpoints.duplicate(true)
	for cp: Dictionary in bad_checkpoints:
		for state: Dictionary in cp.combatant_states:
			if state.get("active_traversal") is Dictionary:
				state.erase("active_traversal")
	check(not loader.load_replay_package(original, events, bad_checkpoints).get("ok", false), "omitted airborne checkpoint rejected")
	bad_checkpoints = checkpoints.duplicate(true)
	var saved_active := {}
	for cp: Dictionary in bad_checkpoints:
		for state: Dictionary in cp.combatant_states:
			if state.get("active_traversal") is Dictionary:
				saved_active = state.active_traversal.duplicate(true)
	for state: Dictionary in bad_checkpoints.back().combatant_states:
		if state.get("combatant_id") == "a-0-hero-1":
			state.active_traversal = saved_active
	check(not loader.load_replay_package(original, events, bad_checkpoints).get("ok", false), "spurious active checkpoint rejected")
	var legacy: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/navigation-room-replay/one_v_one-replay.json"))
	check(loader.load_replay_package(legacy.manifest, legacy.events, legacy.checkpoints).get("ok", false), "legacy persisted PvP accepted")
	var raid: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/closed-test/journey-03/client-a/raid-replay.json"))
	check(loader.load_replay_package(raid.manifest, raid.events, raid.checkpoints).get("ok", false), "legacy Warden raid accepted")
	print("[TraversalProductionGate] checks=", checks, " failures=", failures)
	quit(0 if failures.is_empty() else 1)
