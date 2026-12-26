extends Control

const CombatReplayLoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const CombatReplayControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")
const CombatReplayDebugPanelScript := preload("res://scripts/combat_replay/CombatReplayDebugPanel.gd")
const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")
const CombatArenaRegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const _EDITABLE_ARENA_SCENE_PATH := "res://scenes/combat/arenas/Arena_Skirmish_V2.tscn"
const _EDITABLE_ARENA_CONTROLLER_PATH := "res://scripts/combat_replay/ReplayArenaController.gd"

@export_file("*.json") var manifest_fixture_path: String = "res://debug_fixtures/combat_replay/sample_manifest.json"
@export_file("*.json") var event_fixture_path: String = "res://debug_fixtures/combat_replay/sample_events.json"
@export_file("*.json") var checkpoint_fixture_path: String = "res://debug_fixtures/combat_replay/sample_checkpoints.json"

var _loader: CombatReplayLoaderScript = CombatReplayLoaderScript.new()
var _arena_registry: CombatArenaRegistryScript = CombatArenaRegistryScript.new()
var _current_arena_scene_path: String = _EDITABLE_ARENA_SCENE_PATH

@onready var _arena_surface: Control = %ArenaSurface as Control
@onready var _aoe_layer: Control = %AoeLayer as Control
@onready var _combatant_container: Control = %CombatantContainer as Control
@onready var _projectile_layer: Control = %ProjectileLayer as Control
@onready var _arena_viewport: SubViewport = %ArenaViewport as SubViewport
@onready var _arena_3d: Node = %Arena3D as Node
@onready var _controller: CombatReplayControllerScript = %ReplayController as CombatReplayControllerScript
@onready var _debug_panel: CombatReplayDebugPanelScript = %DebugPanel as CombatReplayDebugPanelScript
@onready var _exit_replay_btn: Button = %ExitReplayBtn as Button
@onready var _camera_zoom_in_btn: Button = %CameraZoomInBtn as Button
@onready var _camera_zoom_out_btn: Button = %CameraZoomOutBtn as Button
@onready var _camera_reset_btn: Button = %CameraResetBtn as Button
@onready var _camera_follow_selected_btn: Button = %CameraFollowSelectedBtn as Button

var _follow_selected_camera: bool = false
var _last_selected_combatant: Dictionary = {}
var _arena_camera_current_enabled: bool = false
var _exit_requested: bool = false


func _ready() -> void:
	theme = ThemeController.grid_theme
	_arena_3d = _resolve_arena_node()
	_set_arena_camera_current(true)
	_controller.setup(_arena_surface, _combatant_container, _projectile_layer, _aoe_layer, _arena_3d)

	_debug_panel.play_pause_requested.connect(_controller.toggle_playback)
	_debug_panel.next_event_requested.connect(_controller.step_event)
	_debug_panel.next_tick_requested.connect(_controller.step_tick)
	_debug_panel.reset_requested.connect(_controller.reset_replay)
	_debug_panel.replay_speed_changed.connect(_controller.set_replay_speed)
	_debug_panel.seek_requested.connect(_controller.seek_to_event_index)

	_controller.replay_loaded.connect(_debug_panel.set_replay_package)
	_controller.state_changed.connect(_debug_panel.update_state)
	_controller.state_changed.connect(_on_replay_state_changed)
	_controller.log_message.connect(_debug_panel.append_log)
	_controller.combatant_selected.connect(_on_combatant_selected)

	if not _arena_surface.resized.is_connected(_on_arena_resized):
		_arena_surface.resized.connect(_on_arena_resized)
	if _exit_replay_btn != null and not _exit_replay_btn.pressed.is_connected(_on_exit_replay_pressed):
		_exit_replay_btn.pressed.connect(_on_exit_replay_pressed)
	if _exit_replay_btn != null:
		_exit_replay_btn.text = "Вийти"
		_exit_replay_btn.tooltip_text = "Повернутись у кабінет гравця"
	if _camera_zoom_in_btn != null and not _camera_zoom_in_btn.pressed.is_connected(_on_camera_zoom_in_pressed):
		if _exit_replay_btn != null:
			_exit_replay_btn.text = "Вийти"
			_exit_replay_btn.tooltip_text = "Повернутись у кабінет гравця"
		_camera_zoom_in_btn.pressed.connect(_on_camera_zoom_in_pressed)
	if _camera_zoom_out_btn != null and not _camera_zoom_out_btn.pressed.is_connected(_on_camera_zoom_out_pressed):
		_camera_zoom_out_btn.pressed.connect(_on_camera_zoom_out_pressed)
	if _camera_reset_btn != null and not _camera_reset_btn.pressed.is_connected(_on_camera_reset_pressed):
		_camera_reset_btn.pressed.connect(_on_camera_reset_pressed)
	if _camera_reset_btn != null:
		_camera_reset_btn.text = "Frame Full Arena"
		_camera_reset_btn.tooltip_text = "Frame the full authoritative arena bounds"
	if _camera_follow_selected_btn != null and not _camera_follow_selected_btn.pressed.is_connected(_on_camera_follow_selected_pressed):
		_camera_follow_selected_btn.pressed.connect(_on_camera_follow_selected_pressed)

	_configure_exit_button()
	call_deferred("_bootstrap_replay_source")


