extends Node3D
## Synthetic action schedule + separately validated HP-link projection.
## HeroActionDriver exclusively owns actions. HpLinkOverlay sees values only.

const FixtureScript = preload("res://HpLinkFixture.gd")
const TimelineScript = preload("res://HpLinkActionTimeline.gd")
const DriverScript = preload("res://HeroActionDriver.gd")
const CombatantScript = preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const OverlayScript = preload("res://HpLinkOverlay.gd")
const COLORS: Array[Color] = [Color(0.2, 0.85, 1), Color(1, 0.68, 0.26), Color(0.74, 0.49, 1)]
const MUTED := Color(0.56, 0.67, 0.78)

var timeline = TimelineScript.new()
var combatants: Dictionary = {}
var drivers: Dictionary = {}
var overlay: Node3D
var _cases: Array = []
var _case: Dictionary = {}
var _error := ""
var _actor_labels: Dictionary = {}
var _floor_markers: Dictionary = {}
var _cards: Array[Label] = []
var _case_picker: OptionButton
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
	var loaded: Dictionary = FixtureScript.new().load_file("res://fixtures/presentation_cases.json")
	if not loaded.get("ok", false):
		_fail(str(loaded.get("error", "Fixture rejected")))
		return
	_cases = loaded.cases
	for fixture in _cases:
		_case_picker.add_item(str(fixture.label))
	load_case("standard_20_60_5")


func _process(delta: float) -> void:
	if not _case.is_empty() and _error.is_empty():
		timeline.advance(delta)
		_sync()


func load_case(case_id: String, force_fallback_id: String = "") -> Dictionary:
	for index in range(_cases.size()):
		var fixture: Dictionary = _cases[index]
		if fixture.case_id != case_id:
			continue
		var schedule: Dictionary = TimelineScript.make_synthetic_schedule(fixture)
		var result: Dictionary = timeline.load_fixture(fixture, schedule)
		if not result.get("ok", false):
			_fail(str(result.get("error", "Timeline rejected")))
			return result
		_clear_actors()
		_case = fixture.duplicate(true)
		_error = ""
		_error_label.text = ""
		_case_picker.select(index)
		_slider.min_value = float(fixture.start_tick) - 1.0
		_slider.max_value = float(fixture.end_tick)
		for actor_view in fixture.initial_actors:
			_create_actor(actor_view, actor_view.id == force_fallback_id)
		_sync()
		return {"ok": true, "error": ""}
	_fail("Unknown local fixture: " + case_id)
	return {"ok": false, "error": _error}


func seek_tick(value: float) -> void:
	if _case.is_empty():
		return
	timeline.seek_tick(value)
	_sync()


func set_playing(value: bool) -> void:
	if _case.is_empty():
		return
	if value:
		timeline.play()
	else:
		timeline.pause()
	_sync()


func set_speed(value: float) -> bool:
	var accepted: bool = timeline.set_speed(value)
	_sync()
	return accepted


func restart_viewer() -> void:
	timeline.restart()
	_sync()


func set_overlay_enabled(value: bool) -> void:
	if is_instance_valid(overlay):
		overlay.visible = value
	if is_instance_valid(_overlay_toggle):
		_overlay_toggle.set_pressed_no_signal(value)


func get_visual_snapshot() -> Dictionary:
	var state: Dictionary = timeline.get_snapshot() if not _case.is_empty() else {}
	var actions: Dictionary = {}
	var rigs: Dictionary = {}
	for id in drivers:
		actions[id] = drivers[id].get_snapshot()
		var hero: Node = combatants[id].get("_hero_visual")
		rigs[id] = hero.call("get_visual_status") if hero != null and hero.has_method("get_visual_status") else {"uses_fallback": true, "has_animation_player": false}
	return {"case_id": _case.get("case_id", ""), "error": _error,
		"synthetic": true, "timeline_label": state.get("timeline_label", "SYNTHETIC ACTION SCHEDULE"),
		"position_tick": state.get("position_tick", -1), "playing": state.get("playing", false),
		"speed": state.get("speed", 1.0), "actions": actions, "rigs": rigs,
		"resources": state.get("actors", {}).duplicate(true), "overlay": overlay.get_snapshot(),
		"overlay_toggle_pressed": _overlay_toggle.button_pressed if is_instance_valid(_overlay_toggle) else false,
		"total_node_count": _node_count(self)}


