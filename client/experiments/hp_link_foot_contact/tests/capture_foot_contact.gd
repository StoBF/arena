extends SceneTree
## Identical actual-rig observer for A1.8 baseline/inference/correction ablations.
## Sampling plans, historical contact cohorts and server input stay unchanged.

var _viewer: Node
var _rendered := 0
var _seek_us := 0
var _variant := "baseline"
var _render_profile: Dictionary = {}
var _compact := false

func _initialize() -> void:
	_run.call_deferred()

func _argument(key: String, fallback: String = "") -> String:
	var args := OS.get_cmdline_user_args()
	var index := args.find(key)
	return args[index + 1] if index >= 0 and index + 1 < args.size() else fallback

func _json_value(value: Variant) -> Variant:
	if value is Vector3:
		return [value.x, value.y, value.z]
	if value is Quaternion:
		return [value.x, value.y, value.z, value.w]
	if value is Transform3D:
		return [_json_value(value.basis.x), _json_value(value.basis.y), _json_value(value.basis.z), _json_value(value.origin)]
	if value is Dictionary:
		var result := {}
		for key in value:
			result[str(key)] = _json_value(value[key])
		return result
	if value is Array:
		var result: Array = []
		for item in value:
			result.append(_json_value(item))
		return result
	return value

func _find_skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D:
		return node as Skeleton3D
	for child in node.get_children():
		var found := _find_skeleton(child)
		if found != null:
			return found
	return null

func _hierarchy(node: Node, base: Node, result: Dictionary) -> void:
	if node is Node3D:
		result[str(base.get_path_to(node))] = _json_value((node as Node3D).transform)
	for child in node.get_children():
		_hierarchy(child, base, result)

func _compact_contact(value: Dictionary) -> Dictionary:
	var result := {}
	for key in value:
		if key in ["anchor_sample", "anchor_recipe", "target_sample", "source_recipe"]: continue
		var item: Variant = value[key]
		result[key] = _compact_contact(item) if item is Dictionary else _json_value(item)
	return result

func _compact_actor(actor: Dictionary) -> Dictionary:
	var driver: Dictionary = actor.driver
	var reduced := {}
	for key in ["instance_id", "logical_action", "clip", "clip_time", "phase", "world_position", "gait_session_id", "gait_phase", "gait_pose_is_selected", "foot_contacts", "foot_contact_performance", "foot_contact_rejected", "foot_contact_error", "fallback", "presentation_error"]:
		if driver.has(key): reduced[key] = _compact_contact(driver[key]) if driver[key] is Dictionary else driver[key]
	actor.driver = reduced
	var action := {}
	for key in ["instance_id", "actor_id", "action_type", "logical_action", "start_tick", "end_tick", "start_seq", "provenance_seqs", "tick_rate"]:
		action[key] = actor.action.get(key)
	actor.action = action
	var baseline_leg := {}
	for index in actor.bone_names.size():
		if actor.leg_bones_world.has(actor.bone_names[index]): baseline_leg[actor.bone_names[index]] = actor.a17_bone_world[index]
	actor.a17_leg_bones_world = baseline_leg
	for key in ["bone_local", "bone_rest", "bone_parents", "a17_bone_world", "foot_and_hips_world", "model_local_hierarchy"]: actor.erase(key)
	return actor

