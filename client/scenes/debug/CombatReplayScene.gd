extends Control

const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const CombatProfileButton := preload("res://scripts/ui/components/CombatProfileButton.gd")
var _battle_profile: CombatProfileButton
const CombatReplayLoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const CombatReplayControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")
const CombatReplayDebugPanelScript := preload("res://scripts/combat_replay/CombatReplayDebugPanel.gd")
const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")
const CombatArenaRegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const CombatLogFormatterScript := preload("res://scripts/combat_replay/CombatLogFormatter.gd")
const _EDITABLE_ARENA_SCENE_PATH := "res://scenes/combat/arenas/Arena_Skirmish_V2.tscn"
const _EDITABLE_ARENA_CONTROLLER_PATH := "res://scripts/combat_replay/ReplayArenaController.gd"
const _BATTLE_LOG_MAX_LINES := 80
const PresentationText := preload("res://scripts/combat_replay/ReplayPresentationText.gd")
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
const SponsorPlacement := preload("res://scripts/ui/experience/SponsorPlacement.gd")
const PhysicalBoardDelivery := preload("res://scripts/combat_replay/PhysicalBoardDelivery.gd")
const RaidFlow := preload("res://scripts/raid/RaidClientFlow.gd")
var _broadcast_sponsors: Array[SponsorPlacement] = []
var _arena_sponsor_mesh: MeshInstance3D
var _arena_sponsor_material: StandardMaterial3D
var _match_sponsorship_enabled := false
var _physical_boards: Node
var _log_event_index: int = -1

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
var _log_formatter: CombatLogFormatterScript = CombatLogFormatterScript.new()
var _team_a_health_list: VBoxContainer
var _team_b_health_list: VBoxContainer
var _battle_log_text: RichTextLabel
var _health_rows: Dictionary = {}
var _battle_log_lines: Array[String] = []
var _last_logged_event_key: String = ""
var _batch_battle_log_render: bool = false
const ArenaText := preload("res://scripts/arena/ArenaText.gd")
const Moments := preload("res://scripts/arena/ArenaTacticMoments.gd")
var _arena_room := 0
var _arena_battle := ""
var _arena_scope: Array = []
var _arena_return_timer: Timer
var _tactic_cue: PanelContainer
var _tactic_title: Label
var _tactic_detail: Label
var _cue_at_ms := 0.0
var _cue_until_ms := 0.0
var _cue_score := 0
var _cue_actor := ""
var _cue_reason := ""
var _arena_badges: Dictionary = {}
var _roster_tags: Dictionary = {}


func _ready() -> void:
	theme = ThemeController.grid_theme
	_arena_3d = _resolve_arena_node()
	_set_arena_camera_current(true)
	_controller.setup(_arena_surface, _combatant_container, _projectile_layer, _aoe_layer, _arena_3d)
	_build_combat_overlay()
	_polish_player_layout()
	_build_sponsorship_venue()
	_camera_zoom_in_btn.text = Words.text("Zoom in")
	_camera_zoom_out_btn.text = Words.text("Zoom out")

	_debug_panel.play_pause_requested.connect(_controller.toggle_playback)
	_debug_panel.next_event_requested.connect(_controller.step_event)
	_debug_panel.next_tick_requested.connect(_controller.step_tick)
	_debug_panel.reset_requested.connect(_reset_combat_overlay)
	_debug_panel.reset_requested.connect(_controller.reset_replay)
	_debug_panel.replay_speed_changed.connect(_controller.set_replay_speed)
	_debug_panel.seek_requested.connect(_controller.seek_to_event_index)
	_debug_panel.camera_preset_requested.connect(_on_camera_preset)

	_controller.replay_loaded.connect(_debug_panel.set_replay_package)
	_controller.state_changed.connect(_debug_panel.update_state)
	_controller.state_changed.connect(_on_replay_state_changed)
	_controller.log_message.connect(_debug_panel.append_log)
	_controller.combatant_selected.connect(_on_combatant_selected)

	if not _arena_surface.resized.is_connected(_on_arena_resized):
		_arena_surface.resized.connect(_on_arena_resized)
	if _exit_replay_btn != null and not _exit_replay_btn.pressed.is_connected(_on_exit_replay_pressed):
		_exit_replay_btn.pressed.connect(_on_exit_replay_pressed)
	if _camera_zoom_in_btn != null and not _camera_zoom_in_btn.pressed.is_connected(_on_camera_zoom_in_pressed):
		_camera_zoom_in_btn.pressed.connect(_on_camera_zoom_in_pressed)
	if _camera_zoom_out_btn != null and not _camera_zoom_out_btn.pressed.is_connected(_on_camera_zoom_out_pressed):
		_camera_zoom_out_btn.pressed.connect(_on_camera_zoom_out_pressed)
	if _camera_reset_btn != null and not _camera_reset_btn.pressed.is_connected(_on_camera_reset_pressed):
		_camera_reset_btn.pressed.connect(_on_camera_reset_pressed)
	if _camera_reset_btn != null:
		_camera_reset_btn.text = Words.text("Full arena")
		_camera_reset_btn.tooltip_text = Words.text("Zoom out to see the whole arena")
	if _camera_follow_selected_btn != null and not _camera_follow_selected_btn.pressed.is_connected(_on_camera_follow_selected_pressed):
		_camera_follow_selected_btn.pressed.connect(_on_camera_follow_selected_pressed)

	_update_follow_button_text()
	_configure_exit_button()
	_controller.playback_finished.connect(_on_playback_finished)
	_arena_return_timer = Timer.new()
	_arena_return_timer.one_shot = true
	_arena_return_timer.timeout.connect(_return_after_finish)
	add_child(_arena_return_timer)
	_show_replay_loading_cover()
	call_deferred("_bootstrap_replay_source")


func _configure_exit_button() -> void:
	if _exit_replay_btn == null:
		return
	_exit_replay_btn.visible = true
	_exit_replay_btn.text = Words.text("Back to hub")
	_exit_replay_btn.tooltip_text = Words.text("Return to the player cabinet.")


func inject_replay_inputs(
	manifest_input: Variant,
	event_chunk_input: Variant,
	checkpoint_input: Variant = null,
) -> void:
	_reset_combat_overlay()
	var replay_package: Dictionary = _loader.load_replay_package(
		manifest_input,
		event_chunk_input,
		checkpoint_input,
	)
	_install_checked_replay_package(replay_package)


func inject_replay_package(replay_package: Dictionary) -> void:
	_reset_combat_overlay()
	_install_checked_replay_package(replay_package)