func _fail(message: String) -> void:
	timeline.pause()
	_clear_actors()
	_case = {}
	_error = message
	_error_label.text = "PRESENTATION REJECTED\n" + message
	_inspector.text = "No validated fixture is active."
	for card in _cards:
		card.text = ""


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


func _create_actor(actor_view: Dictionary, fallback: bool) -> void:
	var actor: Node3D = CombatantScript.new()
	actor.name = "Combatant_" + str(actor_view.id)
	if fallback:
		actor.set("hero_model_scene_path", "res://fixtures/intentionally_missing_rig.glb")
	actor.call("set_initial_snapshot", {"combatant_id": actor_view.id, "team_id": actor_view.team_id})
	add_child(actor)
	actor.call("configure_from_snapshot", {"combatant_id": actor_view.id,
		"hero_id": combatants.size() + 1, "team_id": actor_view.team_id,
		"display_name": actor_view.label, "hp": actor_view.hp, "max_hp": actor_view.max_hp,
		"stamina": actor_view.stamina, "spawn_x_cm": 0, "spawn_z_cm": 0})
	# The inspector shows immutable server resources. Suppress the container's
	# unrelated production UI instead of feeding the fixture into its state API.
	actor.call("set_presentation_label_visible", false)
	for node_name in ["HpBack", "HpFill"]:
		var node: Node3D = actor.get_node_or_null(node_name)
		if node != null:
			node.visible = false
	combatants[actor_view.id] = actor
	var driver = DriverScript.new()
	driver.bind(actor)
	drivers[actor_view.id] = driver
	var color: Color = COLORS[(combatants.size() - 1) % COLORS.size()]
	var marker := Node3D.new()
	add_child(marker)
	var ring := TorusMesh.new()
	ring.inner_radius = 0.61
	ring.outer_radius = 0.63
	ring.rings = 40
	ring.ring_segments = 6
	_mesh(marker, ring, Vector3.ZERO, color * 0.65, true)
	_floor_markers[actor_view.id] = marker
	var label := Label3D.new()
	label.font_size = 26
	label.pixel_size = 0.005
	label.modulate = color
	label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	label.no_depth_test = true
	add_child(label)
	_actor_labels[actor_view.id] = label


func _sync() -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	var snapshot: Dictionary = timeline.get_snapshot()
	var time_ms: float = float(snapshot.position_tick) * 1000.0 / float(snapshot.tick_rate)
	var anchors: Dictionary = {}
	for id in combatants:
		var motion: Dictionary = snapshot.motion[id]
		drivers[id].sync(snapshot.actions[id], time_ms, motion.position_cm, float(motion.facing_deg))
		var actor: Node3D = combatants[id]
		actor.visible = snapshot.actors[id].present
		var anchor: Vector3 = drivers[id].get_anchor_world()
		anchors[id] = anchor
		_floor_markers[id].position = actor.global_position + Vector3(0, 0.04, 0)
		_floor_markers[id].visible = actor.visible
		_actor_labels[id].position = anchor + Vector3(0, 1.3, 0)
		_actor_labels[id].visible = actor.visible
		var action: Dictionary = snapshot.actions[id]
		var driver_state: Dictionary = drivers[id].get_snapshot()
		_actor_labels[id].text = "%s · %s%s" % [str(id), str(action.get("logical_action", "idle")).to_upper(), " · FALLBACK" if driver_state.get("fallback", true) else ""]
	# No animation objects or actor handles cross this boundary.
	overlay.update_overlay(snapshot, anchors)
	_sync_ui(snapshot)