func _sample(time_ms: float) -> Dictionary:
	var snapshot: Dictionary = _viewer.get_visual_snapshot()
	var timeline: Dictionary = _viewer.timeline.get_snapshot()
	var actors := {}
	for id in _viewer.combatants:
		var actor: Node3D = _viewer.combatants[id]
		var hero: Node3D = actor.get("_hero_visual")
		var holder: Node3D = actor.get("_model_holder")
		var skeleton := _find_skeleton(hero)
		var player: AnimationPlayer = hero.get("_mapper").find_animation_player(hero)
		var names: Array = []
		var poses: Array = []
		var foot_world := {}
		var parents: Array = []
		var rests: Array = []
		var contacts := {}
		var leg_world := {}
		var baseline_world: Array = []
		var baseline_pose: Array = snapshot.actions[id].a17_visible_pose
		var baseline_local_global: Array = []
		for index in skeleton.get_bone_count():
			var name := skeleton.get_bone_name(index)
			names.append(name)
			parents.append(skeleton.get_bone_parent(index))
			rests.append(_json_value(skeleton.get_bone_rest(index)))
			if name in ["root", "pelvis", "foot_l", "ball_l", "ball_leaf_l", "foot_r", "ball_r", "ball_leaf_r"]:
				contacts[name] = _json_value(skeleton.global_transform * skeleton.get_bone_global_pose(index))
			if name in ["thigh_l", "calf_l", "foot_l", "ball_l", "ball_leaf_l", "thigh_r", "calf_r", "foot_r", "ball_r", "ball_leaf_r"]:
				leg_world[name] = _json_value(skeleton.global_transform * skeleton.get_bone_global_pose(index))
			var parent: int = skeleton.get_bone_parent(index)
			var local_global: Transform3D = baseline_pose[index] if parent < 0 else baseline_local_global[parent] * baseline_pose[index]
			baseline_local_global.append(local_global)
			baseline_world.append(_json_value(skeleton.global_transform * local_global))
			poses.append(_json_value(skeleton.get_bone_pose(index)))
			if "foot" in name.to_lower() or "toe" in name.to_lower() or "hips" in name.to_lower():
				foot_world[name] = _json_value(skeleton.global_transform * skeleton.get_bone_global_pose(index))
		var hierarchy := {}
		_hierarchy(hero, hero, hierarchy)
		actors[id] = {"driver": _json_value(snapshot.actions[id]),
			"action": _json_value(snapshot.action_records[id]),
			"gait": _json_value(timeline.get("gaits", {}).get(id, {})),
			"motion": _json_value(timeline.motion[id]),
			"world_transform": _json_value(actor.global_transform),
			"orientation_transform": _json_value(holder.global_transform),
			"clip_length_seconds": player.get_animation(snapshot.actions[id].clip).length,
			"bone_names": names, "bone_local": poses, "bone_parents": parents, "bone_rest": rests,
			"skeleton_world_transform": _json_value(skeleton.global_transform),
			"contact_bones_world": contacts, "foot_and_hips_world": foot_world,
			"leg_bones_world": leg_world, "a17_bone_world": baseline_world,
			"model_local_hierarchy": hierarchy}
		if _compact: actors[id] = _compact_actor(actors[id])
	return {"time_ms": time_ms, "tick": snapshot.position_tick, "actors": actors,
		"resources": _json_value(snapshot.resources), "overlay": _json_value(snapshot.overlay),
		"gameplay_actions": _json_value(snapshot.gameplay_actions), "validated": snapshot.validated,
		"gaits": _json_value(timeline.get("gaits", {})),
		"foot_contact_state": _compact_contact(timeline.get("contacts", {})) if _compact else _json_value(timeline.get("contacts", {})),
		"explicit_seek_cost_us": _seek_us, "render_profile": _render_profile.duplicate(true)}

func _has_content(picture: Image) -> bool:
	if picture.is_empty():
		return false
	var reference := picture.get_pixel(0, 0)
	var different := 0
	for y in range(48):
		for x in range(64):
			var pixel := picture.get_pixel(int(x * (picture.get_width() - 1) / 63.0), int(y * (picture.get_height() - 1) / 47.0))
			if absf(pixel.r - reference.r) + absf(pixel.g - reference.g) + absf(pixel.b - reference.b) > 0.08:
				different += 1
	return different >= 16

func _render(path: String) -> bool:
	# Text shaping/container layout can finish one deferred draw after seek.
	# Keep presentation paused and let all UI/viewport updates settle; these
	# extra renders sample the same timestamp, never intermediate poses.
	var started := Time.get_ticks_usec()
	var draw_count := 0
	for settle in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
		draw_count += 1
	for attempt in range(120):
		await process_frame
		await RenderingServer.frame_post_draw
		draw_count += 1
		var picture := root.get_texture().get_image()
		if _has_content(picture):
			var save_started := Time.get_ticks_usec()
			if picture.save_png(path) != OK:
				return false
			_render_profile = {"draw_readback_wait_us": save_started - started,
				"png_save_us": Time.get_ticks_usec() - save_started, "draw_cycles": draw_count}
			_rendered += 1
			return true
	return false

func _seek(time_ms: float, tick_rate: float) -> void:
	var started := Time.get_ticks_usec()
	_viewer.seek_tick(time_ms * tick_rate / 1000.0)
	_seek_us = Time.get_ticks_usec() - started

func _set_camera(segment: Dictionary, tick_rate: float) -> void:
	if bool(segment.get("close_up", false)):
		var times: Array = segment.times_ms
		_seek(float(times[int(times.size() / 2)]), tick_rate)
		_viewer.set_feet_closeup(true, str(segment.get("camera_focus_actor", "a0")))
	else:
		_viewer.set_feet_closeup(false)