func _install_checked_replay_package(replay_package: Dictionary) -> void:
	if _battle_profile != null:
		_battle_profile._invalidate()
	# Injected packages can bypass the loader, so never rely on their `ok` flag
	# for geometry compatibility. This includes packages from normal game entry.
	if not bool(replay_package.get("ok", false)):
		_controller.load_replay_package(replay_package)
		return
	var manifest: Dictionary = replay_package.get("manifest", {})
	var check: Dictionary = _arena_registry.validate_replay_arena(
		str(manifest.get("arena_id", "")), int(manifest.get("arena_version", 0)),
		str(manifest.get("arena_checksum", "")))
	if not bool(check.get("ok", false)):
		_controller.load_replay_package({"ok": false, "code": "ARENA_CONTRACT_MISMATCH", "error": str(check.get("error", "Replay arena unavailable."))})
		return
	var initial: Dictionary = replay_package.get("initial_state", manifest.get("initial_state", {}))
	var identity: Dictionary = _arena_registry.validate_manifest_initial_identity(manifest, initial)
	if bool(identity.get("ok", false)) and manifest.get("initial_state") is Dictionary:
		identity = _arena_registry.validate_manifest_initial_identity(manifest, manifest.initial_state)
	if not bool(identity.get("ok", false)):
		_controller.load_replay_package({"ok": false, "code": "ARENA_CONTRACT_MISMATCH", "error": str(identity.get("error", "Replay arena identity mismatch."))})
		return
	if not _select_arena_for_manifest(manifest):
		_controller.load_replay_package({"ok": false, "code": "ARENA_SCENE_UNAVAILABLE", "error": "The replay arena scene is missing or incompatible."})
		return
	if _arena_room > 0 and not _matches_arena_handoff(replay_package):
		_controller.load_replay_package({"ok":false, "code":"REPLAY_STREAM_MISMATCH", "error":Words.text("Recording incomplete. Return to Arena and reopen.")})
		return
	if _arena_room > 0 and _arena_3d.has_method("set_arena_shot"):
		_arena_3d.call("set_arena_shot", "auto")
		_build_arena_badges(initial)
	_controller.load_replay_package(replay_package)
	if _battle_profile != null:
		_battle_profile.bind_replay(initial, str(manifest.get("battle_uuid", "")))


func _build_combat_overlay() -> void:
	if _arena_surface == null:
		return
	if _team_a_health_list != null:
		return
	var left_panel: PanelContainer = _hud_panel("TeamAHealthPanel", 12.0, 76.0, 268.0, 260.0)
	_team_a_health_list = _build_health_list(left_panel, "Team A")
	_arena_surface.add_child(left_panel)

	var right_panel: PanelContainer = _hud_panel("TeamBHealthPanel", -280.0, 76.0, 268.0, 260.0)
	right_panel.anchor_left = 1.0
	right_panel.anchor_right = 1.0
	right_panel.offset_left = -280.0
	right_panel.offset_right = -12.0
	_team_b_health_list = _build_health_list(right_panel, "Team B")
	_arena_surface.add_child(right_panel)

	var log_panel: PanelContainer = _hud_panel("BattleLogPanel", 280.0, -184.0, 380.0, 172.0)
	log_panel.anchor_top = 1.0
	log_panel.anchor_bottom = 1.0
	log_panel.offset_top = -184.0
	log_panel.offset_bottom = -12.0
	var log_margin: MarginContainer = _hud_margin()
	log_panel.add_child(log_margin)
	var log_box: VBoxContainer = VBoxContainer.new()
	log_box.add_theme_constant_override("separation", 4)
	log_margin.add_child(log_box)
	var title: Label = _hud_title(Words.text("Battle log"))
	var heading := HBoxContainer.new()
	log_box.add_child(heading)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	heading.add_child(title)
	_battle_profile = CombatProfileButton.new()
	heading.add_child(_battle_profile)
	_battle_log_text = RichTextLabel.new()
	_battle_log_text.name = "BattleLogText"
	_battle_log_text.bbcode_enabled = true
	_battle_log_text.scroll_following = true
	_battle_log_text.fit_content = false
	_battle_log_text.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_battle_log_text.mouse_filter = Control.MOUSE_FILTER_IGNORE
	log_box.add_child(_battle_log_text)
	_arena_surface.add_child(log_panel)


func _build_health_list(panel: PanelContainer, title_text: String) -> VBoxContainer:
	var margin: MarginContainer = _hud_margin()
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "%sList" % title_text.replace(" ", "")
	box.add_theme_constant_override("separation", 6)
	margin.add_child(box)
	box.add_child(_hud_title(Words.text(title_text)))
	return box


func _hud_panel(node_name: String, x: float, y: float, width: float, height: float) -> PanelContainer:
	var panel: PanelContainer = PanelContainer.new()
	panel.name = node_name
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.position = Vector2(x, y)
	panel.custom_minimum_size = Vector2(width, height)
	panel.size = Vector2(width, height)
	panel.add_theme_stylebox_override("panel", _hud_style())
	return panel


func _hud_margin() -> MarginContainer:
	var margin: MarginContainer = MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 8)
	margin.add_theme_constant_override("margin_top", 8)
	margin.add_theme_constant_override("margin_right", 8)
	margin.add_theme_constant_override("margin_bottom", 8)
	return margin


func _hud_title(text: String) -> Label:
	var label: Label = Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", 12)
	label.add_theme_color_override("font_color", Color(0.70, 0.93, 1.0, 1.0))
	return label


func _hud_style() -> StyleBoxFlat:
	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = Color(0.015, 0.021, 0.035, 0.82)
	style.border_color = Color(0.22, 0.34, 0.48, 0.88)
	style.set_border_width_all(1)
	style.corner_radius_top_left = 6
	style.corner_radius_top_right = 6
	style.corner_radius_bottom_left = 6
	style.corner_radius_bottom_right = 6
	return style


func _reset_combat_overlay() -> void:
	_health_rows.clear()
	_battle_log_lines.clear()
	_last_logged_event_key = ""
	_log_event_index = -1
	if _team_a_health_list != null:
		_clear_health_list(_team_a_health_list, "Team A")
	if _team_b_health_list != null:
		_clear_health_list(_team_b_health_list, "Team B")
	if _battle_log_text != null:
		_battle_log_text.text = ""


func _show_replay_loading_cover() -> void:
	# Compatibility compiles new material variants on their first draw. Present
	# the loading notice before enabling that viewport, then warm behind it.
	_arena_viewport.render_target_update_mode = SubViewport.UPDATE_DISABLED
	var cover := ColorRect.new()
	cover.name = "ReplayLoadingCover"
	cover.color = Color(0.01, 0.016, 0.03, 1.0)
	cover.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	cover.z_index = 100
	cover.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(cover)
	var center := CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	cover.add_child(center)
	var column := VBoxContainer.new()
	column.add_theme_constant_override("separation", 16)
	center.add_child(column)
	for caption: String in ["Preparing replay…", "The first load can take a moment."]:
		var label := Label.new()
		label.text = Words.text(caption)
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		label.add_theme_font_size_override("font_size", 24 if column.get_child_count() == 0 else 16)
		column.add_child(label)


