extends Node3D
## Local, validated same-encounter recording; no synthetic action input.
## The unchanged driver owns poses. The unchanged overlay receives values only.

const RecordingScript = preload("res://AuthoritativeRecording.gd")
const TimelineScript = preload("res://AuthoritativeTimeline.gd")
const DriverScript = preload("res://LocomotionActionDriver.gd")
const CombatantScript = preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const OverlayScript = preload("res://HpLinkOverlay.gd")
const FIXTURE_PATH := "res://fixtures/authoritative_encounter.json"
const COLORS: Array[Color] = [Color(0.2, 0.85, 1), Color(1, 0.68, 0.26), Color(0.74, 0.49, 1), Color(1, 0.42, 0.42)]
const MUTED := Color(0.56, 0.67, 0.78)
const SPEEDS: Array[float] = [0.25, 0.5, 1.0, 2.0]

var timeline = TimelineScript.new()
var combatants: Dictionary = {}
var drivers: Dictionary = {}
var overlay: Node3D
var _recording: Dictionary = {}
var _validated := false
var _error := ""
var _actor_labels: Dictionary = {}
var _floor_markers: Dictionary = {}
var _cards: Dictionary = {}
var _card_panels: Array[PanelContainer] = []
var _ui: Control
var _camera: Camera3D
var _stage: Node3D
var _badge: Label
var _play_button: Button
var _speed_picker: OptionButton
var _overlay_toggle: CheckButton
var _slider: HSlider
var _clock: Label
var _inspector: RichTextLabel
var _error_label: Label
var _ui_sync := false


func _ready() -> void:
	_build_world()
	overlay = OverlayScript.new()
	overlay.name = "IndependentHpLinkOverlay"
	add_child(overlay)
	_build_ui()
	load_recording()


func _process(delta: float) -> void:
	if _validated:
		timeline.advance(delta)
		_sync()


func load_recording(path: String = FIXTURE_PATH) -> Dictionary:
	# Validation precedes actor creation and every server-provenance badge.
	var loaded: Dictionary = RecordingScript.new().load_file(path)
	if not loaded.get("ok", false):
		_fail(str(loaded.get("error", "Recording rejected")))
		return {"ok": false, "error": _error}
	var result: Dictionary = timeline.load_recording(loaded.recording)
	if not result.get("ok", false):
		_fail(str(result.get("error", "Timeline rejected")))
		return result
	_clear_actors()
	_recording = loaded.recording.duplicate(true)
	_error = ""
	_error_label.text = ""
	var snapshot: Dictionary = timeline.get_snapshot()
	_slider.min_value = float(snapshot.start_tick) - 1.0
	_slider.max_value = float(snapshot.end_tick)
	var ids: Array = snapshot.actors.keys()
	ids.sort()
	for id in ids:
		_create_actor(snapshot.actors[id])
	_create_cards(ids)
	_validated = true
	_badge.text = "VALIDATED LOCAL SERVER CAPTURE  ·  versioned visual timing"
	_badge.modulate = COLORS[0]
	_sync()
	return {"ok": true, "error": ""}


func seek_tick(value: float) -> void:
	if not _validated:
		return
	timeline.seek_tick(value)
	_sync()


func set_playing(value: bool) -> void:
	if not _validated:
		return
	if value:
		timeline.play()
	else:
		timeline.pause()
	_sync()


func set_speed(value: float) -> bool:
	if not _validated:
		return false
	var accepted: bool = timeline.set_speed(value)
	_sync()
	return accepted


func restart_viewer() -> void:
	if not _validated:
		return
	timeline.restart()
	_sync()


func set_overlay_enabled(value: bool) -> void:
	if is_instance_valid(overlay):
		overlay.visible = value
	if is_instance_valid(_overlay_toggle):
		_overlay_toggle.set_pressed_no_signal(value)


