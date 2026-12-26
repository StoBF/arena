extends SceneTree
## Explicit synthetic actual-rig controls, never rows in the server recording.
## Native-cycle contact samples use the unchanged A1.6 sampler at fixed world
## coordinates. The severe control compares direct hit->knockdown presentation.

const CONTACT_NAMES := ["root", "pelvis", "foot_l", "ball_l", "ball_leaf_l", "foot_r", "ball_r", "ball_leaf_r"]
const RECORDING_PATH := "res://fixtures/authoritative_encounter.json"
const POLICY_VERSION := "pose_blend_visual_policy_v1"
var _viewer: Node
var _actor: Node3D
var _title: Label
var _rendered := 0
var _failed := false


func _initialize() -> void:
	_run.call_deferred()


func _argument(key: String, fallback: String = "") -> String:
	var arguments := OS.get_cmdline_user_args()
	var index := arguments.find(key)
	return arguments[index + 1] if index >= 0 and index + 1 < arguments.size() else fallback


func _json(value: Variant) -> Variant:
	if value is Vector3: return [value.x, value.y, value.z]
	if value is Transform3D: return [_json(value.basis.x), _json(value.basis.y), _json(value.basis.z), _json(value.origin)]
	if value is Dictionary:
		var mapped := {}
		for key in value: mapped[str(key)] = _json(value[key])
		return mapped
	if value is Array or value is PackedStringArray or value is PackedInt32Array:
		var mapped: Array = []
		for item in value: mapped.append(_json(item))
		return mapped
	return value


func _skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D: return node as Skeleton3D
	for child in node.get_children():
		var found: Skeleton3D = _skeleton(child)
		if found != null: return found
	return null


func _player(node: Node) -> AnimationPlayer:
	if node is AnimationPlayer: return node as AnimationPlayer
	for child in node.get_children():
		var found: AnimationPlayer = _player(child)
		if found != null: return found
	return null


func _hierarchy(node: Node, base: Node, result: Dictionary) -> void:
	if node is Node3D: result[str(base.get_path_to(node))] = _json((node as Node3D).transform)
	for child in node.get_children(): _hierarchy(child, base, result)


func _sample(driver: RefCounted, action: Dictionary, time_ms: float) -> Dictionary:
	var skeleton: Skeleton3D = _skeleton(_actor)
	var player: AnimationPlayer = _player(_actor)
	var state: Dictionary = driver.get_snapshot()
	if skeleton == null or player == null or skeleton.get_bone_count() != 66 or state.get("fallback", true) or not state.get("presentation_error", "").is_empty():
		push_error("Actual compatible 66-bone rig and player required for control evidence")
		_failed = true
		return {}
	var names: Array = []
	var parents: Array = []
	var rests: Array = []
	var poses: Array = []
	var contacts := {}
	for index in skeleton.get_bone_count():
		var bone_name: String = skeleton.get_bone_name(index)
		names.append(bone_name)
		parents.append(skeleton.get_bone_parent(index))
		rests.append(_json(skeleton.get_bone_rest(index)))
		poses.append(_json(skeleton.get_bone_pose(index)))
		if bone_name in CONTACT_NAMES:
			contacts[bone_name] = _json(skeleton.global_transform * skeleton.get_bone_global_pose(index))
	if contacts.size() != CONTACT_NAMES.size():
		_failed = true
		push_error("Verified foot/ball/root contact bones missing")
		return {}
	var hero: Node3D = _actor.get("_hero_visual")
	var holder: Node3D = _actor.get("_model_holder")
	var hierarchy := {}
	_hierarchy(hero, hero, hierarchy)
	var selected_length: float = player.get_animation(StringName(state.clip)).length if player.has_animation(StringName(state.clip)) else 0.0
	return {"time_ms": time_ms, "actor_id": action.actor_id, "action": _json(action),
		"driver": _json(state), "bone_names": names, "bone_parents": parents, "bone_rest": rests,
		"bone_local": poses, "contact_bones_world": contacts,
		"skeleton_world_transform": _json(skeleton.global_transform),
		"world_transform": _json(_actor.global_transform), "orientation_transform": _json(holder.global_transform),
		"clip_length_seconds": selected_length, "model_local_hierarchy": hierarchy}


func _action(id: String, kind: String, hint: String, start: float, finish: float) -> Dictionary:
	return {"instance_id": id, "actor_id": "a0", "action_type": kind, "logical_action": hint,
		"animation_hint": hint, "start_tick": start, "end_tick": finish, "tick_rate": 10,
		"gait": {}, "control_provenance": "synthetic_actual_rig_control_not_server_history"}


