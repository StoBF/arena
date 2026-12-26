extends SceneTree
## Synthetic kernel replay on the Lair, seeded from anonymized persisted r2
## input. This is not a persisted battle, and this fixture has no checkpoints.
var failures: Array[String] = []
var checks := 0
func check(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures.append(message)
		push_error(message)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")))
	if not raw is Dictionary:
		quit(2)
		return
	root.size = Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(12):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "production replay loaded")
	if package.is_empty():
		quit(1)
		return
	for i in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	controller.set_process(false)
	var manifest: Dictionary = package.manifest
	var initial: Dictionary = package.initial_state
	var arena: Variant = scene.get("_arena_3d")
	check(manifest.arena_id == "vault_warden_lair_v1" and arena.validate_against_manifest(manifest), "Lair identity and scene")
	check(manifest.arena_id == initial.arena_id and manifest.arena_version == initial.arena_version and manifest.arena_checksum == initial.arena_checksum, "initial and manifest identities match")
	check(package.checkpoints.is_empty(), "fixture has no checkpoints; seeks rebuild events")
	var starts := {"stone_fist": "warden_punch_left", "vault_breaker": "warden_uppercut", "stone_sweep": "warden_sweep", "fault_slam": "warden_slam"}
	var out_dir := OS.get_environment("ARENA_REPLAY_OUT_DIR")
	for action: String in starts:
		var index := -1
		for i in range(package.events.size()):
			var candidate: Dictionary = package.events[i]
			if str(candidate.get("payload", {}).get("warden_action", "")) == action and str(candidate.get("payload", {}).get("animation_hint", "")) == starts[action] and candidate.get("event_type", "") in ["BASIC_ATTACK_START", "SKILL_CAST_START"]:
				index = i
				break
		check(index >= 0, "%s start exists" % action)
		if index < 0: continue
		var event: Dictionary = package.events[index]
		controller.seek_to_event_index(index)
		var entity: Variant = controller._applier._combatants_by_id.get(str(event.actor_combatant_id))
		check(entity != null, "%s Warden actor exists" % action)
		if entity == null: continue
		var view: Variant = entity.get_3d_visual()
		check(view != null and view.is_warden_v2(), "%s uses Warden model" % action)
		check(view != null and view._current_logical_action == starts[action], "%s drives expected visual action" % action)
		var boss_model: Variant = view._hero_visual
		var initial_bones: Dictionary = {}
		for bone_name: Variant in boss_model._bones:
			initial_bones[bone_name] = boss_model._bones[bone_name].transform
		controller.set_replay_speed(1.0)
		controller.play()
		controller._process(0.2)
		controller.pause()
		var changed_bones := 0
		var paused_bones: Dictionary = {}
		for bone_name: Variant in boss_model._bones:
			var transform: Transform3D = boss_model._bones[bone_name].transform
			paused_bones[bone_name] = transform
			if not transform.is_equal_approx(initial_bones[bone_name]): changed_bones += 1
		check(changed_bones > 0, "%s advances actual model pose" % action)
		var paused_time: float = controller._playback_time_ms
		var paused_pose: Transform3D = view.global_transform
		var camera := arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
		var paused_camera := camera.global_transform
		for frame in range(3):
			await process_frame
			await RenderingServer.frame_post_draw
			check(is_equal_approx(controller._playback_time_ms, paused_time) and view.global_transform.is_equal_approx(paused_pose) and camera.global_transform.is_equal_approx(paused_camera), "%s pause stable frame %d" % [action, frame])
			var pose_still := true
			for bone_name: Variant in boss_model._bones:
				if not boss_model._bones[bone_name].transform.is_equal_approx(paused_bones[bone_name]): pose_still = false
			check(pose_still, "%s paused model pose stable frame %d" % [action, frame])
		if not out_dir.is_empty():
			check(root.get_texture().get_image().save_png(out_dir.path_join("synthetic-r2-%s-%dx%d.png" % [action, root.size.x, root.size.y])) == OK, "%s screenshot" % action)
		controller.seek_to_event_index(index - 1)
		controller.seek_to_event_index(index)
		entity = controller._applier._combatants_by_id.get(str(event.actor_combatant_id))
		view = entity.get_3d_visual()
		check(view._current_logical_action == starts[action], "%s backward seek reproduces action" % action)
		print("SYNTHETIC_R2_ACTION action=", action, " index=", index, " tick=", event.tick, " hint=", starts[action])
	print("SYNTHETIC_R2_TEST events=", package.events.size(), " checkpoints=", package.checkpoints.size(), " checks=", checks, " failures=", failures)
	quit(0 if failures.is_empty() else 1)