func get_visual_snapshot() -> Dictionary:
	var state: Dictionary = timeline.get_snapshot() if _validated else {}
	var actions: Dictionary = {}
	var rigs: Dictionary = {}
	for id in drivers:
		actions[id] = drivers[id].get_snapshot()
		var hero: Node = combatants[id].get("_hero_visual")
		rigs[id] = hero.call("get_visual_status") if hero != null and hero.has_method("get_visual_status") else {"uses_fallback": true, "has_animation_player": false}
	return {"validated": _validated, "error": _error, "synthetic": false,
		"badge": _badge.text if is_instance_valid(_badge) else "UNVALIDATED",
		"battle_uuid": state.get("battle_uuid", ""), "case_id": state.get("case_id", ""),
		"timeline_label": state.get("timeline_label", "UNVALIDATED"),
		"visual_policy_version": state.get("visual_policy_version", ""),
		"locomotion_policy_version": state.get("locomotion_policy_version", ""),
		"gaits": state.get("gaits", {}).duplicate(true),
		"provenance": state.get("provenance", {}).duplicate(true),
		"position_tick": state.get("position_tick", -1), "time_ms": state.get("time_ms", 0),
		"playing": state.get("playing", false), "speed": state.get("speed", 1.0),
		"actions": actions, "action_records": state.get("actions", {}).duplicate(true),
		"gameplay_actions": state.get("gameplay_actions", {}).duplicate(true), "rigs": rigs,
		"resources": state.get("actors", {}).duplicate(true),
		"overlay": overlay.get_snapshot() if is_instance_valid(overlay) else {},
		"overlay_toggle_pressed": _overlay_toggle.button_pressed if is_instance_valid(_overlay_toggle) else false,
		"total_node_count": _node_count(self)}


func _fail(message: String) -> void:
	timeline.pause()
	_validated = false
	_recording = {}
	_clear_actors()
	_error = message
	_badge.text = "UNVALIDATED  ·  recording rejected"
	_badge.modulate = Color(1, 0.5, 0.4)
	_error_label.text = "RECORDING REJECTED\n" + message
	_inspector.text = "No validated recording is active.\n\nNo server provenance claim is available."
	_clock.text = "NO ACTIVE RECORDING"
	_play_button.text = "Play"


func _clear_actors() -> void:
	if is_instance_valid(overlay):
		overlay.clear()
	drivers.clear()
	for mapping in [combatants, _actor_labels, _floor_markers]:
		for id in mapping.keys():
			var node: Node = mapping[id]
			remove_child(node)
			node.free()
		mapping.clear()
	for panel in _card_panels:
		_ui.remove_child(panel)
		panel.free()
	_card_panels.clear()
	_cards.clear()


func _create_actor(actor_view: Dictionary) -> void:
	var id: String = str(actor_view.id)
	var actor: Node3D = CombatantScript.new()
	actor.name = "Combatant_" + id
	actor.call("set_initial_snapshot", {"combatant_id": id, "team_id": actor_view.team_id})
	add_child(actor)
	var position_cm: Array = actor_view.position_cm
	actor.call("configure_from_snapshot", {"combatant_id": id, "hero_id": combatants.size() + 1,
		"team_id": actor_view.team_id, "display_name": actor_view.get("label", id),
		"hp": actor_view.hp, "max_hp": actor_view.max_hp, "stamina": actor_view.stamina,
		"spawn_x_cm": position_cm[0], "spawn_z_cm": position_cm[2]})
	# Resource cards read the validated recording. Production actor UI is hidden.
	actor.call("set_presentation_label_visible", false)
	for node_name in ["HpBack", "HpFill"]:
		var node: Node3D = actor.get_node_or_null(node_name)
		if node != null:
			node.visible = false
	combatants[id] = actor
	var driver = DriverScript.new()
	driver.bind(actor)
	drivers[id] = driver
	var color: Color = COLORS[(combatants.size() - 1) % COLORS.size()]
	var marker := Node3D.new()
	add_child(marker)
	var ring := TorusMesh.new()
	ring.inner_radius = 0.61
	ring.outer_radius = 0.63
	ring.rings = 40
	ring.ring_segments = 6
	_mesh(marker, ring, Vector3.ZERO, color * 0.65, true)
	_floor_markers[id] = marker
	var label := Label3D.new()
	label.font_size = 24
	label.pixel_size = 0.005
	label.modulate = color
	label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	label.no_depth_test = true
	add_child(label)
	_actor_labels[id] = label


func _sync() -> void:
	if not _validated:
		return
	var snapshot: Dictionary = timeline.get_snapshot()
	var anchors: Dictionary = {}
	for id in combatants:
		var motion: Dictionary = snapshot.motion[id]
		if not drivers[id].sync(snapshot.actions[id], float(snapshot.time_ms), motion.position_cm, float(motion.facing_deg)):
			_fail(str(drivers[id].get_snapshot().get("presentation_error", "Locomotion presentation rejected")))
			return
		var actor: Node3D = combatants[id]
		actor.visible = snapshot.actors[id].present
		var anchor: Vector3 = drivers[id].get_anchor_world()
		anchors[id] = anchor
		_floor_markers[id].position = actor.global_position + Vector3(0, 0.04, 0)
		_floor_markers[id].visible = actor.visible
		_actor_labels[id].position = anchor + Vector3(0, 1.25, 0)
		_actor_labels[id].visible = actor.visible
		var action: Dictionary = snapshot.actions[id]
		var driver_state: Dictionary = drivers[id].get_snapshot()
		_actor_labels[id].text = "%s · %s%s" % [id, str(action.get("logical_action", "idle")).to_upper(), " · FALLBACK" if driver_state.get("fallback", true) else ""]
	# Effects receive no actor/player references and cannot select an action.
	overlay.update_overlay(snapshot, anchors)
	_frame_actors()
	_sync_ui(snapshot)