func _direct(action: Dictionary, previous_id: String, time_ms: float, reason: String) -> Dictionary:
	var copy: Dictionary = action.duplicate(true)
	copy.pose_blend = {"policy_version": POLICY_VERSION, "transition_id": "@control-pose/" + action.instance_id,
		"actor_id": action.actor_id, "source_action_id": previous_id, "destination_action_id": action.instance_id,
		"sample_tick": time_ms * float(action.tick_rate) / 1000.0,
		"start_tick": action.start_tick, "start_time_ms": float(action.start_tick) * 100.0,
		"duration_ms": 0.0, "easing": "smoothstep", "mode": "direct", "reason": reason,
		"weight": 1.0, "source_sampling_policy": "frozen_visible_boundary_v1",
		"destination_sampling_policy": "original_absolute_phase_v1", "source_recipe": {},
		"target_sample": {"kind": "sample", "action": action.duplicate(true), "time_ms": time_ms}}
	return copy


func _native_cycle() -> Dictionary:
	var sampler = load("res://LocomotionActionDriver.gd").new()
	var bound: Dictionary = sampler.bind(_actor)
	if not bound.ok or bound.get("fallback", true):
		_failed = true
		return {}
	var action: Dictionary = _action("@control/native-cycle/a0", "move", "run", 0.0, 100.0)
	if not sampler.sync(action, 0.0, Vector3.ZERO, 0.0):
		_failed = true
		return {}
	var length: float = _player(_actor).current_animation_length
	if length <= 0.0:
		_failed = true
		return {}
	action.end_tick = length * 2.0 * 10.0
	var times: Array = []
	var cursor := 0.0
	while cursor < length * 2000.0:
		times.append(cursor)
		cursor += 10.0
	times.append(length * 1000.0)
	times.append(length * 2000.0)
	times.sort()
	var samples: Array = []
	for timestamp in times:
		if not sampler.sync(action, float(timestamp), Vector3.ZERO, 0.0):
			_failed = true
			return {}
		samples.append(_sample(sampler, action, float(timestamp)))
	return {"id": "native_move_cycle", "kind": "native_move_cycle", "provenance": "synthetic_actual_rig_control_not_server_history",
		"sampler": "unchanged_A1_6_LocomotionActionDriver", "fixed_position_cm": [0, 0, 0], "facing_deg": 0,
		"actual_clip_length_seconds": length, "cycles": 2, "sample_step_ms": 10, "samples": samples}


func _render(path: String) -> bool:
	for step in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	var maximum_changed := 0
	var last_picture: Image
	for attempt in range(120):
		await process_frame
		await RenderingServer.frame_post_draw
		var picture: Image = root.get_texture().get_image()
		if picture.is_empty(): continue
		last_picture = picture
		var reference: Color = picture.get_pixel(0, 0)
		var changed := 0
		# The single-rig control intentionally has no encounter floor/HUD. Its
		# verified silhouette crossed only4 cells of the old16x12 whole-frame grid.
		# Sample the body viewport densely and exclude the white control caption:
		# require actual colored pixels in this region, not text-only nonuniformity.
		for y in range(48):
			for x in range(64):
				var px: int = int((0.2 + 0.6 * float(x) / 63.0) * (picture.get_width() - 1))
				var py: int = int((0.2 + 0.7 * float(y) / 47.0) * (picture.get_height() - 1))
				var color: Color = picture.get_pixel(px, py)
				var colored: bool = maxf(color.r, maxf(color.g, color.b)) - minf(color.r, minf(color.g, color.b)) > 0.08
				if colored and absf(color.r - reference.r) + absf(color.g - reference.g) + absf(color.b - reference.b) > 0.08: changed += 1
		maximum_changed = maxi(maximum_changed, changed)
		if changed >= 16 and picture.save_png(path) == OK:
			_rendered += 1
			return true
	var diagnostic_path := path.get_basename() + "-failed.png"
	var diagnostic_error: int = last_picture.save_png(diagnostic_path) if last_picture != null else ERR_UNAVAILABLE
	push_error("Control actual render content guard rejected: max_changed=%d; actual diagnostic=%s; save_error=%d" % [maximum_changed, diagnostic_path, diagnostic_error])
	return false