func _bootstrap_replay_source() -> void:
	# The headless display server never emits frame_post_draw. A real renderer
	# still shows the loading cover through the first fully constructed frame.
	var drawing := DisplayServer.get_name() != "headless"
	if drawing:
		await RenderingServer.frame_post_draw
	if not is_inside_tree() or _exit_requested:
		return
	await get_tree().process_frame
	if not is_inside_tree() or _exit_requested:
		return
	_arena_viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	if _controller._replay_package.is_empty():
		_load_replay_source()
	if drawing:
		await RenderingServer.frame_post_draw
	if not is_inside_tree() or _exit_requested:
		return
	var cover := get_node_or_null("ReplayLoadingCover")
	if cover != null:
		remove_child(cover)
		cover.queue_free()


func _load_replay_source() -> void:
	print("[CombatReplayScene] Replay scene opened.")
	var launch_payload: Dictionary = AppState.consume_replay_launch_payload()
	if launch_payload.is_empty():
		print("[CombatReplayScene] No launch payload found; using default fixture.")
		_debug_panel.append_log("[CombatReplayScene] No launch payload found; using default fixture.")
		_load_default_fixture()
		return

	# Canonical Raid UUIDs never enter the numeric PvP room conversion path.
	var room_id := 0
	if str(launch_payload.get("data_source", "")) != "raid-v2-canonical" and (launch_payload.get("room_id") is int or launch_payload.get("room_id") is float):
		room_id = int(launch_payload.room_id)
	if bool(launch_payload.get("arena_return_result", false)) and room_id > 0:
		_arena_room = room_id
		_arena_battle = str(launch_payload.get("battle_uuid", ""))
		_arena_scope = _viewer_scope()
		_exit_replay_btn.text = Words.text("Skip to result")
		_exit_replay_btn.tooltip_text = Words.text("Show the server result without changing the battle.")
		_build_tactic_cue()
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
			if not _accept_loaded_replay(launch_payload):
				return
			_configure_replay_sponsorship(launch_payload, _controller._replay_package)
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
			if not _accept_loaded_replay(launch_payload):
				return
			_configure_replay_sponsorship(launch_payload, _controller._replay_package)
			print("[CombatReplayScene] Replay scene opened successfully using injected replay inputs data_source=%s." % data_source)
			_debug_panel.append_log("[CombatReplayScene] Replay scene opened successfully using injected replay inputs data_source=%s." % data_source)
			return

	var debug_reason: String = str(launch_payload.get("debug_reason", "Replay data unavailable."))
	if _arena_room > 0:
		_show_incomplete()
		return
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


func _matches_arena_handoff(package: Dictionary) -> bool:
	var manifest: Dictionary = package.get("manifest", {})
	if _arena_battle.is_empty() or str(manifest.get("battle_uuid", "")) != _arena_battle:
		return false
	if int(manifest.get("room_id") if manifest.get("room_id") != null else -1) != _arena_room:
		return false
	var events: Array = package.get("events", [])
	if events.is_empty() or int(manifest.get("event_count", 0)) != events.size():
		return false
	var first := int(events[0].get("seq", -1))
	for i in events.size():
		if events[i].get("battle_uuid") != _arena_battle or int(events[i].get("seq", -1)) != first + i:
			return false
	for checkpoint: Dictionary in package.get("checkpoints", []):
		if checkpoint.get("battle_uuid") != _arena_battle or int(checkpoint.get("seq_after", -1)) > events.size():
			return false
	return true


func _accept_loaded_replay(launch: Dictionary) -> bool:
	if not bool(_controller._replay_package.get("ok", false)):
		_show_incomplete()
		return false
	if _arena_room > 0 and bool(launch.get("arena_autoplay", false)):
		_controller.play()
	return true


func _show_incomplete() -> void:
	_debug_panel._meta_label.text = Words.text("Recording incomplete. Return to Arena and reopen.")
	if _arena_room > 0:
		_exit_replay_btn.text = Words.text("Back to Arena")


func _viewer_scope() -> Array:
	return [AppState.user_id(), AppState.session_epoch(), ServerConfig.base_url()]


func _on_playback_finished() -> void:
	# Only natural playback can auto-return. Scrubbing to the last frame,
	# previewing a fixture and Raid playback never navigate on their own.
	if _arena_room > 0 and not _exit_requested:
		_arena_return_timer.start(1.25)


func _return_after_finish() -> void:
	if not is_inside_tree() or _exit_requested or not is_visible_in_tree() or UIManager.get("_current_scene") != self:
		return
	if _viewer_scope() != _arena_scope or _controller._is_playing or _controller._applied_event_count != _controller._events.size():
		return
	_on_exit_replay_pressed()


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
	if _arena_room > 0 and not _controller._is_playing:
		_controller._frame_presentation_camera(true)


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
	if _arena_room > 0 and _viewer_scope() == _arena_scope:
		ArenaText.request_result(_arena_room, _arena_battle)
		UIManager.navigate_to("Arena")
		return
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
	var focused: Control = get_viewport().gui_get_focus_owner()
	if key_event != null and key_event.pressed and not key_event.echo and not focused is Range and not focused is BaseButton:
		if key_event.keycode == KEY_SPACE:
			_controller.toggle_playback()
			get_viewport().set_input_as_handled()
			return
		if key_event.keycode in [KEY_LEFT, KEY_RIGHT]:
			var seconds: float = float(_debug_panel._last_snapshot.get("current_time_ms", 0)) / 1000.0
			_debug_panel.seek_seconds(maxf(0.0, seconds + (-5.0 if key_event.keycode == KEY_LEFT else 5.0)))
			get_viewport().set_input_as_handled()
			return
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
	if _arena_room > 0 and _arena_3d.has_method("set_arena_shot"):
		_arena_3d.call("set_arena_shot", "overview")
		return
	if _arena_3d != null and _arena_3d.has_method("reset_camera"):
		_arena_3d.call("reset_camera")


func _on_camera_follow_selected_pressed() -> void:
	_follow_selected_camera = not _follow_selected_camera
	_update_follow_button_text()
	_apply_camera_follow_snapshot(_last_selected_combatant)


func _on_camera_preset(preset: String) -> void:
	_follow_selected_camera = preset == "follow"
	_update_follow_button_text()
	if _arena_3d == null:
		return
	if _arena_room > 0 and _arena_3d.has_method("set_arena_shot"):
		_arena_3d.call("set_arena_shot", "manual" if preset == "follow" else preset)
		if preset == "follow":
			_apply_camera_follow_snapshot(_last_selected_combatant)
		else:
			_controller._frame_presentation_camera(true)
		return
	if preset == "overview":
		_on_camera_reset_pressed()
	elif preset == "action":
		_controller.refresh_visuals()
		if _arena_3d.has_method("zoom_camera"):
			_arena_3d.call("zoom_camera", -6.0)
	else:
		_apply_camera_follow_snapshot(_last_selected_combatant)