func _configure_exit_button() -> void:
	if _exit_replay_btn == null:
		return
	_exit_replay_btn.visible = true
	_exit_replay_btn.text = "Вийти"
	_exit_replay_btn.tooltip_text = "Повернутись у кабінет гравця"


func inject_replay_inputs(
	manifest_input: Variant,
	event_chunk_input: Variant,
	checkpoint_input: Variant = null,
) -> void:
	var replay_package: Dictionary = _loader.load_replay_package(
		manifest_input,
		event_chunk_input,
		checkpoint_input,
	)
	_select_arena_for_manifest(replay_package.get("manifest", {}))
	_controller.load_replay_package(replay_package)


func inject_replay_package(replay_package: Dictionary) -> void:
	_select_arena_for_manifest(replay_package.get("manifest", {}))
	_controller.load_replay_package(replay_package)


func _bootstrap_replay_source() -> void:
	print("[CombatReplayScene] Replay scene opened.")
	var launch_payload: Dictionary = AppState.consume_replay_launch_payload()
	if launch_payload.is_empty():
		print("[CombatReplayScene] No launch payload found; using default fixture.")
		_debug_panel.append_log("[CombatReplayScene] No launch payload found; using default fixture.")
		_load_default_fixture()
		return

	var room_id: int = int(launch_payload.get("room_id", 0))
	var winner_team: String = str(launch_payload.get("winner_team", ""))
	var data_source: String = str(launch_payload.get("data_source", "unknown"))
	print("[CombatReplayScene] Replay launch payload received room_id=%d source=%s winner_team=%s" % [
		room_id,
		data_source,
		winner_team,
	])
	_debug_panel.append_log("[CombatReplayScene] Replay launch received room_id=%d source=%s winner_team=%s." % [
		room_id,
		data_source,
		winner_team,
	])

	var replay_package_variant: Variant = launch_payload.get("replay_package", {})
	if replay_package_variant is Dictionary:
		var replay_package: Dictionary = replay_package_variant as Dictionary
		if not replay_package.is_empty():
			inject_replay_package(replay_package)
			print("[CombatReplayScene] Replay scene opened successfully using replay package data_source=%s." % data_source)
			_debug_panel.append_log("[CombatReplayScene] Replay scene opened successfully using replay package data_source=%s." % data_source)
			return

	var replay_inputs_variant: Variant = launch_payload.get("replay_inputs", {})
	if replay_inputs_variant is Dictionary:
		var replay_inputs: Dictionary = replay_inputs_variant as Dictionary
		if replay_inputs.has("manifest") and replay_inputs.has("events"):
			inject_replay_inputs(
				replay_inputs.get("manifest", {}),
				replay_inputs.get("events", []),
				replay_inputs.get("checkpoints", null),
			)
			print("[CombatReplayScene] Replay scene opened successfully using injected replay inputs data_source=%s." % data_source)
			_debug_panel.append_log("[CombatReplayScene] Replay scene opened successfully using injected replay inputs data_source=%s." % data_source)
			return

	var debug_reason: String = str(launch_payload.get("debug_reason", "Replay data unavailable."))
	if data_source != "debug_fixture_fallback":
		print("[CombatReplayScene] Replay launch payload missing replay data room_id=%d data_source=%s reason=%s" % [
			room_id,
			data_source,
			debug_reason,
		])
		_debug_panel.append_log("[CombatReplayScene] Replay launch payload missing replay data room_id=%d data_source=%s reason=%s" % [
			room_id,
			data_source,
			debug_reason,
		])
		return
	print("[CombatReplayScene] Replay data unavailable room_id=%d; using default fixture. reason=%s" % [
		room_id,
		debug_reason,
	])
	_debug_panel.append_log("[CombatReplayScene] Replay data unavailable room_id=%d; using default fixture. reason=%s" % [
		room_id,
		debug_reason,
	])
	_load_default_fixture()


