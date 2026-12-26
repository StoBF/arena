extends SceneTree

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const ApplierScript := preload("res://scripts/combat_replay/CombatEventApplier.gd")
const LayerScript := preload("res://scripts/combat_replay/CombatProjectileLayer.gd")

var _failures: Array[String] = []


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if path.is_empty() or not FileAccess.file_exists(path):
		_failures.append("missing package")
	else:
		var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
		if not (source is Dictionary):
			_failures.append("package is not a dictionary")
		else:
			await _validate_package(source as Dictionary)
	if _failures.is_empty():
		print("[ReplayProjectilesPersisted] PASS")
		quit(0)
		return
	for failure: String in _failures:
		push_error("[ReplayProjectilesPersisted] %s" % failure)
	quit(1)


func _validate_package(source: Dictionary) -> void:
	var package: Dictionary = LoaderScript.new().load_replay_package(
		source.get("manifest", {}), source.get("events", []), source.get("checkpoints", [])
	)
	if not bool(package.get("ok", false)):
		_failures.append("loader rejected package: %s" % package.get("error", "unknown"))
		return
	var arena_scene: PackedScene = load("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn") as PackedScene
	if arena_scene == null:
		_failures.append("arena scene missing")
		return
	var arena: Node = arena_scene.instantiate()
	get_root().add_child(arena)
	var surface := Control.new()
	surface.size = Vector2(1200, 800)
	var combatants := Control.new()
	get_root().add_child(surface)
	get_root().add_child(combatants)
	var layer := LayerScript.new()
	get_root().add_child(layer)
	var applier := ApplierScript.new()
	applier.configure(surface, combatants, layer, null, arena)
	applier.reset_replay(package.get("initial_state", {}), package.get("world_bounds_cm", {}))
	var events: Array = package.get("events", [])
	var spawn_count: int = 0
	var terminal_count: int = 0
	for event: Dictionary in events:
		var event_type: String = str(event.get("event_type", ""))
		if event_type == "PROJECTILE_SPAWNED":
			spawn_count += 1
		elif event_type in ["PROJECTILE_IMPACT", "PROJECTILE_BLOCKED"]:
			terminal_count += 1
		applier.apply_event(event)
	var snapshot: Dictionary = layer.get_registry_snapshot()
	if spawn_count > 0 and terminal_count > 0 and int(snapshot.get("flight_count", -1)) != 0:
		_failures.append("persisted package left active projectile registry")
	if events.size() > 4:
		applier.reset_replay(package.get("initial_state", {}), package.get("world_bounds_cm", {}))
		applier.set_replay_time(float(events[int(events.size() / 2)].get("time_ms", 0.0)), int(events[int(events.size() / 2)].get("tick", 0)))
		applier.rebuild_projectile_visuals(events, int(events.size() / 2))
		var seek_snapshot: Dictionary = layer.get_registry_snapshot()
		if int(seek_snapshot.get("flight_count", 0)) < 0:
			_failures.append("seek registry unavailable")
	print("[ReplayProjectilesPersisted] spawns=%d terminals=%d" % [spawn_count, terminal_count])
	arena.queue_free()
	surface.queue_free()
	combatants.queue_free()
	layer.queue_free()
	await process_frame