func _on_combatant_selected(snapshot: Dictionary) -> void:
	_last_selected_combatant = snapshot.duplicate(true)
	_apply_camera_follow_snapshot(_last_selected_combatant)


var _profile_replay_scene := OS.get_environment("REPLAY_PROFILE") == "1"
var _profile_last_state: Dictionary = {}

func _on_replay_state_changed(snapshot: Dictionary) -> void:
	if is_instance_valid(_physical_boards):
		_physical_boards.set_battle_time(float(snapshot.get("current_time_ms", 0.0)))
	var profile_start := Time.get_ticks_usec() if _profile_replay_scene else 0
	var selected: Dictionary = snapshot.get("selected_combatant", {})
	if not selected.is_empty():
		_last_selected_combatant = selected.duplicate(true)
		_apply_camera_follow_snapshot(_last_selected_combatant)
	var combatants: Array = _as_array(snapshot.get("combatants", []))
	var profile_health_start := Time.get_ticks_usec() if _profile_replay_scene else 0
	_update_health_panels(combatants)
	var profile_health := Time.get_ticks_usec() - profile_health_start if _profile_replay_scene else 0
	var event_index: int = int(snapshot.get("current_event_index", -1))
	if _arena_return_timer != null and (bool(snapshot.get("is_playing", false)) or event_index + 1 < int(snapshot.get("total_events", 0))):
		_arena_return_timer.stop()
	if event_index < _log_event_index:
		_reset_cue()
		_battle_log_lines.clear()
		_last_logged_event_key = ""
		_log_event_index = -1
		_battle_log_text.text = ""
	# Seeking can append hundreds of recorded lines in one state update. Keep
	# formatting/deduplication/capping identical and parse RichText only once.
	_batch_battle_log_render = true
	var changed := event_index != _log_event_index
	for event: Dictionary in _controller.get_event_range(_log_event_index + 1, event_index):
		_append_battle_log_event(event, combatants)
		if _tactic_cue != null and float(event.get("time_ms", 0)) + 1700.0 >= float(snapshot.get("current_time_ms", 0)):
			_consider_cue(event, combatants)
	if _tactic_cue != null and float(snapshot.get("current_time_ms", 0)) >= _cue_until_ms:
		_reset_cue()
	_batch_battle_log_render = false
	if changed and _battle_log_text != null:
		_battle_log_text.text = "\n".join(_battle_log_lines)
	_log_event_index = event_index
	if not bool(snapshot.get("is_playing", false)):
		_place_arena_badges()
	if _profile_replay_scene:
		_profile_last_state = {"total_us": Time.get_ticks_usec() - profile_start, "health_us": profile_health,
			"log_us": Time.get_ticks_usec() - profile_health_start - profile_health}


func _update_health_panels(combatants: Array) -> void:
	var active_ids: Dictionary = {}
	for item: Variant in combatants:
		if not (item is Dictionary):
			continue
		var snapshot: Dictionary = item as Dictionary
		var combatant_id: String = str(snapshot.get("combatant_id", "")).strip_edges()
		if combatant_id == "":
			continue
		active_ids[combatant_id] = true
		var team: String = str(snapshot.get("team_id", "")).strip_edges().to_lower()
		var parent_list: VBoxContainer = _team_b_health_list if team == "b" else _team_a_health_list
		var row: Dictionary = _health_rows.get(combatant_id, {}) as Dictionary
		var root_candidate: Variant = row.get("root", null)
		var root_node: Node = root_candidate as Node
		if row.is_empty() or root_node == null or not is_instance_valid(root_node):
			row = _create_health_row(parent_list, combatant_id)
			_health_rows[combatant_id] = row
		_update_health_row(row, snapshot)

	for key: Variant in _health_rows.keys():
		var combatant_key: String = str(key)
		if active_ids.has(combatant_key):
			continue
		var stale_row: Dictionary = _health_rows.get(combatant_key, {}) as Dictionary
		var root: Control = stale_row.get("root", null) as Control
		if root != null and is_instance_valid(root):
			root.queue_free()
		_health_rows.erase(combatant_key)


func _create_health_row(parent: VBoxContainer, combatant_id: String) -> Dictionary:
	var row_root: VBoxContainer = VBoxContainer.new()
	row_root.name = "Health_%s" % combatant_id.replace("-", "_")
	row_root.add_theme_constant_override("separation", 2)
	if parent != null:
		parent.add_child(row_root)

	var top: HBoxContainer = HBoxContainer.new()
	top.add_theme_constant_override("separation", 4)
	row_root.add_child(top)
	var name_label: Label = Label.new()
	name_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	name_label.add_theme_font_size_override("font_size", 14)
	name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	top.add_child(name_label)
	var state_label: Label = Label.new()
	state_label.add_theme_font_size_override("font_size", 12)
	row_root.add_child(state_label)

	var hp_bar: ProgressBar = ProgressBar.new()
	hp_bar.min_value = 0
	hp_bar.max_value = 100
	hp_bar.show_percentage = false
	hp_bar.custom_minimum_size = Vector2(0.0, 10.0)
	var fill := StyleBoxFlat.new()
	fill.bg_color = Color("48cbff") if parent == _team_a_health_list else Color("ff7966")
	fill.set_corner_radius_all(4)
	hp_bar.add_theme_stylebox_override("fill", fill)
	var background := StyleBoxFlat.new()
	background.bg_color = Color("344050")
	background.set_corner_radius_all(4)
	hp_bar.add_theme_stylebox_override("background", background)
	row_root.add_child(hp_bar)
	var sta_bar := ProgressBar.new()
	sta_bar.show_percentage = false
	sta_bar.custom_minimum_size = Vector2(0, 4)
	var sta_fill := StyleBoxFlat.new()
	sta_fill.bg_color = Color("f5c66b")
	sta_fill.set_corner_radius_all(2)
	sta_bar.add_theme_stylebox_override("fill", sta_fill)
	sta_bar.add_theme_stylebox_override("background", background)
	row_root.add_child(sta_bar)

	var hp_label: Label = Label.new()
	hp_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hp_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hp_label.add_theme_font_size_override("font_size", 12)
	row_root.add_child(hp_label)
	return {
		"root": row_root,
		"name": name_label,
		"state": state_label,
		"bar": hp_bar,
		"sta": sta_bar,
		"hp": hp_label,
	}


