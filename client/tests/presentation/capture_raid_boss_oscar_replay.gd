extends SceneTree

## Render-capable evidence runner for the real persisted Boss #1 replay.  It
## uses the production loader, replay controller and arena scene; only capture
## selection is test-owned.

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const ReplayControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")
const ArenaScene := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")

var _failures: Array[String] = []
var _capture_dir := ""
var _capture_states: Array[Dictionary] = []
var _boss_combatant_id := ""


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var output_dir: String = OS.get_environment("ARENA_BOSS_RENDER_DIR")
	_expect(output_dir != "", "ARENA_BOSS_RENDER_DIR is provided")
	_capture_dir = ProjectSettings.globalize_path("user://raid-boss-oscar-render")
	DirAccess.make_dir_absolute(_capture_dir)
	print("[RaidBossOscarRender] capture_dir=%s requested_artifact_dir=%s" % [_capture_dir, output_dir])
	var package := _load_package()
	if package.is_empty():
		_finish()
		return
	var viewport := SubViewport.new()
	viewport.name = "RaidBossEvidenceViewport"
	viewport.size = Vector2i(1280, 720)
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	viewport.transparent_bg = false
	var display := SubViewportContainer.new()
	display.name = "RaidBossEvidenceDisplay"
	display.size = Vector2(1280, 720)
	display.stretch = true
	get_root().add_child(display)
	display.add_child(viewport)
	var arena: Node = ArenaScene.instantiate()
	viewport.add_child(arena)
	var surface := Control.new()
	surface.size = Vector2(1280, 720)
	var container := Control.new()
	get_root().add_child(surface)
	get_root().add_child(container)
	var controller: Node = ReplayControllerScript.new()
	get_root().add_child(controller)
	arena.set("presentation_labels_visible", true)
	controller.call("setup", surface, container, null, null, arena)
	controller.call("load_replay_package", package)
	for _frame in range(8):
		await process_frame
	var boss: Dictionary = _participant_by_actor_type(package, "raid_boss")
	var hero: Dictionary = _participant_by_actor_type(package, "player_hero")
	var events: Array = package.get("events", []) as Array
	var boss_id: String = str(boss.get("combatant_id", ""))
	var hero_id: String = str(hero.get("combatant_id", ""))
	_boss_combatant_id = boss_id
	_expect(boss_id != "" and hero_id != "", "persisted package contains raid boss and hero")
	var applier: Variant = controller.get("_applier")
	var root_3d: Node = applier.get("_combatant_root_3d") as Node if applier != null else null
	var boss_node: Node3D = _find_combatant(root_3d, boss_id) as Node3D
	var hero_node: Node3D = _find_combatant(root_3d, hero_id) as Node3D
	_expect(boss_node != null and hero_node != null, "production replay spawned both comparison subjects")
	await _capture(viewport, "01-idle.png", "idle", arena, applier)
	var move_index: int = _event_index(events, "MOVE", boss_id)
	var attack_index: int = _event_index_any_actor(events, "ATTACK")
	var damage_index: int = _event_index_any_actor(events, "DAMAGE")
	var death_index: int = _event_index(events, "DEATH", boss_id)
	_expect(move_index >= 0 and attack_index >= 0 and damage_index >= 0 and death_index >= 0, "fixture contains move/attack/hit/death lifecycle evidence")
	await _seek_capture(controller, arena, applier, move_index, viewport, "02-move.png", "move")
	await _seek_capture(controller, arena, applier, attack_index, viewport, "03-attack.png", "attack")
	await _seek_capture(controller, arena, applier, damage_index, viewport, "04-hit.png", "hit")
	await _seek_capture(controller, arena, applier, death_index, viewport, "05-death.png", "death")
	if boss_node != null and hero_node != null:
		var boss_bounds: AABB = boss_node.call("get_visual_bounds_world") as AABB
		var hero_bounds: AABB = hero_node.call("get_visual_bounds_world") as AABB
		var labels: Dictionary = applier.call("get_presentation_label_layout_snapshot") as Dictionary
		var camera: Dictionary = arena.call("get_presentation_readability_diagnostics") as Dictionary if arena.has_method("get_presentation_readability_diagnostics") else {}
		var evidence := {
			"result": "PASS" if _failures.is_empty() else "FAIL",
			"boss_bounds": {"height_m": boss_bounds.size.y, "ground_y": boss_bounds.position.y},
			"hero_bounds": {"height_m": hero_bounds.size.y, "ground_y": hero_bounds.position.y},
			"boss_to_hero_height_ratio": boss_bounds.size.y / maxf(0.01, hero_bounds.size.y),
			"labels": labels,
			"camera": camera,
			"captures": _capture_states.duplicate(true),
		}
		evidence["capture_dir"] = _capture_dir
		FileAccess.open(_capture_dir.path_join("render-diagnostics.json"), FileAccess.WRITE).store_string(JSON.stringify(evidence, "\t") + "\n")
	controller.free()
	arena.free()
	viewport.free()
	display.free()
	surface.free()
	container.free()
	await process_frame
	_finish()


func _load_package() -> Dictionary:
	var path: String = OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	_expect(path != "" and FileAccess.file_exists(path), "persisted replay package exists")
	if path == "" or not FileAccess.file_exists(path):
		return {}
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	_expect(source is Dictionary, "persisted replay package parses")
	if not (source is Dictionary):
		return {}
	var raw: Dictionary = source
	var package: Dictionary = LoaderScript.new().load_replay_package(raw.get("manifest", {}), raw.get("events", []), raw.get("checkpoints", []))
	_expect(bool(package.get("ok", false)), "production CombatReplayLoader accepts package")
	return package if bool(package.get("ok", false)) else {}