func _frame_actors() -> void:
	if combatants.is_empty():
		return
	var first: Node3D = combatants.values()[0]
	var minimum: Vector3 = first.global_position
	var maximum: Vector3 = minimum
	for actor in combatants.values():
		minimum = minimum.min(actor.global_position)
		maximum = maximum.max(actor.global_position)
	var center := (minimum + maximum) * 0.5
	var span := maximum - minimum
	var size := maxf(7.4, maxf((span.x + 2.7) * 0.95, (span.z * 0.6 + 4.1) * 1.7))
	_camera.size = size
	# Shift the camera, never the recorded actors, into the space beside the HUD.
	var focus := center + Vector3(-size * 0.185, 0.35, 0)
	_camera.position = focus + Vector3(0, 7, 15)
	_camera.look_at(focus, Vector3.UP)
	_stage.position = Vector3(center.x, 0, center.z)
	_stage.scale = Vector3(maxf(1.0, (span.x + 5.0) / 14.0), 1, maxf(1.0, (span.z + 5.0) / 10.0))


func _sync_ui(snapshot: Dictionary) -> void:
	_ui_sync = true
	_slider.value = float(snapshot.position_tick)
	_play_button.text = "Pause" if snapshot.playing else "Play"
	_speed_picker.select(-1)
	for index in range(SPEEDS.size()):
		if is_equal_approx(SPEEDS[index], float(snapshot.speed)):
			_speed_picker.select(index)
	_clock.text = "TICK %s / %s  ·  %.2f s  ·  %s Hz  ·  %s×" % [_number(snapshot.position_tick), _number(snapshot.end_tick), float(snapshot.time_ms) / 1000.0, _number(snapshot.tick_rate), _number(snapshot.speed)]
	_ui_sync = false
	var visual: Dictionary = overlay.get_snapshot()
	var text := "SAME SERVER ENCOUNTER\n%s\n\n" % str(snapshot.battle_uuid)
	text += "VISUAL POLICY\n%s\nServer provenance; clip timing may be policy-derived.\n\n" % str(snapshot.visual_policy_version)
	text += "%d sources · %d links · %d pulses\n" % [visual.source_count, visual.link_count, visual.pulse_count]
	var event: Dictionary = snapshot.get("last_event", {})
	if not event.is_empty() and event.has("transition"):
		var record: Dictionary = event.transition
		text += "\n%s · tick %s\nsource %s\nowner %s\nlink %s\ncontroller %s → recipient %s\n" % [str(record.kind).to_upper(), _number(event.tick), str(record.source_id), str(record.owner_id), str(record.link_id), str(record.controller_id), str(record.recipient_id)]
		if record.kind == "pulse":
			text += "\nS %s · %.1f%% redirect\n%s: raw %s → +%s HP\noverheal %s\n%s: raw %s → +%s HP\noverheal %s\n%s: upkeep %s stamina\n" % [_number(record.source_raw), float(record.fraction_ppm) / 10000.0,
				str(record.owner_id), _number(record.donor_raw), _number(record.donor_restored), _number(record.donor_overheal),
				str(record.recipient_id), _number(record.recipient_raw), _number(record.recipient_restored), _number(record.recipient_overheal), str(record.payer_id), _number(record.paid_stamina)]
	var terminal: Dictionary = snapshot.get("last_terminal_event", {})
	if not terminal.is_empty():
		text += "\nLAST TERMINATION\n%s · tick %s\n%s\n" % [str(terminal.transition.link_id) if terminal.transition.link_id != null else str(terminal.transition.source_id), _number(terminal.tick), str(terminal.transition.cancellation_reason)]
	text += "\nLOCAL EXPERIMENTAL RECORDING\nValidation checks this contract.\nNo cryptographic authenticity claim."
	_inspector.text = text
	_inspector.tooltip_text = "Capture provenance:\n" + JSON.stringify(snapshot.get("provenance", {}), "  ")
	for id in _cards:
		var card: Label = _cards[id]
		var state: Dictionary = drivers[id].get_snapshot()
		var actor: Dictionary = snapshot.actors[id]
		var action: Dictionary = snapshot.actions[id]
		var gameplay: Array = snapshot.get("gameplay_actions", {}).get(id, [])
		var clip_label := "CAPSULE FALLBACK\nNO RIG ANIMATION" if state.get("fallback", true) else "%s · %.2f" % [_short(str(state.get("clip", "")), 21), float(state.get("phase", 0))]
		var provenance: Array = action.get("provenance_seqs", [])
		var origin := "policy idle" if provenance.is_empty() else "events " + _short(str(provenance), 18)
		var active_names: Array[String] = []
		for active in gameplay:
			active_names.append(str(active.get("action_type", active.get("logical_action", "action"))))
		var gameplay_label := "none" if active_names.is_empty() else ", ".join(active_names)
		card.text = "%s · %s · team %s\n%s\ninstance %s\nHP %s/%s   ST %s/%s\n%s · %s\ngameplay: %s" % [id, str(action.get("logical_action", "idle")).to_upper(), str(actor.team_id), clip_label,
			_instance_label(str(state.get("instance_id", ""))), _number(actor.hp), _number(actor.max_hp), _number(actor.stamina), _number(actor.max_stamina), origin,
			_short(str(action.get("timing_basis", "visual_policy")), 17), _short(gameplay_label, 28)]
		card.tooltip_text = "Server action / selected visual record:\n%s\n\nActive gameplay actions:\n%s\n\nActual clip: %s\nActual phase: %.6f\nFull resource values:\n%s" % [JSON.stringify(action, "  "), JSON.stringify(gameplay, "  "), str(state.get("clip", "")), float(state.get("phase", 0)), JSON.stringify(actor, "  ")]
		card.tooltip_text += "\n\nSeparate visual gait session:\n" + JSON.stringify(state.get("gait", {}), "  ")