func _severe_control(mode: String, destination: String, render_frames: bool) -> Dictionary:
	var sampler = load("res://PoseBlendDriver.gd" if mode == "after" else "res://LocomotionActionDriver.gd").new()
	var bound: Dictionary = sampler.bind(_actor)
	if not bound.ok or bound.get("fallback", true):
		_failed = true
		return {}
	var hit: Dictionary = _action("@control/hit/a0", "hit", "hit_medium", 0.0, 3.0)
	var down: Dictionary = _action("@control/knockdown/a0", "knockdown", "knockdown_back", 1.0, 8.0)
	var samples: Array = []
	for timestamp in range(50, 251, 25):
		var action: Dictionary = (hit if timestamp < 100 else down).duplicate(true)
		if mode == "after": action = _direct(action, hit.instance_id, float(timestamp), "before_first_transition" if timestamp < 100 else "severe_state_direct")
		if not sampler.sync(action, float(timestamp), Vector3.ZERO, 0.0):
			_failed = true
			return {}
		_title.text = "SYNTHETIC ACTUAL-RIG CONTROL · %s\nHit → knockdown · %d ms · fixed world root\nNot a server encounter event; no gameplay/resource mutation" % [mode.to_upper(), timestamp]
		var sample: Dictionary = _sample(sampler, action, float(timestamp))
		if _failed: return {}
		if render_frames:
			var name := "hit_to_knockdown_%04d.png" % samples.size()
			if not await _render(destination.path_join(name)):
				_failed = true
				return {}
			sample.image = name
		samples.append(sample)
	return {"id": "hit_to_knockdown", "kind": "hit_to_knockdown", "provenance": "synthetic_actual_rig_control_not_server_history",
		"boundary_ms": 100, "policy": "severe_state_direct", "fixed_position_cm": [0, 0, 0], "facing_deg": 0, "samples": samples}


func _run() -> void:
	var destination := _argument("--output-dir")
	var mode := _argument("--mode")
	var render_frames := _argument("--render", "false") == "true"
	if destination.is_empty() or DirAccess.dir_exists_absolute(destination) or not mode in ["before", "after"] or (render_frames and DisplayServer.get_name() == "headless"):
		push_error("Unused control output directory, before/after mode and graphical driver for rendering required")
		quit(2)
		return
	var original_bytes := FileAccess.get_file_as_bytes(RECORDING_PATH)
	root.size = Vector2i(1440, 900)
	var scene: PackedScene = load("res://main.tscn")
	_viewer = scene.instantiate()
	root.add_child(_viewer)
	_viewer.set_playing(false)
	_viewer.set_process(false)
	await process_frame
	if not _viewer.get_visual_snapshot().validated:
		quit(3)
		return
	_actor = _viewer.combatants.a0
	var original_recording: Dictionary = _viewer.get("_recording").duplicate(true)
	_viewer.overlay.visible = false
	(_viewer.get("_ui") as Control).visible = false
	for id in _viewer.combatants: _viewer.combatants[id].visible = id == "a0"
	for label in _viewer.get("_actor_labels").values(): label.visible = false
	for marker in _viewer.get("_floor_markers").values(): marker.visible = false
	var camera: Camera3D = _viewer.get("_camera")
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 4.2
	camera.position = Vector3(4, 2.8, 6)
	camera.look_at(Vector3(0, 0.9, 0))
	var layer := CanvasLayer.new()
	root.add_child(layer)
	_title = Label.new()
	_title.position = Vector2(30, 25)
	_title.add_theme_font_size_override("font_size", 22)
	layer.add_child(_title)
	var cycle: Dictionary = _native_cycle()
	if _failed:
		quit(4)
		return
	DirAccess.make_dir_recursive_absolute(destination)
	var severe: Dictionary = await _severe_control(mode, destination, render_frames)
	if _failed or _viewer.get("_recording") != original_recording or FileAccess.get_file_as_bytes(RECORDING_PATH) != original_bytes:
		push_error("Control capture failed or original recording changed")
		quit(5)
		return
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(original_bytes)
	var result := {"capture_contract_version": "pose_contact_controls_v1", "mode": mode,
		"provenance": "synthetic_actual_rig_controls_not_server_history", "fixture_sha256": hash.finish().hex_encode(),
		"controls": [cycle, severe], "rendered_frames": _rendered, "resource_and_recording_mutation": false}
	var file := FileAccess.open(destination.path_join("controls.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  ", true, true))
	file.close()
	print("POSE_CONTACT_CONTROLS " + JSON.stringify({"mode": mode, "native_samples": cycle.samples.size(), "severe_samples": severe.samples.size(), "rendered_frames": _rendered, "actual_bones": 66}))
	_viewer.queue_free()
	layer.queue_free()
	await process_frame
	quit(0)