func _update_health_row(row: Dictionary, snapshot: Dictionary) -> void:
	var name_label: Label = row.get("name", null) as Label
	var state_label: Label = row.get("state", null) as Label
	var hp_bar: ProgressBar = row.get("bar", null) as ProgressBar
	var hp_label: Label = row.get("hp", null) as Label
	var max_hp: int = max(1, int(snapshot.get("max_hp", 1)))
	var hp: int = clamp(int(snapshot.get("hp", max_hp)), 0, max_hp)
	if name_label != null:
		var display_name: String = str(snapshot.get("display_name", "")).strip_edges()
		name_label.text = display_name if display_name != "" else str(snapshot.get("combatant_id", "unknown"))
		var tag := str(_roster_tags.get(snapshot.get("combatant_id", ""), ""))
		if not tag.is_empty():
			name_label.text = tag + "  " + name_label.text
			name_label.add_theme_color_override("font_color", Color("81ddff") if tag.begins_with("A") else Color("ffac98"))
		name_label.tooltip_text = "%s · %s" % [name_label.text, str(snapshot.get("combatant_id", ""))]
	if state_label != null:
		state_label.text = _combatant_state_text(snapshot)
		state_label.add_theme_color_override("font_color", PresentationText.state_color(snapshot))
	if hp_bar != null:
		hp_bar.max_value = max_hp
		hp_bar.value = hp
	var sta_bar: ProgressBar = row.get("sta")
	if sta_bar != null:
		var initial: Dictionary = _controller._replay_package.get("initial_state", {})
		if not sta_bar.has_meta("max_known"):
			for who: Dictionary in initial.get("participants", []):
				if who.get("combatant_id") == snapshot.get("combatant_id"):
					sta_bar.max_value = maxf(1.0, float(who.get("max_stamina", who.get("starting_stamina", 1))))
					sta_bar.set_meta("max_known", true)
					break
		sta_bar.value = float(snapshot.get("stamina", 0))
	if hp_label != null:
		hp_label.text = "HP  %d / %d     STA  %s" % [hp, max_hp, Stats.format_number(snapshot.get("stamina"))]
		hp_label.tooltip_text = Stats.replay_tooltip(snapshot)


func _combatant_state_text(snapshot: Dictionary) -> String:
	return PresentationText.fighter_state(snapshot)


func _append_battle_log_event(event_variant: Variant, combatants: Array) -> void:
	if not (event_variant is Dictionary):
		return
	var event: Dictionary = event_variant as Dictionary
	if event.is_empty():
		return
	if str(event.get("event_type", "")) in ["BASIC_ATTACK_START", "ATTACK_START", "ATTACK", "KILL"]:
		return
	var key: String = "%s:%s:%s:%s:%s" % [
		str(event.get("seq", "")),
		str(event.get("tick", "")),
		str(event.get("event_type", "")),
		str(event.get("actor_combatant_id", "")),
		str(event.get("target_combatant_id", "")),
	]
	if key == _last_logged_event_key:
		return
	var combatants_by_id: Dictionary = _combatants_by_id_from_array(combatants)
	var message: String = _log_formatter.format_event(event, combatants_by_id)
	if message.strip_edges() == "":
		return
	_last_logged_event_key = key
	_battle_log_lines.append(_bbcode_escape(message))
	while _battle_log_lines.size() > _BATTLE_LOG_MAX_LINES:
		_battle_log_lines.pop_front()
	if _battle_log_text != null and not _batch_battle_log_render:
		_battle_log_text.text = "\n".join(_battle_log_lines)


func _combatants_by_id_from_array(combatants: Array) -> Dictionary:
	var result: Dictionary = {}
	for item: Variant in combatants:
		if not (item is Dictionary):
			continue
		var snapshot: Dictionary = item as Dictionary
		var combatant_id: String = str(snapshot.get("combatant_id", "")).strip_edges()
		if combatant_id != "":
			result[combatant_id] = snapshot
	return result


func _clear_health_list(list: VBoxContainer, title_text: String) -> void:
	for child: Node in list.get_children():
		child.queue_free()
	list.add_child(_hud_title(Words.text(title_text)))


func _as_array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	return []


func _bbcode_escape(value: String) -> String:
	return value.replace("[", "[lb]").replace("]", "[rb]")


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
		_camera_follow_selected_btn.text = Words.text("Free camera") if _follow_selected_camera else Words.text("Follow fighter")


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


func _select_arena_for_manifest(manifest: Dictionary) -> bool:
	if _arena_viewport == null:
		return false

	var requested_arena_id: String = str(manifest.get("arena_id", "")).strip_edges()
	var scene_path: String = _arena_registry.get_scene_path(requested_arena_id)
	_log_arena_message("[CombatReplayScene] Arena requested arena_id=%s" % (requested_arena_id if requested_arena_id != "" else CombatArenaRegistryScript.DEFAULT_ARENA_ID))
	if scene_path == "":
		if requested_arena_id != "debug_arena":
			_log_arena_message("[CombatReplayScene] Replay rejected: arena scene is not registered.")
			return false
		scene_path = CombatArenaRegistryScript.DEBUG_FALLBACK_SCENE_PATH
		_log_arena_message("[CombatReplayScene] Fallback generated arena active because: arena_id not registered. scene_path=%s" % scene_path)
	else:
		_log_arena_message("[CombatReplayScene] Arena resolved scene_path=%s" % scene_path)

	if _arena_3d != null and is_instance_valid(_arena_3d) and str(_arena_3d.scene_file_path) == scene_path:
		if requested_arena_id != "debug_arena" and not bool(_arena_3d.call("validate_against_manifest", manifest)):
			return false
		_validate_current_arena_against_manifest(manifest)
		_log_active_arena_metadata(manifest, false)
		return true

	if _arena_3d != null and is_instance_valid(_arena_3d):
		_set_arena_camera_current(false)
		var old_parent: Node = _arena_3d.get_parent()
		if old_parent != null:
			old_parent.remove_child(_arena_3d)
		_arena_3d.queue_free()

	_current_arena_scene_path = scene_path
	_arena_3d = _instantiate_editable_arena()
	if _arena_3d == null or not _has_replay_arena_interface(_arena_3d):
		if requested_arena_id != "debug_arena":
			_log_arena_message("[CombatReplayScene] Replay rejected: registered arena scene is unavailable or lacks replay interface.")
			return false
		_log_arena_message("[CombatReplayScene] Fallback generated arena active because: arena scene missing replay interface.")
		var fallback_arena: Node3D = CombatReplayArena3DScript.new()
		fallback_arena.name = "Arena3D"
		_arena_viewport.add_child(fallback_arena)
		_arena_3d = fallback_arena
	if requested_arena_id != "debug_arena" and (not _arena_3d.has_method("validate_against_manifest") or not bool(_arena_3d.call("validate_against_manifest", manifest))):
		_log_arena_message("[CombatReplayScene] Replay rejected: arena scene identity differs from manifest.")
		return false

	_set_arena_camera_current(true)
	_controller.setup(_arena_surface, _combatant_container, _projectile_layer, _aoe_layer, _arena_3d)
	_build_arena_sponsor_surface()
	_validate_current_arena_against_manifest(manifest)
	_log_active_arena_metadata(manifest, _current_arena_scene_path == CombatArenaRegistryScript.DEBUG_FALLBACK_SCENE_PATH)
	return true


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