func _create_cards(ids: Array) -> void:
	var width := 1064.0 / float(maxi(1, ids.size()))
	for index in range(ids.size()):
		var panel := PanelContainer.new()
		panel.position = Vector2(352 + float(index) * width, 655)
		panel.size = Vector2(width - 10, 137)
		panel.add_theme_stylebox_override("panel", _style())
		_ui.add_child(panel)
		_card_panels.append(panel)
		var card := Label.new()
		card.mouse_filter = Control.MOUSE_FILTER_PASS
		card.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		card.custom_minimum_size.x = width - 38
		card.add_theme_font_size_override("font_size", 13)
		card.add_theme_color_override("font_color", COLORS[index % COLORS.size()])
		panel.add_child(card)
		_cards[ids[index]] = card


func _build_world() -> void:
	var environment_node := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.018, 0.026, 0.045)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.65, 0.76, 0.9)
	environment.ambient_light_energy = 0.8
	environment_node.environment = environment
	add_child(environment_node)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-35, -25, 0)
	light.light_energy = 1.6
	add_child(light)
	_camera = Camera3D.new()
	_camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	_camera.keep_aspect = Camera3D.KEEP_HEIGHT
	_camera.current = true
	add_child(_camera)
	_stage = Node3D.new()
	add_child(_stage)
	var platform := CylinderMesh.new()
	platform.top_radius = 7.6
	platform.bottom_radius = 7.9
	platform.height = 0.25
	platform.radial_segments = 8
	_mesh(_stage, platform, Vector3(0, -0.16, 0), Color(0.055, 0.075, 0.12))
	for x in range(-7, 8):
		_box(Vector3(x, -0.02, 0), Vector3(0.012, 0.01, 10), Color(0.10, 0.16, 0.21))
	for z in range(-5, 6):
		_box(Vector3(0, -0.02, z), Vector3(14, 0.01, 0.012), Color(0.10, 0.16, 0.21))


