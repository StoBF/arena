extends SceneTree
## Identical observer for unchanged A1.6 and isolated A1.7 actual rigs.
## All poses come from actual imported rigs at fixed presentation timestamps.

var _viewer: Node
var _rendered := 0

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
		for index in skeleton.get_bone_count():
			var name := skeleton.get_bone_name(index)
			names.append(name)
			parents.append(skeleton.get_bone_parent(index))
			rests.append(_json_value(skeleton.get_bone_rest(index)))
			if name in ["root", "pelvis", "foot_l", "ball_l", "ball_leaf_l", "foot_r", "ball_r", "ball_leaf_r"]:
				contacts[name] = _json_value(skeleton.global_transform * skeleton.get_bone_global_pose(index))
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
			"model_local_hierarchy": hierarchy}
	return {"time_ms": time_ms, "tick": snapshot.position_tick, "actors": actors,
		"resources": _json_value(snapshot.resources), "overlay": _json_value(snapshot.overlay),
		"gameplay_actions": _json_value(snapshot.gameplay_actions), "validated": snapshot.validated,
		"gaits": _json_value(timeline.get("gaits", {}))}

func _has_content(picture: Image) -> bool:
	if picture.is_empty():
		return false
	var reference := picture.get_pixel(0, 0)
	var different := 0
	for y in range(12):
		for x in range(16):
			var pixel := picture.get_pixel(int(x * (picture.get_width() - 1) / 15.0), int(y * (picture.get_height() - 1) / 11.0))
			if absf(pixel.r - reference.r) + absf(pixel.g - reference.g) + absf(pixel.b - reference.b) > 0.08:
				different += 1
	return different >= 16

func _render(path: String) -> bool:
	# Text shaping/container layout can finish one deferred draw after seek.
	# Keep presentation paused and let all UI/viewport updates settle; these
	# extra renders sample the same timestamp, never intermediate poses.
	for settle in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	for attempt in range(120):
		await process_frame
		await RenderingServer.frame_post_draw
		var picture := root.get_texture().get_image()
		if _has_content(picture):
			if picture.save_png(path) != OK:
				return false
			_rendered += 1
			return true
	return false

func _run() -> void:
	var destination := _argument("--output-dir")
	var plan_path := _argument("--plan")
	var mode := _argument("--mode")
	var pose_only := _argument("--pose-only", "false") == "true"
	if destination.is_empty() or plan_path.is_empty() or not mode in ["before", "after"] or DirAccess.dir_exists_absolute(destination) or (not pose_only and DisplayServer.get_name() == "headless"):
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
		var group := {"id": segment.id, "samples": []}
		var index := 0
		for timestamp in segment.times_ms:
			_viewer.seek_tick(float(timestamp) * tick_rate / 1000.0)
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
		_viewer.seek_tick(float(timestamp) * tick_rate / 1000.0)
		if not _valid_rigs():
			quit(5)
			return
		probes.append(_sample(float(timestamp)))
	var hashing := HashingContext.new()
	hashing.start(HashingContext.HASH_SHA256)
	hashing.update(FileAccess.get_file_as_bytes("res://fixtures/authoritative_encounter.json"))
	var result := {"mode": mode, "capture_contract_version": "pose_contact_capture_v1", "fixture_sha256": hashing.finish().hex_encode(),
		"clock": "fixed presentation milliseconds", "tick_rate": tick_rate, "segments": groups,
		"probes": probes, "rendered_frames": _rendered, "pose_only": pose_only,
		"note": "Actual rigs and poses; full-body priority preserved; no fabricated intermediate images."}
	var file := FileAccess.open(destination.path_join("temporal.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  ", true, true))
	file.close()
	print("POSE_BLEND_TEMPORAL " + JSON.stringify({"mode": mode, "frames": _rendered, "segments": groups.size(), "probes": probes.size(), "fixture_sha256": result.fixture_sha256}))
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
		for name in ["root", "pelvis", "foot_l", "ball_l", "ball_leaf_l", "foot_r", "ball_r", "ball_leaf_r"]:
			if skeleton.find_bone(name) < 0:
				push_error("Capture rejected: verified contact mapping missing " + name)
				return false
	return true