func _polish_player_layout() -> void:
	var sidebar: PanelContainer = $MainMargin/MainRow/SidebarPanel
	sidebar.custom_minimum_size.x = 344
	var margin: MarginContainer = sidebar.get_node("SidebarMargin")
	var scroll := ScrollContainer.new()
	scroll.name = "ReplaySidebarScroll"
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	margin.add_child(scroll)
	_debug_panel.reparent(scroll)
	_debug_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_debug_panel.custom_minimum_size.x = 274
	_arena_surface.custom_minimum_size = Vector2(560, 420)
	var title: Label = _arena_surface.get_node("ArenaTitle")
	title.text = "ARENA  /  " + Words.text("Battle replay").to_upper()
	title.add_theme_font_size_override("font_size", 17)
	(_arena_surface.get_node("ArenaSubtitle") as Label).text = Words.text("Saved battle replay")
	for stripe_name in ["ArenaStripeA", "ArenaStripeB"]:
		(_arena_surface.get_node(stripe_name) as CanvasItem).hide()
	# Flow by translated minimum widths: a two-column grid can make its long
	# column force both rows beyond the clipped sidebar in the full app shell.
	var camera_row: HBoxContainer = _camera_reset_btn.get_parent()
	var camera_flow := HFlowContainer.new()
	camera_flow.name = "ReplayCameraActions"
	camera_flow.add_theme_constant_override("h_separation", 6)
	camera_flow.add_theme_constant_override("v_separation", 6)
	camera_row.get_parent().add_child(camera_flow)
	camera_row.get_parent().move_child(camera_flow, camera_row.get_index())
	for button: Node in camera_row.get_children(): button.reparent(camera_flow)
	camera_row.queue_free()
	var log_panel: PanelContainer = _arena_surface.get_node("BattleLogPanel")
	log_panel.reparent(_debug_panel)
	log_panel.set_anchors_and_offsets_preset(Control.PRESET_TOP_LEFT)
	log_panel.custom_minimum_size = Vector2(0, 130)
	log_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_debug_panel.move_child(log_panel, _debug_panel.get_node("SelectedPanel").get_index() + 1)
	_battle_log_text.add_theme_font_size_override("normal_font_size", 13)
	_battle_log_text.mouse_filter = Control.MOUSE_FILTER_STOP
	_responsive_health_panels()
	_arena_surface.resized.connect(_responsive_health_panels)


func _responsive_health_panels() -> void:
	var width: float = clampf(_arena_surface.size.x * 0.20, 156.0, 210.0)
	for panel_name in ["TeamAHealthPanel", "TeamBHealthPanel"]:
		var panel: PanelContainer = _arena_surface.get_node(panel_name)
		panel.custom_minimum_size = Vector2(width, 0)
		panel.size = Vector2(width, 0)
		if panel_name == "TeamBHealthPanel":
			panel.offset_left = -width - 12
			panel.offset_right = -12
	if _tactic_cue != null:
		# Below the roster cards the whole broadcast width is usable. At 562 px
		# the earlier subtraction of both card widths left only 198 px of text.
		var half := minf(310.0, _arena_surface.size.x * 0.5 - 12.0)
		_tactic_cue.offset_left = -half
		_tactic_cue.offset_right = half


func _build_arena_badges(initial: Dictionary) -> void:
	for previous: Label in _arena_badges.values():
		previous.queue_free()
	_arena_badges.clear()
	_roster_tags.clear()
	for person: Dictionary in initial.get("participants", []):
		var id := str(person.combatant_id)
		var side := str(person.team_id).to_upper()
		var tag := side + str(int(person.slot_index) + 1)
		_roster_tags[id] = tag
		var badge := Label.new()
		badge.name = "ArenaBadge" + tag
		badge.text = tag
		badge.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		badge.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		badge.add_theme_font_size_override("font_size", 14)
		badge.add_theme_color_override("font_color", Color("81ddff") if side == "A" else Color("ffac98"))
		badge.add_theme_color_override("font_outline_color", Color("080f19"))
		badge.add_theme_constant_override("outline_size", 5)
		badge.mouse_filter = Control.MOUSE_FILTER_IGNORE
		badge.size = Vector2(34, 22)
		if initial.participants.size() > 2:
			# The old one-metre 3D bars crossed other actors' faces in a scrum.
			# Keep HP on the roster and attach the compact meter to the same
			# measured, collision-checked badge as its identity.
			var rail := ColorRect.new()
			rail.name = "Health"
			rail.mouse_filter = Control.MOUSE_FILTER_IGNORE
			rail.color = Color("101928")
			rail.position = Vector2(2, 19)
			rail.size = Vector2(30, 3)
			badge.add_child(rail)
			var fill := ColorRect.new()
			fill.name = "Fill"
			fill.mouse_filter = Control.MOUSE_FILTER_IGNORE
			fill.color = Color("48cbff") if side == "A" else Color("ff7966")
			fill.size = rail.size
			rail.add_child(fill)
		badge.hide()
		_arena_surface.add_child(badge)
		_arena_badges[id] = badge


func _process(_delta: float) -> void:
	if _arena_room > 0 and _controller._is_playing:
		_place_arena_badges()


func _place_arena_badges() -> void:
	if _arena_badges.is_empty() or not is_instance_valid(_arena_3d):
		return
	var camera := _arena_viewport.get_camera_3d()
	if camera == null:
		return
	var reserved: Array[Rect2] = []
	for name_text in ["TeamAHealthPanel","TeamBHealthPanel","ArenaTitle","ArenaSubtitle"]:
		reserved.append((_arena_surface.get_node(name_text) as Control).get_rect())
	if _tactic_cue != null and _tactic_cue.visible:
		reserved.append(_tactic_cue.get_rect())
	var anchors := {}
	for id in _arena_badges:
		var actor: Node = _controller._applier._combatants_by_id.get(id)
		if not is_instance_valid(actor):
			continue
		var view: Node3D = actor.get_3d_visual()
		if not is_instance_valid(view):
			continue
		if _arena_badges.size() > 2:
			view.set_overhead_health_visible(false)
			var fill := _arena_badges[id].get_node("Health/Fill") as ColorRect
			fill.size.x = 30.0 * clampf(float(actor.hp) / maxf(float(actor.max_hp), 1.0), 0.0, 1.0)
		if actor.is_dead or camera.is_position_behind(view.global_position):
			continue
		var top := camera.unproject_position(view.get_presentation_label_anchor_world())
		var feet := camera.unproject_position(view.global_position)
		anchors[id] = top
		# Never place a name over another fighter's head or upper body.
		reserved.append(Rect2(top, Vector2.ZERO).expand(feet).grow_individual(20, 1, 20, 0))
	var safe := Rect2(Vector2(4,4), _arena_surface.size - Vector2(8,8))
	for id in _arena_badges:
		var badge: Label = _arena_badges[id]
		var placed := false
		if anchors.has(id):
			# Only above the fighter. In a crowd, omit a badge instead of
			# drifting it onto somebody else. Full names remain on the cards.
			for rise in [5, 29, 53]:
				var rect := Rect2((Vector2(anchors[id]) - Vector2(badge.size.x * 0.5, badge.size.y + rise)).round(), badge.size)
				if not safe.encloses(rect):
					continue
				var clear := true
				for used: Rect2 in reserved:
					if rect.intersects(used):
						clear = false
						break
				if clear:
					badge.position = rect.position
					reserved.append(rect)
					placed = true
					break
		badge.visible = placed