func _sync_ui(snapshot: Dictionary) -> void:
	_ui_sync = true
	_slider.value = float(snapshot.position_tick)
	_play_button.text = "Pause" if snapshot.playing else "Play"
	_speed_picker.select(-1)
	for index in range(4):
		if is_equal_approx(float([0.25, 0.5, 1.0, 2.0][index]), float(snapshot.speed)):
			_speed_picker.select(index)
	_clock.text = "TICK %.1f / %d    ·    %.2f s    ·    %s×" % [float(snapshot.position_tick), int(snapshot.end_tick), float(snapshot.position_tick) / float(snapshot.tick_rate), str(snapshot.speed)]
	_ui_sync = false
	var text := "[color=#75cce3]AUTHORITATIVE HP-LINK[/color]\n%s\n\n" % str(_case.label)
	var visual: Dictionary = overlay.get_snapshot()
	text += "%d sources · %d links · %d pulses\n" % [visual.source_count, visual.link_count, visual.pulse_count]
	var event: Dictionary = snapshot.get("last_event", {})
	if not event.is_empty():
		var record: Dictionary = event.transition
		text += "\n%s · tick %d\nsource %s\nowner %s\nlink %s\ncontroller %s\nrecipient %s\n" % [str(record.kind).to_upper(), int(event.tick), str(record.source_id), str(record.owner_id), str(record.link_id), str(record.controller_id), str(record.recipient_id)]
		if record.kind == "pulse":
			text += "\nS %d · %.1f%% redirect\n%s: raw %d → +%d HP\noverheal %d\n%s: raw %d → +%d HP\noverheal %d\n%s: upkeep %d stamina\n" % [int(record.source_raw), float(record.fraction_ppm) / 10000.0,
				str(record.owner_id), int(record.donor_raw), int(record.donor_restored), int(record.donor_overheal),
				str(record.recipient_id), int(record.recipient_raw), int(record.recipient_restored), int(record.recipient_overheal), str(record.payer_id), int(record.paid_stamina)]
	var terminal: Dictionary = snapshot.get("last_terminal_event", {})
	if not terminal.is_empty():
		text += "\n[color=#ffbf75]LAST TERMINATION[/color]\n%s · tick %d\n%s\n" % [str(terminal.transition.link_id) if terminal.transition.link_id != null else str(terminal.transition.source_id), int(terminal.tick), str(terminal.transition.cancellation_reason)]
	text += "\n[color=#8196ad]ACTIONS ARE SYNTHETIC[/color]\nSeparate recorded presentation schedule.\nNo authoritative damage or target claims."
	_inspector.text = text
	var ids: Array = combatants.keys()
	for index in range(_cards.size()):
		if index >= ids.size():
			_cards[index].text = ""
			continue
		var id: String = ids[index]
		var state: Dictionary = drivers[id].get_snapshot()
		var actor: Dictionary = snapshot.actors[id]
		var clip_label: String = "CAPSULE FALLBACK / NO RIG ANIMATION" if state.get("fallback", true) else str(state.get("clip", ""))
		var instance_id: String = str(state.get("instance_id", ""))
		var short_instance: String = instance_id if instance_id.length() <= 28 else instance_id.substr(0, 27) + "…"
		if not state.get("fallback", true):
			clip_label += " · phase %.2f" % float(state.get("phase", 0))
		_cards[index].tooltip_text = "Full action instance: %s\nClip: %s\nPhase: %.6f" % [instance_id, str(state.get("clip", "")), float(state.get("phase", 0))]
		_cards[index].text = "%s   %s\n%s\ninstance %s\nHP %d / %d     ST %d / %d" % [id, str(snapshot.actions[id].get("logical_action", "idle")).to_upper(), clip_label, short_instance, int(actor.hp), int(actor.max_hp), int(actor.stamina), int(actor.max_stamina)]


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
	var rim := OmniLight3D.new()
	rim.position = Vector3(0, 4, -3)
	rim.light_color = Color(0.35, 0.55, 1)
	rim.light_energy = 1.0
	rim.omni_range = 12
	add_child(rim)
	var camera := Camera3D.new()
	camera.position = Vector3(-0.55, 6.7, 13.5)
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 8.5
	camera.current = true
	add_child(camera)
	camera.look_at(Vector3(-0.55, 0.8, 0), Vector3.UP)
	var platform := CylinderMesh.new()
	platform.top_radius = 7.2
	platform.bottom_radius = 7.5
	platform.height = 0.25
	platform.radial_segments = 8
	_mesh(self, platform, Vector3(0, -0.16, 0), Color(0.055, 0.075, 0.12))
	for x in range(-7, 8):
		_box(Vector3(x, -0.02, 0), Vector3(0.012, 0.01, 9), Color(0.10, 0.16, 0.21))
	for z in range(-4, 5):
		_box(Vector3(0, -0.02, z), Vector3(14, 0.01, 0.012), Color(0.10, 0.16, 0.21))
	for index in range(9):
		var angle := float(index) * TAU / 9.0
		_box(Vector3(cos(angle) * 6.8, 0.18, sin(angle) * 4.4), Vector3(0.15, 0.4, 0.15), Color(0.14, 0.42, 0.53), true)