func _load_default_fixture() -> void:
	if manifest_fixture_path.strip_edges() == "" or event_fixture_path.strip_edges() == "":
		print("[CombatReplayScene] Replay scene failed to open fixture source; fixture paths are empty.")
		_debug_panel.append_log("[CombatReplayScene] Fixture paths are empty; waiting for injected replay JSON.")
		return
	print("[CombatReplayScene] Replay scene opened successfully using debug fixture fallback.")
	_debug_panel.append_log("[CombatReplayScene] Replay scene opened successfully using debug fixture fallback.")
	inject_replay_inputs(
		manifest_fixture_path,
		event_fixture_path,
		checkpoint_fixture_path if checkpoint_fixture_path.strip_edges() != "" else null,
	)


func _on_arena_resized() -> void:
	_controller.refresh_visuals()


func _on_exit_replay_pressed() -> void:
	if _exit_requested:
		return
	_exit_requested = true
	print("[CombatReplayScene] Exit requested")
	if _exit_replay_btn != null:
		_exit_replay_btn.disabled = true
	if _controller != null and _controller.has_method("stop_playback"):
		_controller.call("stop_playback")
	if _controller != null:
		_controller.set_process(false)
	_set_arena_camera_current(false)
	print("[CombatReplayScene] Replay stopped")
	print("[CombatReplayScene] Navigating to PlayerHub")
	UIManager.navigate_to("PlayerHub")


func _unhandled_input(event: InputEvent) -> void:
	if _exit_requested:
		return
	if _arena_3d == null or not is_instance_valid(_arena_3d):
		return
	if not _arena_3d.has_method("handle_replay_camera_input"):
		return
	if _ui_text_input_has_focus():
		return
	var key_event: InputEventKey = event as InputEventKey
	if key_event != null and key_event.pressed and not key_event.echo and key_event.keycode == KEY_F:
		_on_camera_follow_selected_pressed()
		get_viewport().set_input_as_handled()
		return
	var mouse_over_arena: bool = _is_mouse_over_arena_surface()
	var handled: Variant = _arena_3d.call("handle_replay_camera_input", event, mouse_over_arena)
	if bool(handled):
		get_viewport().set_input_as_handled()


func _on_camera_zoom_in_pressed() -> void:
	if _arena_3d != null and _arena_3d.has_method("zoom_camera"):
		_arena_3d.call("zoom_camera", -1.5)


