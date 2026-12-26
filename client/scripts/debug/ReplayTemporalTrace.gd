extends Node
## Opt-in observer. It never drives input, resolution, replay time, or camera state.
## Set ARENA_REPLAY_TEMPORAL_TRACE to a writable JSONL path before ordinary startup.

const MAX_FRAME_SAMPLES := 7200
const MAX_DETAIL_ROWS := 24000
const FLUSH_INTERVAL_MS := 5000
static var _sink: Node

var _output: FileAccess
var _path := ""
var _shell: Control
var _page: Node
var _surface: Control
var _viewport_container: SubViewportContainer
var _replay_viewport: SubViewport
var _controller: Node
var _arena: Node
var _last: Dictionary = {}
var _transitions: Dictionary = {}
var _writers: Dictionary = {}
var _pending: Array[Dictionary] = []
var _frames: Array[Dictionary] = []
var _frame_cursor := 0
var _sample_count := 0
var _detail_rows := 0
var _dropped_rows := 0
var _last_flush_ms := 0
var _start_us := 0
var _metadata: Dictionary = {}
var _sample_work_us := 0
var _sample_work_max_us := 0


static func requested() -> bool:
	return not OS.get_environment("ARENA_REPLAY_TEMPORAL_TRACE").is_empty()


static func enabled() -> bool:
	return is_instance_valid(_sink)


static func writer(target: Object, property: String, requested_value: Variant, source: String) -> void:
	if is_instance_valid(_sink):
		_sink.call("record_writer", target, property, requested_value, source)


func _ready() -> void:
	_path = OS.get_environment("ARENA_REPLAY_TEMPORAL_TRACE")
	if _path.is_empty() or is_instance_valid(_sink):
		queue_free()
		return
	_output = FileAccess.open(_path, FileAccess.WRITE)
	if _output == null:
		push_warning("[ReplayTemporalTrace] Cannot open the explicitly requested diagnostic output.")
		queue_free()
		return
	_sink = self
	_shell = get_parent() as Control
	_start_us = Time.get_ticks_usec()
	_last_flush_ms = Time.get_ticks_msec()
	process_physics_priority = 10000
	_metadata = {
		"kind": "metadata", "godot": Engine.get_version_info().get("string", ""),
		"executable": OS.get_executable_path(), "pid": OS.get_process_id(), "command_line": _safe_command_line(),
		"rendering_method": RenderingServer.get_current_rendering_method(),
		"rendering_driver": RenderingServer.get_current_rendering_driver_name(),
		"video_adapter_name": RenderingServer.get_video_adapter_name(), "video_adapter_vendor": RenderingServer.get_video_adapter_vendor(),
		"display_server": DisplayServer.get_name(), "main_scene": ProjectSettings.get_setting("application/run/main_scene", ""),
		"frame_sample_capacity": MAX_FRAME_SAMPLES, "detail_row_capacity": MAX_DETAIL_ROWS,
		"observation": "frame_pre_draw after container layout, frame_post_draw camera, plus late physics camera samples",
		"acceptance_opt_in": OS.get_environment("ARENA_FLICKER_ACCEPTANCE") == "true",
		"launch_classification": _launch_classification(),
		"input_automation": true if OS.get_environment("ARENA_FLICKER_ACCEPTANCE") == "true" else "not_declared_by_trace",
	}
	_output.store_line(JSON.stringify(_metadata))
	RenderingServer.frame_pre_draw.connect(_on_pre_draw)
	RenderingServer.frame_post_draw.connect(_on_post_draw)
	add_to_group("replay_temporal_trace")


func _exit_tree() -> void:
	if RenderingServer.frame_pre_draw.is_connected(_on_pre_draw):
		RenderingServer.frame_pre_draw.disconnect(_on_pre_draw)
	if RenderingServer.frame_post_draw.is_connected(_on_post_draw):
		RenderingServer.frame_post_draw.disconnect(_on_post_draw)
	if _sink == self:
		flush()
		_sink = null