func _build_ui() -> void:
	var layer := CanvasLayer.new()
	add_child(layer)
	_ui = Control.new()
	_ui.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_ui.mouse_filter = Control.MOUSE_FILTER_IGNORE
	layer.add_child(_ui)
	_place_label(_ui, "HP LINK  /  SERVER ENCOUNTER", Vector2(24, 20), 27, Color(0.90, 0.96, 1))
	_badge = _place_label(_ui, "UNVALIDATED  ·  no recording loaded", Vector2(26, 59), 15, Color.WHITE)
	_badge.modulate = COLORS[1]
	_place_label(_ui, "EXPERIMENTAL / LOCAL ONLY", Vector2(1130, 30), 12, COLORS[0])
	var inspector_panel := PanelContainer.new()
	inspector_panel.position = Vector2(24, 108)
	inspector_panel.size = Vector2(307, 684)
	inspector_panel.add_theme_stylebox_override("panel", _style())
	_ui.add_child(inspector_panel)
	_inspector = RichTextLabel.new()
	_inspector.custom_minimum_size = Vector2(275, 656)
	_inspector.add_theme_font_size_override("normal_font_size", 13)
	inspector_panel.add_child(_inspector)
	_place_label(_ui, "Recorded world coordinates · independent body-anchor effects · hover cards for full provenance", Vector2(352, 625), 12, MUTED)
	var controls := PanelContainer.new()
	controls.position = Vector2(24, 810)
	controls.size = Vector2(1392, 70)
	controls.add_theme_stylebox_override("panel", _style())
	_ui.add_child(controls)
	var rows := VBoxContainer.new()
	controls.add_child(rows)
	var buttons := HBoxContainer.new()
	buttons.add_theme_constant_override("separation", 10)
	rows.add_child(buttons)
	var reload_button := Button.new()
	reload_button.text = "Reload local recording"
	reload_button.pressed.connect(func(): load_recording())
	buttons.add_child(reload_button)
	_play_button = Button.new()
	_play_button.text = "Play"
	_play_button.pressed.connect(func(): set_playing(not timeline.get_snapshot().get("playing", false)))
	buttons.add_child(_play_button)
	var restart := Button.new()
	restart.text = "Restart"
	restart.pressed.connect(restart_viewer)
	buttons.add_child(restart)
	_speed_picker = OptionButton.new()
	for speed in SPEEDS:
		_speed_picker.add_item(_number(speed) + "×")
	_speed_picker.select(2)
	_speed_picker.item_selected.connect(func(index: int): set_speed(SPEEDS[index]))
	buttons.add_child(_speed_picker)
	_overlay_toggle = CheckButton.new()
	_overlay_toggle.text = "Overlay"
	_overlay_toggle.button_pressed = true
	_overlay_toggle.toggled.connect(set_overlay_enabled)
	buttons.add_child(_overlay_toggle)
	_clock = Label.new()
	_clock.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_clock.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	buttons.add_child(_clock)
	_slider = HSlider.new()
	_slider.step = 0.1
	_slider.value_changed.connect(func(value: float):
		if not _ui_sync:
			seek_tick(value))
	rows.add_child(_slider)
	_error_label = Label.new()
	_error_label.position = Vector2(380, 260)
	_error_label.size = Vector2(900, 230)
	_error_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_error_label.add_theme_font_size_override("font_size", 23)
	_error_label.add_theme_color_override("font_color", Color(1, 0.5, 0.4))
	_ui.add_child(_error_label)


func _number(value: Variant) -> String:
	var result := "%.2f" % float(value)
	while result.ends_with("0"):
		result = result.left(-1)
	return result.trim_suffix(".")


func _short(value: String, limit: int) -> String:
	return value if value.length() <= limit else value.substr(0, limit - 1) + "…"


func _instance_label(value: String) -> String:
	# Server IDs share the battle UUID prefix; retain the distinguishing suffix.
	return value if value.length() <= 24 else "…" + value.right(23)


func _node_count(node: Node) -> int:
	var count := 1
	for child in node.get_children():
		count += _node_count(child)
	return count


func _mesh(parent: Node3D, shape: Mesh, position: Vector3, color: Color, unshaded: bool = false) -> void:
	var mesh := MeshInstance3D.new()
	mesh.mesh = shape
	mesh.position = position
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = 0.8
	if unshaded:
		material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mesh.material_override = material
	parent.add_child(mesh)


func _box(position: Vector3, size: Vector3, color: Color, unshaded: bool = false) -> void:
	var box := BoxMesh.new()
	box.size = size
	_mesh(_stage, box, position, color, unshaded)


func _place_label(parent: Control, text: String, position: Vector2, size: int, color: Color) -> Label:
	var label := Label.new()
	label.text = text
	label.position = position
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	parent.add_child(label)
	return label


func _style() -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.025, 0.043, 0.075, 0.96)
	style.border_color = Color(0.12, 0.23, 0.32)
	style.set_border_width_all(1)
	style.set_corner_radius_all(8)
	style.content_margin_left = 14
	style.content_margin_right = 14
	style.content_margin_top = 12
	style.content_margin_bottom = 12
	return style