func _on_camera_zoom_out_pressed() -> void:
	if _arena_3d != null and _arena_3d.has_method("zoom_camera"):
		_arena_3d.call("zoom_camera", 1.5)


func _on_camera_reset_pressed() -> void:
	_follow_selected_camera = false
	_update_follow_button_text()
	if _arena_3d != null and _arena_3d.has_method("reset_camera"):
		_arena_3d.call("reset_camera")


func _on_camera_follow_selected_pressed() -> void:
	_follow_selected_camera = not _follow_selected_camera
	_update_follow_button_text()
	_apply_camera_follow_snapshot(_last_selected_combatant)


func _on_combatant_selected(snapshot: Dictionary) -> void:
	_last_selected_combatant = snapshot.duplicate(true)
	_apply_camera_follow_snapshot(_last_selected_combatant)


func _on_replay_state_changed(snapshot: Dictionary) -> void:
	var selected: Dictionary = snapshot.get("selected_combatant", {})
	if not selected.is_empty():
		_last_selected_combatant = selected.duplicate(true)
		_apply_camera_follow_snapshot(_last_selected_combatant)


func _apply_camera_follow_snapshot(snapshot: Dictionary) -> void:
	if not _follow_selected_camera:
		return
	if snapshot.is_empty() or _arena_3d == null:
		return
	if not _arena_3d.has_method("server_cm_to_world_position") or not _arena_3d.has_method("set_camera_focus_position"):
		return
	var world_position: Variant = _arena_3d.call("server_cm_to_world_position", {
		"x": int(snapshot.get("position_x_cm", 0)),
		"z": int(snapshot.get("position_z_cm", 0)),
	})
	if world_position is Vector3:
		_arena_3d.call("set_camera_focus_position", world_position)


func _update_follow_button_text() -> void:
	if _camera_follow_selected_btn != null:
		_camera_follow_selected_btn.text = "Follow: On" if _follow_selected_camera else "Follow: Off"


func _ui_text_input_has_focus() -> bool:
	var focused: Control = get_viewport().gui_get_focus_owner()
	return focused is LineEdit or focused is TextEdit


func _is_mouse_over_arena_surface() -> bool:
	if _arena_surface == null or not is_instance_valid(_arena_surface):
		return false
	return _arena_surface.get_global_rect().has_point(get_global_mouse_position())


func _exit_tree() -> void:
	if _arena_camera_current_enabled and _is_arena_camera_controller_live():
		_set_arena_camera_current(false)
	else:
		_arena_camera_current_enabled = false


func _set_arena_camera_current(enabled: bool) -> void:
	if _arena_camera_current_enabled == enabled:
		return
	if _arena_3d == null or not is_instance_valid(_arena_3d):
		_arena_camera_current_enabled = false
		return
	if not _arena_3d.has_method("set_camera_current"):
		_arena_camera_current_enabled = false
		return
	if enabled and not _arena_3d.is_inside_tree():
		return
	if not enabled and not _arena_3d.is_inside_tree():
		_arena_camera_current_enabled = false
		return
	_arena_3d.call("set_camera_current", enabled)
	_arena_camera_current_enabled = enabled


func _is_arena_camera_controller_live() -> bool:
	return (
		_arena_3d != null
		and is_instance_valid(_arena_3d)
		and _arena_3d.is_inside_tree()
		and _arena_3d.has_method("set_camera_current")
	)