func _build_ui() -> void:
	var layer := CanvasLayer.new()
	add_child(layer)
	var ui := Control.new()
	ui.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	ui.mouse_filter = Control.MOUSE_FILTER_IGNORE
	layer.add_child(ui)
	_place_label(ui, "HP LINK  /  HERO3D SYNC LAB", Vector2(24, 20), 27, Color(0.90, 0.96, 1))
	_place_label(ui, "SYNTHETIC ACTION SCHEDULE  ·  separately validated HP-link fixture", Vector2(26, 59), 15, COLORS[1])
	_place_label(ui, "EXPERIMENTAL / LOCAL ONLY", Vector2(1130, 30), 12, COLORS[0])
	var inspector_panel := PanelContainer.new()
	inspector_panel.position = Vector2(24, 108)
	inspector_panel.size = Vector2(307, 650)
	inspector_panel.add_theme_stylebox_override("panel", _style())
	ui.add_child(inspector_panel)
	_inspector = RichTextLabel.new()
	_inspector.bbcode_enabled = true
	_inspector.custom_minimum_size = Vector2(275, 620)
	_inspector.add_theme_font_size_override("normal_font_size", 14)
	inspector_panel.add_child(_inspector)
	for index in range(3):
		var panel := PanelContainer.new()
		panel.position = Vector2(352 + index * 352, 680)
		panel.size = Vector2(336, 110)
		panel.add_theme_stylebox_override("panel", _style())
		ui.add_child(panel)
		var card := Label.new()
		card.mouse_filter = Control.MOUSE_FILTER_PASS
		card.add_theme_font_size_override("font_size", 14)
		card.add_theme_color_override("font_color", COLORS[index])
		panel.add_child(card)
		_cards.append(card)
	_place_label(ui, "Chest anchors follow hero transforms · ability effects never own the pose", Vector2(352, 647), 13, MUTED)
	var controls := PanelContainer.new()
	controls.position = Vector2(24, 810)
	controls.size = Vector2(1392, 70)
	controls.add_theme_stylebox_override("panel", _style())
	ui.add_child(controls)
	var rows := VBoxContainer.new()
	controls.add_child(rows)
	var buttons := HBoxContainer.new()
	buttons.add_theme_constant_override("separation", 10)
	rows.add_child(buttons)
	_case_picker = OptionButton.new()
	_case_picker.custom_minimum_size.x = 300
	_case_picker.item_selected.connect(func(index: int): load_case(str(_cases[index].case_id)))
	buttons.add_child(_case_picker)
	_play_button = Button.new()
	_play_button.text = "Play"
	_play_button.pressed.connect(func(): set_playing(not timeline.get_snapshot().get("playing", false)))
	buttons.add_child(_play_button)
	var restart := Button.new()
	restart.text = "Restart"
	restart.pressed.connect(restart_viewer)
	buttons.add_child(restart)
	_speed_picker = OptionButton.new()
	for speed in [0.25, 0.5, 1.0, 2.0]:
		_speed_picker.add_item(str(speed) + "×")
	_speed_picker.select(2)
	_speed_picker.item_selected.connect(func(index: int): set_speed([0.25, 0.5, 1.0, 2.0][index]))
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
	ui.add_child(_error_label)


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
	_mesh(self, box, position, color, unshaded)


func _place_label(parent: Control, text: String, position: Vector2, size: int, color: Color) -> void:
	var label := Label.new()
	label.text = text
	label.position = position
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	parent.add_child(label)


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