func _on_pre_draw() -> void:
	if _output == null:
		return
	var sample_started_us := Time.get_ticks_usec()
	_refresh_targets()
	var root := get_tree().root
	var state: Dictionary = {
		"native.size": DisplayServer.window_get_size(), "native.mode": DisplayServer.window_get_mode(),
		"root.id": root.get_instance_id(), "root.size": root.size,
		"root.content_scale_size": root.content_scale_size, "root.content_scale_mode": root.content_scale_mode,
		"root.content_scale_aspect": root.content_scale_aspect, "root.content_scale_factor": root.content_scale_factor,
		"root.visible_rect": root.get_visible_rect(), "root.canvas_transform": root.canvas_transform,
		"root.global_canvas_transform": root.global_canvas_transform,
		"root.stretch_transform": root.get_stretch_transform(), "root.screen_transform": root.get_screen_transform(),
	}
	_control_state(state, "main", _shell)
	if is_instance_valid(_shell):
		_control_state(state, "content", _shell.get_node_or_null("Viewport") as Control)
		var chat: Control = _shell.get("_chat_dock") as Control
		_control_state(state, "chat", chat)
		state["rail.width"] = _shell.size.x - (_shell.get_node("Viewport") as Control).size.x
	_control_state(state, "page", _page as Control)
	_control_state(state, "replay.surface", _surface)
	_control_state(state, "replay.container", _viewport_container)
	if is_instance_valid(_viewport_container):
		state["replay.container.stretch"] = _viewport_container.stretch
		state["replay.container.stretch_shrink"] = _viewport_container.stretch_shrink
	if is_instance_valid(_replay_viewport):
		state["replay.viewport.id"] = _replay_viewport.get_instance_id()
		state["replay.viewport.size"] = _replay_viewport.size
		state["replay.viewport.visible_rect"] = _replay_viewport.get_visible_rect()
		state["replay.viewport.own_world_3d"] = _replay_viewport.own_world_3d
		var world := _replay_viewport.find_world_3d()
		state["replay.world.id"] = world.get_instance_id() if world != null else 0
		state["replay.viewport.scaling_3d_scale"] = _replay_viewport.scaling_3d_scale
		state["replay.viewport.scaling_3d_mode"] = _replay_viewport.scaling_3d_mode
		state["replay.viewport.update_mode"] = _replay_viewport.render_target_update_mode
		state["replay.viewport.msaa_3d"] = _replay_viewport.msaa_3d
		state["replay.viewport.use_taa"] = _replay_viewport.use_taa
		_camera_state(state)
	var normalized := _observe(state, "pre_draw")
	_sample_count += 1
	var sample := _context("frame")
	# Keep the frame ring compact; complete settled states remain in change rows.
	var frame_state: Dictionary = {}
	for key: String in ["native.size", "root.size", "root.stretch_transform", "main.rect", "content.rect", "chat.rect", "page.id", "page.rect", "replay.surface.rect", "replay.container.rect", "replay.viewport.id", "replay.viewport.size", "replay.world.id", "camera.id", "camera.global_transform", "camera.local_transform", "camera.fov", "camera.projection", "spring.length", "spring.hit_length"]:
		if normalized.has(key): frame_state[key] = normalized[key]
	sample["state"] = frame_state
	if _frames.size() < MAX_FRAME_SAMPLES:
		_frames.append(sample)
	else:
		_frames[_frame_cursor] = sample
		_frame_cursor = (_frame_cursor + 1) % MAX_FRAME_SAMPLES
	var sample_work_us := Time.get_ticks_usec() - sample_started_us
	_sample_work_us += sample_work_us
	_sample_work_max_us = maxi(_sample_work_max_us, sample_work_us)
	if Time.get_ticks_msec() - _last_flush_ms >= FLUSH_INTERVAL_MS:
		flush()


func _physics_process(_delta: float) -> void:
	if not is_instance_valid(_replay_viewport):
		return
	var state: Dictionary = {}
	_camera_state(state)
	_observe(state, "physics_after")


func _on_post_draw() -> void:
	if not is_instance_valid(_replay_viewport):
		return
	var state: Dictionary = {}
	_camera_state(state)
	_observe(state, "post_draw")


func _refresh_targets() -> void:
	# Resolve at runtime so --script tools can preload this optional observer
	# before project autoload symbols have been registered by the engine.
	var manager := get_tree().root.get_node_or_null("UIManager")
	var page: Node = manager.get("_current_scene") as Node if manager != null else null
	if page == _page and is_instance_valid(page):
		return
	_page = page
	_surface = null
	_viewport_container = null
	_replay_viewport = null
	_controller = null
	_arena = null
	if not is_instance_valid(page):
		return
	_surface = page.find_child("ArenaSurface", true, false) as Control
	_viewport_container = page.find_child("ArenaViewportContainer", true, false) as SubViewportContainer
	_replay_viewport = page.find_child("ArenaViewport", true, false) as SubViewport
	_controller = page.find_child("ReplayController", true, false)
	if is_instance_valid(_replay_viewport):
		_arena = _replay_viewport.find_child("Arena3D", true, false)