func _build_tactic_cue() -> void:
	_tactic_cue = _hud_panel("ArenaTacticCue", 0, 0, 0, 58)
	_arena_surface.add_child(_tactic_cue)
	_tactic_cue.set_anchors_preset(Control.PRESET_CENTER_BOTTOM)
	_tactic_cue.offset_top = -88
	_tactic_cue.offset_bottom = -10
	_tactic_cue.grow_vertical = Control.GROW_DIRECTION_BEGIN
	# The old 2D placements use the same bottom band. Keep them accessible
	# in the scrollable broadcast column; the physical billboards stay in 3D.
	var venue := _arena_surface.get_node_or_null("BroadcastVenuePlacements") as Control
	if venue != null:
		venue.reparent(_debug_panel)
		venue.set_anchors_and_offsets_preset(Control.PRESET_TOP_LEFT)
		venue.custom_minimum_size = Vector2(0, 100)
		venue.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var margin := _hud_margin()
	_tactic_cue.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 2)
	margin.add_child(box)
	_tactic_title = _hud_title("")
	_tactic_detail = _hud_title("")
	for line in [_tactic_title, _tactic_detail]:
		line.add_theme_font_size_override("font_size", 15)
		line.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		line.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		line.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		box.add_child(line)
	box.alignment = BoxContainer.ALIGNMENT_CENTER
	_tactic_detail.add_theme_color_override("font_color", Color("f5f8ff"))
	_responsive_health_panels()
	_reset_cue()


func _reset_cue() -> void:
	if _tactic_cue != null:
		_tactic_cue.hide()
	_cue_at_ms = 0.0
	_cue_until_ms = 0.0
	_cue_score = 0
	_cue_actor = ""
	_cue_reason = ""


func _consider_cue(event: Dictionary, combatants: Array) -> void:
	# Only already applied, public rows can drive this overlay; never infer
	# a successful protection from an intent or an avoided hit from a dodge fee.
	var payload: Dictionary = event.get("payload", {})
	var kind := str(event.get("event_type", ""))
	var actor := str(event.get("actor_combatant_id", ""))
	var mark: Variant = payload.get("arena_tactic")
	var reason := ""
	if mark is Dictionary and mark.get("version") == "arena_tactics_v1" and mark.get("reason") in Moments.REASONS:
		reason = str(mark.reason)
	var detail := ""
	var priority := 0
	if kind == "DAMAGE" and int(payload.get("amount", 0)) > 0:
		priority = 7 if reason in ["screen_ally", "exploit_opening"] else 2
		var label := "Strong hit" if bool(payload.get("is_crit", false)) else "Contact"
		detail = "%s   −%d HP" % [Words.text(label), int(payload.amount)]
	elif kind in ["PARRY", "PERFECT_BLOCK", "BLOCK", "KNOCKDOWN"]:
		priority = 8 if not reason.is_empty() else 4
		if kind != "PARRY":
			actor = str(payload.get("target_id", actor))
		detail = Words.text({"PARRY":"Parried", "PERFECT_BLOCK":"Guard held", "BLOCK":"Blocked", "KNOCKDOWN":"Knockdown"}[kind])
	elif not reason.is_empty() and kind in Moments.COMMITTED:
		if kind == "STAMINA_SPENT" and payload.get("reason") != "dodge_attempt":
			return
		# A routine route adjustment should never mask a committed intervention,
		# or the contact and its verified consequence a few ticks later.
		priority = 1 if reason in ["press", "change_angle"] else 3
		if reason in ["screen_ally", "adapt_guard", "parry_window"]:
			priority = 5
	else:
		return
	var stamp := float(event.get("time_ms", 0))
	# Hold ordinary cues for readability, not at the expense of a new
	# confirmed exchange. Within a tick, the most decisive event still wins.
	var newer_contact := priority >= 7 and stamp > _cue_at_ms
	var new_plan := priority >= 5 and stamp - _cue_at_ms >= 350.0
	if stamp < _cue_until_ms and not newer_contact and not new_plan:
		if actor == _cue_actor and kind == "DAMAGE" and reason == _cue_reason:
			priority = maxi(priority, _cue_score)
		elif priority < _cue_score or (priority == _cue_score and stamp < _cue_until_ms - 650.0):
			return
	var people := _combatants_by_id_from_array(combatants)
	if not people.has(actor):
		return
	var who: Dictionary = people[actor]
	var name_text := str(who.get("display_name", actor))
	var side := str(_roster_tags.get(actor, str(who.get("team_id", "")).to_upper()))
	_tactic_title.text = "%s   /   %s   ·   t%d" % [side, name_text, int(event.get("tick", 0))]
	_tactic_title.add_theme_color_override("font_color", Color("67ddff") if side == "A" else Color("ff9b86"))
	if not reason.is_empty():
		var explanation := ArenaText.text("arena_moment_" + reason)
		if reason == "screen_ally" and _roster_tags.has(mark.get("ally_id")):
			explanation += "  →  " + str(_roster_tags[mark.ally_id])
		detail = explanation if detail.is_empty() else "%s  ·  %s" % [explanation, detail]
	_tactic_detail.text = detail
	_tactic_detail.tooltip_text = detail
	_tactic_cue.show()
	_cue_actor = actor
	_cue_reason = reason
	_cue_score = priority
	_cue_at_ms = stamp
	_cue_until_ms = stamp + (1500.0 if priority >= 3 else 1050.0)