func _resolve_arena_node() -> Node:
	if _arena_3d != null:
		_log_arena_message("[CombatReplayScene] Arena node found name=%s scene_path=%s script=%s" % [
			_arena_3d.name,
			str(_arena_3d.scene_file_path),
			str(_arena_3d.get_script()),
		])
		if _is_editable_arena_instance(_arena_3d) and _has_replay_arena_interface(_arena_3d):
			_current_arena_scene_path = str(_arena_3d.scene_file_path)
			_log_arena_message("[CombatReplayScene] Editable arena found: %s" % _current_arena_scene_path)
			_log_arena_message("[CombatReplayScene] Arena controller found on editable arena.")
			return _arena_3d
		if _is_editable_arena_instance(_arena_3d):
			_log_arena_message("[CombatReplayScene] Editable arena found but arena controller/interface is missing.")
		else:
			_log_arena_message("[CombatReplayScene] Arena node is not the editable arena prototype; replacing it with editable arena.")
		var old_arena: Node = _arena_3d
		_set_arena_camera_current(false)
		var old_parent: Node = old_arena.get_parent()
		if old_parent != null:
			old_parent.remove_child(old_arena)
		old_arena.queue_free()
		_arena_3d = null

	var editable_arena: Node = _instantiate_editable_arena()
	if _has_replay_arena_interface(editable_arena):
		_log_arena_message("[CombatReplayScene] Editable arena found via runtime instance: %s" % _current_arena_scene_path)
		_log_arena_message("[CombatReplayScene] Editable arena active: %s" % _current_arena_scene_path)
		_log_arena_message("[CombatReplayScene] Arena controller found on editable arena.")
		return editable_arena

	if editable_arena != null:
		_log_arena_message("[CombatReplayScene] Editable arena runtime instance is missing arena controller/interface.")
		editable_arena.queue_free()

	_log_arena_message("[CombatReplayScene] Fallback generated arena active because: editable arena missing or missing replay interface.")
	var fallback_arena: Node3D = CombatReplayArena3DScript.new()
	fallback_arena.name = "Arena3D"
	if _arena_viewport != null:
		_arena_viewport.add_child(fallback_arena)
	return fallback_arena


func _instantiate_editable_arena() -> Node:
	if _arena_viewport == null:
		_log_arena_message("[CombatReplayScene] Arena viewport missing; cannot instance editable arena.")
		return null

	var packed_scene: PackedScene = load(_current_arena_scene_path) as PackedScene
	if packed_scene == null:
		_log_arena_message("[CombatReplayScene] Editable arena scene load failed: %s" % _current_arena_scene_path)
		return null
	var arena_instance: Node = packed_scene.instantiate()
	if arena_instance == null:
		_log_arena_message("[CombatReplayScene] Editable arena scene instantiate failed: %s" % _current_arena_scene_path)
		return null
	var loaded_root_name: String = str(arena_instance.name)
	arena_instance.name = "Arena3D"
	_arena_viewport.add_child(arena_instance)
	_log_arena_message("[CombatReplayScene] Arena scene instantiated loaded_root=%s runtime_root=%s source=%s" % [
		loaded_root_name,
		str(arena_instance.name),
		_current_arena_scene_path,
	])
	return arena_instance


func _is_editable_arena_instance(arena_node: Node) -> bool:
	if arena_node == null:
		return false
	if str(arena_node.scene_file_path) == _current_arena_scene_path:
		return true
	var script_resource: Resource = arena_node.get_script() as Resource
	return script_resource != null and str(script_resource.resource_path) == _EDITABLE_ARENA_CONTROLLER_PATH



func _has_replay_arena_interface(arena_node: Node) -> bool:
	if arena_node == null:
		return false
	return (
		arena_node.has_method("get_combatant_root")
		and arena_node.has_method("get_projectile_root")
		and arena_node.has_method("get_aoe_root")
		and arena_node.has_method("server_cm_to_world_position")
	)