func _participant_by_actor_type(package: Dictionary, actor_type: String) -> Dictionary:
	for participant: Dictionary in package.get("initial_state", {}).get("participants", []):
		if str(participant.get("snapshot_diagnostics", {}).get("actor_type", "")) == actor_type:
			return participant
	return {}


func _event_index(events: Array, event_type: String, actor_id: String) -> int:
	for index in range(events.size()):
		var event: Dictionary = events[index]
		if str(event.get("event_type", "")) == event_type and str(event.get("actor_combatant_id", "")) == actor_id:
			return index
	return -1


func _event_index_any_actor(events: Array, event_type: String) -> int:
	for index in range(events.size()):
		if str((events[index] as Dictionary).get("event_type", "")) == event_type:
			return index
	return -1


func _seek_capture(controller: Node, arena: Node, applier: Variant, index: int, viewport: SubViewport, filename: String, label: String) -> void:
	if index < 0:
		return
	controller.call("seek_to_event_index", index)
	await process_frame
	# The production controller frames during application; request the same
	# current authoritative focus immediately for an evidence capture.
	if arena.has_method("frame_combatants") and applier != null:
		var focused: Dictionary = applier.call("get_presentation_focus_bounds_world") as Dictionary
		arena.call("frame_combatants", focused.get("bounds", []), true, focused)
		applier.call("refresh_layouts")
	await process_frame
	await _capture(viewport, filename, label, arena, applier)


func _capture(viewport: SubViewport, filename: String, label: String, arena: Node, applier: Variant) -> void:
	# The headless compatibility backend does not always emit
	# RenderingServer.frame_post_draw. Two normal frames still advance the
	# SubViewport render target and keep this evidence runner non-blocking.
	await process_frame
	await process_frame
	var pixel_capture_available := DisplayServer.get_name().to_lower() != "headless"
	var image: Image = null
	var result: Error = OK
	var path := _capture_dir.path_join(filename)
	if pixel_capture_available:
		var texture: ViewportTexture = viewport.get_texture()
		image = texture.get_image() if texture != null else null
		if image == null:
			_expect(false, "%s frame has an available render texture" % label)
			return
		result = image.save_png(path)
		_expect(result == OK and FileAccess.file_exists(path) and image.get_width() > 0 and image.get_height() > 0, "%s frame is captured" % label)
	else:
		# Godot's dummy headless renderer deliberately has no framebuffer.  The
		# remainder of this runner still validates the real production scene,
		# action focus, bounds and labels; displayed OpenGL runs provide PNG proof.
		print("[RaidBossOscarRender] headless_validate=%s framebuffer=unavailable" % label)
	var focus: Dictionary = applier.call("get_presentation_focus_snapshot") as Dictionary if applier != null else {}
	var frame: Dictionary = arena.call("get_presentation_camera_frame") as Dictionary if arena.has_method("get_presentation_camera_frame") else {}
	var labels: Dictionary = applier.call("get_presentation_label_layout_snapshot") as Dictionary if applier != null else {}
	if label == "attack":
		_expect(int(labels.get("entry_count", 0)) == 2, "action frame requests labels for boss and target")
		_expect(int(labels.get("visible_count", 0)) == 2 and int(labels.get("overlap_count", 0)) == 0, "action labels are both readable without overlap")
		_assert_boss_bounds_in_safe_view(arena, applier)
	_capture_states.append({"label": label, "file": filename, "focus": focus, "frame": frame, "labels": labels, "pixel_capture": pixel_capture_available})
	if pixel_capture_available:
		print("[RaidBossOscarRender] capture=%s size=%dx%d result=%d" % [path, image.get_width(), image.get_height(), result])


func _assert_boss_bounds_in_safe_view(arena: Node, applier: Variant) -> void:
	if applier == null:
		_expect(false, "action frame has a replay applier")
		return
	var root_3d: Node = applier.get("_combatant_root_3d") as Node
	var boss: Node3D = _find_combatant(root_3d, _boss_combatant_id) as Node3D
	var camera: Camera3D = arena.get_node_or_null("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
	_expect(boss != null and camera != null, "action frame exposes boss and camera")
	if boss == null or camera == null or not boss.has_method("get_visual_bounds_world"):
		return
	var bounds: AABB = boss.call("get_visual_bounds_world") as AABB
	var end := bounds.end
	var viewport_size := Vector2(camera.get_viewport().size) if camera.get_viewport() != null else Vector2(1280.0, 720.0)
	var safe := Rect2(Vector2(18.0, 18.0), viewport_size - Vector2(36.0, 36.0))
	var all_visible := true
	for x: float in [bounds.position.x, end.x]:
		for y: float in [bounds.position.y, end.y]:
			for z: float in [bounds.position.z, end.z]:
				var point := Vector3(x, y, z)
				var screen := camera.unproject_position(point)
				all_visible = all_visible and not camera.is_position_behind(point) and safe.has_point(screen)
	_expect(all_visible, "action camera keeps every boss visual-bound corner inside its safe viewport")


func _find_combatant(node: Node, combatant_id: String) -> Node:
	if node == null:
		return null
	if str(node.get("combatant_id")) == combatant_id:
		return node
	for child: Node in node.get_children():
		var found: Node = _find_combatant(child, combatant_id)
		if found != null:
			return found
	return null


func _expect(condition: bool, label: String) -> void:
	if not condition:
		_failures.append(label)


func _finish() -> void:
	if not _failures.is_empty():
		for failure: String in _failures:
			push_error("[RaidBossOscarRender] %s" % failure)
		quit(1)
		return
	print("[RaidBossOscarRender] PASS")
	quit(0)