func _replay_sponsorship_reference(launch: Dictionary, package: Dictionary) -> Dictionary:
	var source := str(launch.get("data_source", ""))
	if source == "raid-v2-canonical":
		var reference: Variant = launch.get("sponsorship_reference")
		if launch.has("room_id") or not RaidFlow.sponsorship_reference_valid(reference, package):
			return {}
		return reference.duplicate(true)
	var manifest: Dictionary = package.get("manifest", {}) if package.get("manifest") is Dictionary else {}
	var initial: Dictionary = manifest.get("initial_state", {}) if manifest.get("initial_state") is Dictionary else {}
	if source not in ["backend.replay_endpoints", "result.replay_package", "result.replay_inputs"] or not package.get("ok", false) or manifest.get("mode") == "raid" or initial.get("mode") == "raid" or launch.has("sponsorship_reference") or launch.has("raid_room_id"):
		return {}
	var numeric_room: Variant = launch.get("room_id")
	if not (numeric_room is int or numeric_room is float) or numeric_room <= 0 or numeric_room != floor(numeric_room):
		return {}
	return {"context": "match", "room_id": int(numeric_room)}


func _configure_replay_sponsorship(launch: Dictionary, package: Dictionary) -> void:
	var reference := _replay_sponsorship_reference(launch, package)
	_match_sponsorship_enabled = not reference.is_empty()
	for index: int in range(_broadcast_sponsors.size()):
		var sponsor := _broadcast_sponsors[index]
		if reference.get("context") == "raid" and index > 0:
			sponsor.configure_raid(str(reference.raid_room_id), "raid_arena_wall" if index == 1 else "raid_replay_overlay", str(reference.battle_uuid), true)
			sponsor.visible = true
		else:
			var code: String = ["arena_perimeter", "arena_wall", "replay_overlay"][index]
			sponsor.configure("match", code, str(reference.room_id) if reference.get("context") == "match" else "")
			sponsor.visible = reference.get("context") == "match"
	_build_arena_sponsor_surface()
	if is_instance_valid(_physical_boards):
		_physical_boards.clear()
		_physical_boards.queue_free()
	_physical_boards = null
	if _arena_3d != null and _arena_3d.get_node_or_null("Visuals/SponsorBoards") != null:
		_physical_boards = PhysicalBoardDelivery.new()
		_physical_boards.name = "PhysicalBoardDelivery"
		add_child(_physical_boards)
		var manifest: Dictionary = package.get("manifest", {}) if package.get("manifest") is Dictionary else {}
		_physical_boards.configure(_arena_3d, str(manifest.get("arena_id", "")), reference)
		_physical_boards.set_battle_time(float(_controller._build_state_snapshot().get("current_time_ms", 0.0)))


func _build_sponsorship_venue() -> void:
	# 2D broadcast venue surfaces. No arena geometry, checksum or event is edited.
	var venue := HBoxContainer.new()
	venue.name = "BroadcastVenuePlacements"
	venue.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
	venue.offset_left = 10
	venue.offset_right = -10
	venue.offset_top = -112
	venue.offset_bottom = -10
	venue.add_theme_constant_override("separation", 8)
	_arena_surface.add_child(venue)
	for code: String in ["arena_perimeter", "arena_wall"]:
		var column := VBoxContainer.new()
		column.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		venue.add_child(column)
		var caption := Label.new()
		caption.text = Words.text("Perimeter").to_upper() if code == "arena_perimeter" else Words.text("Digital wall").to_upper()
		caption.add_theme_font_size_override("font_size", 10)
		caption.add_theme_color_override("font_color", Color("a8b7c0"))
		column.add_child(caption)
		var placement := SponsorPlacement.new()
		placement.compact = true
		placement.configure("match", code)
		if code == "arena_wall":
			placement.presentation_changed.connect(_update_arena_sponsor_surface)
		column.add_child(placement)
		_broadcast_sponsors.append(placement)
	var overlay := SponsorPlacement.new()
	overlay.compact = true
	overlay.configure("match", "replay_overlay")
	_debug_panel.add_child(overlay)
	_debug_panel.move_child(overlay, _debug_panel.get_node("PlaybackPanel").get_index() + 1)
	_broadcast_sponsors.append(overlay)


func _build_arena_sponsor_surface() -> void:
	# Canonical arenas have independently authored physical board slots.
	if _arena_3d != null and _arena_3d.get_node_or_null("Visuals/SponsorBoards") != null:
		if is_instance_valid(_arena_sponsor_mesh):
			_arena_sponsor_mesh.queue_free()
		_arena_sponsor_mesh = null
		_arena_sponsor_material = null
		return
	if is_instance_valid(_arena_sponsor_mesh):
		if _arena_sponsor_mesh.get_parent() == _arena_3d:
			_arena_sponsor_mesh.visible = _match_sponsorship_enabled and _arena_sponsor_material.albedo_texture != null
			return
		_arena_sponsor_mesh.queue_free()
	_arena_sponsor_mesh = null
	_arena_sponsor_material = null
	if not _match_sponsorship_enabled or _arena_3d == null:
		return
	var boundary := _arena_3d.get_node_or_null("Visuals/Boundaries/North") as Node3D
	if boundary == null:
		return
	# The existing arena_wall placement now has a real surface on the north
	# perimeter. It is presentation-only: no collider, navmesh or authoring data.
	_arena_sponsor_mesh = MeshInstance3D.new()
	_arena_sponsor_mesh.name = "ArenaWallSponsorSurface"
	var plane := PlaneMesh.new()
	plane.size = Vector2(12.0, 3.0)
	_arena_sponsor_mesh.mesh = plane
	_arena_sponsor_material = StandardMaterial3D.new()
	_arena_sponsor_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	_arena_sponsor_material.cull_mode = BaseMaterial3D.CULL_DISABLED
	_arena_sponsor_mesh.material_override = _arena_sponsor_material
	_arena_sponsor_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_arena_3d.add_child(_arena_sponsor_mesh)
	_arena_sponsor_mesh.position = (_arena_3d as Node3D).to_local(boundary.global_position) + Vector3(0.0, 2.0, 0.06)
	_arena_sponsor_mesh.rotation_degrees.x = 90.0
	_arena_sponsor_mesh.visible = false
	for sponsor: SponsorPlacement in _broadcast_sponsors:
		if sponsor.placement_code in ["arena_wall", "raid_arena_wall"] and sponsor._image != null:
			_update_arena_sponsor_surface(sponsor._image.texture, sponsor._title.text, sponsor._disclosure.text)


func _update_arena_sponsor_surface(texture: Texture2D, advertiser: String, disclosure: String) -> void:
	if not is_instance_valid(_arena_sponsor_mesh) or _arena_sponsor_material == null:
		return
	_arena_sponsor_material.albedo_texture = texture
	_arena_sponsor_mesh.set_meta("advertiser", advertiser)
	_arena_sponsor_mesh.set_meta("advertising_disclosure", disclosure)
	_arena_sponsor_mesh.visible = _match_sponsorship_enabled and texture != null