func _run() -> void:
	var destination := _argument("--output-dir")
	var plan_path := _argument("--plan")
	var mode := _argument("--mode")
	_variant = _argument("--variant", "baseline")
	var markers := _argument("--markers", "true") == "true"
	var pose_only := _argument("--pose-only", "false") == "true"
	_compact = _argument("--compact", "false") == "true"
	if destination.is_empty() or plan_path.is_empty() or not mode in ["before", "after"] or not _variant in ["baseline", "inference", "correction"] or DirAccess.dir_exists_absolute(destination) or (not pose_only and DisplayServer.get_name() == "headless"):
		push_error("Unused output directory, plan, mode and graphical driver (unless pose-only) required")
		quit(2)
		return
	var plan: Variant = JSON.parse_string(FileAccess.get_file_as_string(plan_path))
	if not plan is Dictionary or not plan.has("segments") or not plan.has("probe_times_ms"):
		push_error("Invalid fixed timestamp plan")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(destination)
	root.size = Vector2i(1440, 900)
	var scene: PackedScene = load("res://main.tscn")
	_viewer = scene.instantiate()
	root.add_child(_viewer)
	_viewer.set_playing(false)
	await process_frame
	_viewer.set_process(false)
	if not _viewer.set_contact_mode(_variant):
		push_error("Unsupported explicit contact ablation mode")
		quit(3)
		return
	_viewer.set_contact_markers_enabled(markers)
	if not _viewer.get_visual_snapshot().validated:
		push_error("Original authoritative recording rejected")
		quit(3)
		return
	if not _valid_rigs():
		quit(5)
		return
	var tick_rate: float = float(_viewer.timeline.get_snapshot().tick_rate)
	var groups: Array = []
	for segment in plan.segments:
		_set_camera(segment, tick_rate)
		var group := {"id": segment.id, "samples": [], "close_up": bool(segment.get("close_up", false)), "camera_focus_actor": str(segment.get("camera_focus_actor", ""))}
		var index := 0
		for timestamp in segment.times_ms:
			_seek(float(timestamp), tick_rate)
			_render_profile = {}
			if not pose_only:
				var name := "%s_%04d.png" % [segment.id, index]
				if not await _render(destination.path_join(name)):
					push_error("Actual render did not become ready: " + name)
					quit(4)
					return
			if not _valid_rigs():
				quit(5)
				return
			var sample := _sample(float(timestamp))
			sample.image = "" if pose_only else "%s_%04d.png" % [segment.id, index]
			group.samples.append(sample)
			index += 1
		groups.append(group)
	var probes: Array = []
	for timestamp in plan.probe_times_ms:
		_seek(float(timestamp), tick_rate)
		_render_profile = {}
		if not _valid_rigs():
			quit(5)
			return
		probes.append(_sample(float(timestamp)))
	var hashing := HashingContext.new()
	hashing.start(HashingContext.HASH_SHA256)
	hashing.update(FileAccess.get_file_as_bytes("res://fixtures/authoritative_encounter.json"))
	var result := {"mode": mode, "variant": _variant, "markers": markers, "capture_contract_version": "foot_contact_capture_v1", "fixture_sha256": hashing.finish().hex_encode(),
		"clock": "fixed presentation milliseconds", "tick_rate": tick_rate, "segments": groups,
		"probes": probes, "rendered_frames": _rendered, "pose_only": pose_only,
		"compact": _compact,
		"environment": {"engine": Engine.get_version_info(), "os": OS.get_name(), "processor": OS.get_processor_name(), "display_driver": DisplayServer.get_name(), "viewport": [1440, 900]},
		"note": "Actual rigs, fixed timestamps and unchanged authoritative recording; optional markers/camera are read-only. Native/solver timing is diagnostic, not deterministic state."}
	var file := FileAccess.open(destination.path_join("temporal.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  ", true, true))
	file.close()
	print("FOOT_CONTACT_TEMPORAL " + JSON.stringify({"mode": mode, "variant": _variant, "frames": _rendered, "segments": groups.size(), "probes": probes.size(), "fixture_sha256": result.fixture_sha256}))
	_viewer.queue_free()
	await process_frame
	quit(0)

func _valid_rigs() -> bool:
	var view: Dictionary = _viewer.get_visual_snapshot()
	if not view.validated or _viewer.combatants.size() != 4:
		push_error("Capture rejected: validated four-actor fixture required")
		return false
	for id in _viewer.combatants:
		var actor: Node3D = _viewer.combatants[id]
		var hero: Node = actor.get("_hero_visual")
		if hero == null or view.rigs[id].get("uses_fallback", true):
			push_error("Capture rejected: real Hero3D missing for " + str(id))
			return false
		var skeleton := _find_skeleton(hero)
		var player: AnimationPlayer = hero.get("_mapper").find_animation_player(hero)
		var selected_clip: String = str(view.actions[id].get("clip", ""))
		if skeleton == null or skeleton.get_bone_count() != 66 or player == null or selected_clip.is_empty() or not player.has_animation(selected_clip):
			push_error("Capture rejected: actual 66-bone animation player required")
			return false
		if view.actions[id].get("a17_visible_pose", []).size() != 66 or view.actions[id].get("pose", []).size() != 66:
			push_error("Capture rejected: both actual final and preserved A1.7 poses required")
			return false
		for index in skeleton.get_bone_count():
			if skeleton.get_bone_pose(index) != view.actions[id].pose[index]:
				push_error("Capture rejected: reported pose differs from actual skeleton")
				return false
		for name in ["root", "pelvis", "foot_l", "ball_l", "ball_leaf_l", "foot_r", "ball_r", "ball_leaf_r"]:
			if skeleton.find_bone(name) < 0:
				push_error("Capture rejected: verified contact mapping missing " + name)
				return false
	return true