func _control_state(state: Dictionary, prefix: String, control: Control) -> void:
	if not is_instance_valid(control):
		state[prefix + ".id"] = 0
		return
	state[prefix + ".id"] = control.get_instance_id()
	state[prefix + ".path"] = str(control.get_path())
	state[prefix + ".rect"] = control.get_global_rect()
	state[prefix + ".minimum"] = control.get_combined_minimum_size()
	state[prefix + ".custom_minimum"] = control.custom_minimum_size
	state[prefix + ".anchors"] = [control.anchor_left, control.anchor_top, control.anchor_right, control.anchor_bottom]
	state[prefix + ".offsets"] = [control.offset_left, control.offset_top, control.offset_right, control.offset_bottom]
	state[prefix + ".visible"] = control.is_visible_in_tree()
	state[prefix + ".canvas_transform"] = control.get_global_transform_with_canvas()


func _camera_state(state: Dictionary) -> void:
	var camera := _replay_viewport.get_camera_3d()
	if not is_instance_valid(camera):
		state["camera.id"] = 0
		return
	state["camera.id"] = camera.get_instance_id()
	state["camera.path"] = str(camera.get_path())
	state["camera.projection"] = camera.projection
	state["camera.fov"] = camera.fov
	state["camera.size"] = camera.size
	state["camera.keep_aspect"] = camera.keep_aspect
	state["camera.near"] = camera.near
	state["camera.far"] = camera.far
	state["camera.local_transform"] = camera.transform
	state["camera.global_transform"] = camera.global_transform
	state["camera.top_level"] = camera.top_level
	var arm := camera.get_parent() as SpringArm3D
	if arm != null:
		state["spring.id"] = arm.get_instance_id()
		state["spring.global_transform"] = arm.global_transform
		state["spring.length"] = arm.spring_length
		state["spring.hit_length"] = arm.get_hit_length()
		state["spring.collision_mask"] = arm.collision_mask
		state["spring.internal_physics_enabled"] = arm.is_physics_processing_internal()
		state["spring.expected_child_position"] = arm.global_position + arm.global_basis.z * arm.get_hit_length()
		state["spring.camera_position_error"] = camera.global_position.distance_to(arm.global_position + arm.global_basis.z * arm.get_hit_length())


func _observe(state: Dictionary, phase: String) -> Dictionary:
	var changes: Dictionary = {}
	var normalized: Dictionary = {}
	for key: String in state:
		var value: Variant = _plain(state[key])
		normalized[key] = value
		# Share camera keys across phases so physics/process transform reversals remain visible.
		var observed_key: String = key
		if not _last.has(observed_key) or _last[observed_key] != value:
			changes[key] = {"old": _last.get(observed_key), "new": value}
			_track_transition(observed_key, value)
			_last[observed_key] = value
	if not changes.is_empty():
		var row := _context("change")
		row["phase"] = phase
		row["changes"] = changes
		_enqueue(row)
	return normalized


func _track_transition(key: String, value: Variant) -> void:
	var entry: Dictionary = _transitions.get(key, {"changes": 0, "abab": 0, "tail": []})
	entry["changes"] = int(entry["changes"]) + 1
	var tail: Array = entry["tail"]
	tail.append(value)
	if tail.size() > 4:
		tail.pop_front()
	if tail.size() == 4 and tail[0] == tail[2] and tail[1] == tail[3] and tail[0] != tail[1]:
		entry["abab"] = int(entry["abab"]) + 1
	_transitions[key] = entry


func record_writer(target: Object, property: String, requested_value: Variant, source: String) -> void:
	if not is_instance_valid(target):
		return
	var requested_plain: Variant = _plain(requested_value)
	var old_plain: Variant = _plain(target.get(property))
	var key := "%s:%d:%s" % [source, target.get_instance_id(), property]
	var counts: Dictionary = _writers.get(key, {"source": source, "target_id": target.get_instance_id(), "property": property, "attempts": 0, "same_value_attempts": 0})
	counts["attempts"] = int(counts["attempts"]) + 1
	if old_plain == requested_plain:
		counts["same_value_attempts"] = int(counts["same_value_attempts"]) + 1
	_writers[key] = counts
	# Count every attempt, but repeated unchanged writes need no duplicate detail.
	if old_plain == requested_plain and int(counts["attempts"]) > 1:
		return
	var row := _context("writer")
	row.merge({"source": source, "target_id": target.get_instance_id(), "target_path": str(target.get_path()) if target is Node and target.is_inside_tree() else "", "property": property, "old": old_plain, "requested": requested_plain})
	_enqueue(row)