func _select_arena_for_manifest(manifest: Dictionary) -> void:
	if _arena_viewport == null:
		return

	var requested_arena_id: String = str(manifest.get("arena_id", "")).strip_edges()
	var scene_path: String = _arena_registry.get_scene_path(requested_arena_id)
	_log_arena_message("[CombatReplayScene] Arena requested arena_id=%s" % (requested_arena_id if requested_arena_id != "" else CombatArenaRegistryScript.DEFAULT_ARENA_ID))
	if scene_path == "":
		scene_path = CombatArenaRegistryScript.DEBUG_FALLBACK_SCENE_PATH
		_log_arena_message("[CombatReplayScene] Fallback generated arena active because: arena_id not registered. scene_path=%s" % scene_path)
	else:
		_log_arena_message("[CombatReplayScene] Arena resolved scene_path=%s" % scene_path)

	if _arena_3d != null and is_instance_valid(_arena_3d) and str(_arena_3d.scene_file_path) == scene_path:
		_validate_current_arena_against_manifest(manifest)
		_log_active_arena_metadata(manifest, false)
		return

	if _arena_3d != null and is_instance_valid(_arena_3d):
		_set_arena_camera_current(false)
		var old_parent: Node = _arena_3d.get_parent()
		if old_parent != null:
			old_parent.remove_child(_arena_3d)
		_arena_3d.queue_free()

	_current_arena_scene_path = scene_path
	_arena_3d = _instantiate_editable_arena()
	if _arena_3d == null or not _has_replay_arena_interface(_arena_3d):
		_log_arena_message("[CombatReplayScene] Fallback generated arena active because: arena scene missing replay interface.")
		var fallback_arena: Node3D = CombatReplayArena3DScript.new()
		fallback_arena.name = "Arena3D"
		_arena_viewport.add_child(fallback_arena)
		_arena_3d = fallback_arena

	_set_arena_camera_current(true)
	_controller.setup(_arena_surface, _combatant_container, _projectile_layer, _aoe_layer, _arena_3d)
	_validate_current_arena_against_manifest(manifest)
	_log_active_arena_metadata(manifest, _current_arena_scene_path == CombatArenaRegistryScript.DEBUG_FALLBACK_SCENE_PATH)


func _validate_current_arena_against_manifest(manifest: Dictionary) -> void:
	if _arena_3d == null or not _arena_3d.has_method("validate_against_manifest"):
		_log_arena_message("[CombatReplayScene] Arena metadata validation unavailable.")
		return
	var valid: bool = bool(_arena_3d.call("validate_against_manifest", manifest))
	var checksum_text: String = "match" if valid else "mismatch"
	_log_arena_message("[CombatReplayScene] Arena metadata checksum/version validation: %s" % checksum_text)
	if _arena_3d.has_method("validate_gameplay_obstacles"):
		_arena_3d.call("validate_gameplay_obstacles", manifest)


func _log_active_arena_metadata(manifest: Dictionary, fallback_used: bool) -> void:
	if _arena_3d == null:
		return
	var root_name: String = str(_arena_3d.name)
	var scene_path: String = str(_arena_3d.scene_file_path)
	var metadata_id: String = str(_arena_3d.call("get_arena_id")) if _arena_3d.has_method("get_arena_id") else ""
	var metadata_version: int = int(_arena_3d.call("get_arena_version")) if _arena_3d.has_method("get_arena_version") else 0
	var metadata_checksum: String = str(_arena_3d.call("get_arena_checksum")) if _arena_3d.has_method("get_arena_checksum") else ""
	_log_arena_message("[CombatReplayScene] Arena loaded root=%s scene_path=%s metadata_id=%s metadata_version=%d metadata_checksum=%s manifest_id=%s manifest_version=%d manifest_checksum=%s fallback=%s" % [
		root_name,
		scene_path,
		metadata_id,
		metadata_version,
		metadata_checksum,
		str(manifest.get("arena_id", "")),
		int(manifest.get("arena_version", 0)),
		str(manifest.get("arena_checksum", "")),
		str(fallback_used).to_lower(),
	])
	if fallback_used:
		_log_arena_message("[CombatReplayScene] Fallback generated arena active because: editable arena could not be loaded.")
	else:
		_log_arena_message("[CombatReplayScene] Editable arena active: %s" % scene_path)


func _log_arena_message(message: String) -> void:
	print(message)
	if _debug_panel != null:
		_debug_panel.append_log(message)
