extends SceneTree

const GeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")
const OrientationScript := preload("res://scripts/presentation/HeroModelOrientation.gd")
const MapperScript := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var ApplierScript: GDScript

var _failures: Array[String] = []


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	# --script parses before autoload registration; normal scenes load these
	# production visual dependencies after ClientSettings is available.
	ApplierScript = load("res://scripts/combat_replay/CombatEventApplier.gd")
	_test_facing_contract()
	_test_camera_geometry()
	_test_animation_policy()
	await _test_persisted_replay_3d()
	if not _failures.is_empty():
		for failure: String in _failures:
			push_error("[ReplayPresentation] %s" % failure)
		quit(1)
		return
	print("[ReplayPresentation] PASS facing/camera/animation/3d-replay")
	quit(0)


func _test_facing_contract() -> void:
	# The server's X/Z contract is 0°=+X, 90°=+Z, 180°=-X, 270°=-Z.
	var expected := [Vector3.RIGHT, Vector3.BACK, Vector3.LEFT, Vector3.FORWARD]
	for index: int in range(4):
		var direction := GeometryScript.server_facing_to_world_direction(float(index * 90))
		if direction.distance_to(expected[index]) > 0.0001:
			_failures.append("facing cardinal %d mismatch got=%s expected=%s" % [index * 90, str(direction), str(expected[index])])
	for angle: float in [45.0, 135.0, 225.0, 315.0]:
		var direction := GeometryScript.server_facing_to_world_direction(angle)
		if abs(direction.length() - 1.0) > 0.0001 or abs(direction.y) > 0.0001:
			_failures.append("facing diagonal is not normalized angle=%s" % angle)
	var actor := Node3D.new()
	OrientationScript.face_world_direction(actor, Vector3.RIGHT)
	if abs(rad_to_deg(actor.rotation.y) + 90.0) > 0.001:
		_failures.append("Godot forward contract does not map yaw 0 to -Z")
	actor.free()


func _test_camera_geometry() -> void:
	var cases: Array = [
		[AABB(Vector3(-0.3, 0.0, -0.2), Vector3(0.6, 1.0, 0.4))],
		[AABB(Vector3(-0.5, 0.0, -0.3), Vector3(1.0, 2.5, 0.6))],
		[AABB(Vector3(-2.0, 0.0, -0.4), Vector3(4.0, 1.4, 0.8))],
		[AABB(Vector3(-0.5, 0.0, -0.3), Vector3(1.0, 1.8, 0.6)), AABB(Vector3(2.0, 0.0, 1.0), Vector3(1.0, 1.8, 0.6))],
		[AABB(Vector3(0.0, 0.0, 0.0), Vector3(8.0, 1.8, 6.0))],
		[],
	]
	for index: int in range(cases.size()):
		var frame: Dictionary = GeometryScript.calculate_camera_frame(cases[index])
		if not GeometryScript.is_valid_camera_frame(frame):
			_failures.append("camera frame invalid case=%d" % index)
		if frame.get("distance", 0.0) <= 0.0 or frame.get("far", 0.0) <= frame.get("near", 0.0):
			_failures.append("camera clip range invalid case=%d" % index)
		var repeated: Dictionary = GeometryScript.calculate_camera_frame(cases[index])
		if abs(float(frame.get("distance", 0.0)) - float(repeated.get("distance", 0.0))) > 0.000001:
			_failures.append("camera frame is not deterministic case=%d" % index)


func _test_animation_policy() -> void:
	var mapper := MapperScript.new()
	for action: String in ["idle", "run", "walk", "skill_cast_loop", "stun_idle"]:
		if not mapper.action_loops(action):
			_failures.append("loop policy missing action=%s" % action)
	for action: String in ["attack", "cast", "hit", "dodge", "death", "basic_attack"]:
		if mapper.action_loops(action):
			_failures.append("one-shot policy incorrectly loops action=%s" % action)
	if not mapper.action_is_terminal("death"):
		_failures.append("death is not terminal")
	if str(mapper.action_policy("hit").get("fallback", "")) == "":
		_failures.append("missing-animation fallback not declared")


func _test_persisted_replay_3d() -> void:
	var package_path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if package_path.is_empty() or not FileAccess.file_exists(package_path):
		_failures.append("ARENA_REPLAY_PACKAGE_JSON is missing")
		return
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(package_path))
	if not (source is Dictionary):
		_failures.append("persisted replay package is not a dictionary")
		return
	var package: Dictionary = source
	var arena_scene: PackedScene = load("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn") as PackedScene
	if arena_scene == null:
		_failures.append("Arena_Skirmish_V2 scene missing")
		return
	var arena: Node = arena_scene.instantiate()
	get_root().add_child(arena)
	var surface := Control.new()
	surface.size = Vector2(1440, 900)
	var container := Control.new()
	get_root().add_child(surface)
	get_root().add_child(container)
	var applier: RefCounted = ApplierScript.new()
	applier.configure(surface, container, null, null, arena)
	applier.reset_replay(package.get("manifest", {}).get("initial_state", package.get("initial_state", {})), package.get("manifest", {}).get("world_bounds_cm", package.get("world_bounds_cm", {})))
	await process_frame
	var bounds: Array = applier.get_presentation_bounds_world()
	var initial_state: Dictionary = package.get("manifest", {}).get("initial_state", {}) as Dictionary
	var expected_count: int = int(initial_state.get("participants", []).size())
	if bounds.size() != expected_count:
		_failures.append("3D participant bounds count mismatch got=%d expected=%d" % [bounds.size(), expected_count])
	for event: Dictionary in package.get("events", []):
		applier.apply_event(event)
	await process_frame
	var final_bounds: Array = applier.get_presentation_bounds_world()
	if final_bounds.is_empty():
		_failures.append("no final presentation bounds")
	for bound: AABB in final_bounds:
		if bound.size.y < 1.0 or bound.position.y < -0.01:
			_failures.append("model ground/height bound invalid %s" % str(bound))
	for snapshot: Dictionary in applier.get_all_combatant_snapshots():
		if bool(snapshot.get("is_dead", false)):
			continue
	var frame := GeometryScript.calculate_camera_frame(final_bounds)
	if not GeometryScript.is_valid_camera_frame(frame):
		_failures.append("persisted replay camera frame invalid")
	arena.free()
	surface.free()
	container.free()