func _context(kind: String) -> Dictionary:
	var context := {"kind": kind, "monotonic_us": Time.get_ticks_usec(), "elapsed_us": Time.get_ticks_usec() - _start_us, "process_frame": Engine.get_process_frames(), "draw_frame": Engine.get_frames_drawn(), "physics_frame": Engine.get_physics_frames()}
	if is_instance_valid(_controller):
		context["replay_tick"] = _controller.get("_current_tick")
		context["replay_time_ms"] = _controller.get("_playback_time_ms")
		context["replay_playing"] = _controller.get("_is_playing")
		var package: Dictionary = _controller.get("_replay_package")
		var manifest: Dictionary = package.get("manifest", {})
		context["battle_id"] = str(manifest.get("battle_id", manifest.get("battle_uuid", "")))
	return context


func _enqueue(row: Dictionary) -> void:
	if _detail_rows >= MAX_DETAIL_ROWS:
		_dropped_rows += 1
		return
	_pending.append(row)
	_detail_rows += 1
	if _pending.size() >= 1024:
		flush()


func flush() -> void:
	if _output == null:
		return
	for row: Dictionary in _pending:
		_output.store_line(JSON.stringify(row))
	_pending.clear()
	_output.flush()
	_last_flush_ms = Time.get_ticks_msec()
	var summary := _context("summary")
	summary.merge({"metadata": _metadata, "observed_draw_frames": _sample_count, "retained_frame_samples": _frames.size(), "sample_work_mean_us": float(_sample_work_us) / maxf(1.0, float(_sample_count)), "sample_work_max_us": _sample_work_max_us, "detail_rows": _detail_rows, "dropped_detail_rows": _dropped_rows, "transitions": _transitions, "writers": _writers})
	var file := FileAccess.open(_path + ".summary.json", FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify(summary, "\t"))


func save_recent_frames(path: String) -> void:
	# Explicit diagnostic export only; no periodic large snapshot serialization.
	var ordered: Array[Dictionary] = []
	for index in range(_frames.size()):
		ordered.append(_frames[(_frame_cursor + index) % _frames.size()])
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify(ordered))


func _plain(value: Variant) -> Variant:
	match typeof(value):
		TYPE_FLOAT: return snappedf(float(value), 0.00001)
		TYPE_VECTOR2, TYPE_VECTOR2I: return [value.x, value.y]
		TYPE_VECTOR3, TYPE_VECTOR3I: return [snappedf(value.x, 0.00001), snappedf(value.y, 0.00001), snappedf(value.z, 0.00001)]
		TYPE_RECT2, TYPE_RECT2I: return [_plain(value.position), _plain(value.size)]
		TYPE_TRANSFORM2D: return [_plain(value.x), _plain(value.y), _plain(value.origin)]
		TYPE_TRANSFORM3D: return [_plain(value.basis.x), _plain(value.basis.y), _plain(value.basis.z), _plain(value.origin)]
		TYPE_ARRAY:
			var result: Array = []
			for item: Variant in value: result.append(_plain(item))
			return result
		TYPE_DICTIONARY:
			var result: Dictionary = {}
			for key: Variant in value: result[str(key)] = _plain(value[key])
			return result
	return value


func _safe_command_line() -> Array[String]:
	var result: Array[String] = []
	var redact_next := false
	for argument: String in OS.get_cmdline_args():
		var lower := argument.to_lower()
		var sensitive := false
		for marker: String in ["password", "access_token", "refresh_token", "authorization", "client_secret", "credential"]:
			if marker in lower: sensitive = true
		if redact_next or sensitive:
			result.append("<redacted>")
		else:
			result.append(argument)
		redact_next = sensitive and not "=" in argument
	return result


func _launch_classification() -> String:
	if OS.get_environment("ARENA_FLICKER_ACCEPTANCE") == "true":
		return "explicit_acceptance_harness"
	for argument: String in OS.get_cmdline_args():
		var normalized := argument.replace("\\", "/")
		if "/tests/" in normalized or normalized.begins_with("res://tests/"):
			return "test_scene_or_script_override"
		if normalized.ends_with(".tscn") and not normalized.ends_with("scenes/Main.tscn"):
			return "scene_override"
	return "project_main_without_scene_override"
