extends Node3D
## Local experimental presentation only. The playback model owns the clock and
## absolute server display snapshots; this scene never applies healing or costs.

const FixtureScript = preload("res://HpLinkFixture.gd")
const PlaybackScript = preload("res://HpLinkPlayback.gd")
const FIXTURE_PATH := "res://fixtures/presentation_cases.json"
const CYAN := Color(0.19, 0.88, 1.0)
const AMBER := Color(1.0, 0.68, 0.25)
const VIOLET := Color(0.73, 0.49, 1.0)
const GREEN := Color(0.34, 1.0, 0.65)
const MUTED := Color(0.55, 0.65, 0.76)
const INK := Color(0.035, 0.055, 0.09)

var model = PlaybackScript.new()
var _cases: Array = []
var _case: Dictionary = {}
var _error := ""
var _actor_nodes: Dictionary = {}
var _source_nodes: Dictionary = {}
var _link_nodes: Dictionary = {}
var _pulse_nodes: Dictionary = {}
var _response_nodes: Dictionary = {}
var _positions: Dictionary = {}
var _roles: Dictionary = {}
var _colors: Dictionary = {}
var _stage: Node3D
var _effects: Node3D
var _case_picker: OptionButton
var _play_button: Button
var _speed_picker: OptionButton
var _slider: HSlider
var _clock_label: Label
var _status_label: Label
var _debug_label: RichTextLabel
var _error_label: Label
var _cards: Array[Label] = []
var _ui_sync := false


func _ready() -> void:
	_build_world()
	_build_interface()
	load_bundle(FIXTURE_PATH)


func _process(delta: float) -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	model.advance(delta)
	_sync_presentation()


func load_bundle(path: String) -> Dictionary:
	var result: Dictionary = FixtureScript.new().load_file(path)
	if not result.get("ok", false):
		_show_error(str(result.get("error", "Fixture validation failed")))
		return result
	_cases = result.get("cases", [])
	_case_picker.clear()
	for item in _cases:
		_case_picker.add_item(str(item.get("label", item.get("case_id", "Fixture"))))
	if _cases.is_empty():
		_show_error("The bundle contains no complete presentation cases.")
		return {"ok": false, "error": _error}
	return load_case(str(_cases[0].get("case_id", "")))


func load_case(case_id: String) -> Dictionary:
	for index in range(_cases.size()):
		var candidate: Dictionary = _cases[index]
		if str(candidate.get("case_id", "")) != case_id:
			continue
		var result: Dictionary = model.load_fixture(candidate)
		if not result.get("ok", false):
			_show_error(str(result.get("error", "Fixture validation failed")))
			return result
		_case = candidate.duplicate(true)
		_error = ""
		_error_label.text = ""
		_case_picker.select(index)
		_clear_dynamic()
		_build_actors(candidate)
		_slider.min_value = float(candidate.get("start_tick", 0)) - 1.0
		_slider.max_value = float(candidate.get("end_tick", 0))
		_sync_presentation()
		return {"ok": true, "error": ""}
	_show_error("Unknown presentation case: " + case_id)
	return {"ok": false, "error": _error}


func seek_tick(value: float) -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	model.seek_tick(value)
	_sync_presentation()


func set_playing(value: bool) -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	if value:
		model.play()
	else:
		model.pause()
	_sync_presentation()


func set_speed(value: float) -> bool:
	var accepted: bool = model.set_speed(value)
	_sync_presentation()
	return accepted


func restart_viewer() -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	model.restart()
	_sync_presentation()


func get_visual_snapshot() -> Dictionary:
	var snapshot: Dictionary = model.get_snapshot() if not _case.is_empty() else {}
	var resources: Dictionary = {}
	for actor_id in snapshot.get("actors", {}):
		var actor: Dictionary = snapshot["actors"][actor_id]
		resources[actor_id] = {"hp": actor.get("hp"), "max_hp": actor.get("max_hp"),
			"stamina": actor.get("stamina"), "max_stamina": actor.get("max_stamina"),
			"present": actor.get("present", false)}
	return {"case_id": _case.get("case_id", ""), "error": _error,
		"position_tick": snapshot.get("position_tick", -1),
		"playing": snapshot.get("playing", false), "speed": snapshot.get("speed", 1.0),
		"actor_ids": _sorted_keys(_actor_nodes), "source_ids": _sorted_keys(_source_nodes),
		"link_ids": _sorted_keys(_link_nodes), "pulse_ids": _sorted_keys(_pulse_nodes),
		"response_ids": _sorted_keys(_response_nodes),
		"source_count": _source_nodes.size(), "link_count": _link_nodes.size(),
		"pulse_count": _pulse_nodes.size(), "response_count": _response_nodes.size(),
		"total_descendant_count": _descendant_count(self), "resources": resources,
		"terminal_reason": snapshot.get("terminal_reason", ""),
		"applied_event_count": snapshot.get("applied_event_count", 0)}


func _sorted_keys(mapping: Dictionary) -> Array:
	var keys: Array = mapping.keys()
	keys.sort()
	return keys


func _descendant_count(node: Node) -> int:
	var count := 0
	for child in node.get_children():
		count += 1 + _descendant_count(child)
	return count


func _show_error(message: String) -> void:
	model.pause()
	_error = message
	_case = {}
	_clear_dynamic()
	if is_instance_valid(_error_label):
		_error_label.text = "FIXTURE REJECTED\n" + message
		_status_label.text = "No presentation loaded"
		_debug_label.text = "The local presentation contract could not be validated."
		_play_button.text = "Play"
		_clock_label.text = "No fixture loaded"
		for card in _cards:
			card.text = ""


func _clear_dynamic() -> void:
	for mapping in [_actor_nodes, _source_nodes, _link_nodes, _pulse_nodes, _response_nodes]:
		for key in mapping.keys():
			_drop_node(mapping, key)
	_positions.clear()
	_roles.clear()
	_colors.clear()


func _drop_node(mapping: Dictionary, key: String) -> void:
	var node: Node = mapping[key]
	mapping.erase(key)
	if is_instance_valid(node):
		node.get_parent().remove_child(node)
		node.free()


func _prune(mapping: Dictionary, keep: Dictionary) -> void:
	for key in mapping.keys():
		if not keep.has(key):
			_drop_node(mapping, key)


func _build_world() -> void:
	_stage = Node3D.new()
	_stage.name = "PresentationStage"
	add_child(_stage)
	_effects = Node3D.new()
	_effects.name = "IdentityKeyedEffects"
	add_child(_effects)
	var environment_node := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.018, 0.027, 0.054)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.50, 0.65, 0.86)
	environment.ambient_light_energy = 0.65
	environment_node.environment = environment
	add_child(environment_node)
	var key_light := DirectionalLight3D.new()
	key_light.rotation_degrees = Vector3(-42, -32, 0)
	key_light.light_color = Color(0.72, 0.84, 1.0)
	key_light.light_energy = 1.3
	add_child(key_light)
	var fill := OmniLight3D.new()
	fill.position = Vector3(4, 4, -3)
	fill.omni_range = 16.0
	fill.light_color = VIOLET
	fill.light_energy = 1.4
	add_child(fill)
	var camera := Camera3D.new()
	camera.position = Vector3(0, 8.2, 14.5)
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 10.4
	camera.current = true
	add_child(camera)
	camera.look_at(Vector3(0, 0.5, 0), Vector3.UP)
	var platform := CylinderMesh.new()
	platform.top_radius = 8.3
	platform.bottom_radius = 8.7
	platform.height = 0.35
	platform.radial_segments = 8
	_mesh(_stage, platform, Vector3(0.5, -0.23, 0), _material(Color(0.055, 0.085, 0.13)))
	_ring(_stage, Vector3(0.5, -0.035, 0), 7.4, 7.43, _material(Color(0.13, 0.43, 0.53), true))
	for x in range(-7, 9):
		_box(_stage, Vector3(float(x), -0.025, 0), Vector3(0.012, 0.009, 10.0), Color(0.10, 0.18, 0.24))
	for z in range(-5, 6):
		_box(_stage, Vector3(0.5, -0.024, float(z)), Vector3(15.0, 0.009, 0.012), Color(0.10, 0.18, 0.24))
	for index in range(10):
		var angle := float(index) * TAU / 10.0
		var point := Vector3(0.5 + cos(angle) * 7.7, 0, sin(angle) * 6.0)
		_box(_stage, point + Vector3(0, 0.25, 0), Vector3(0.3, 0.6, 0.3), Color(0.11, 0.17, 0.23))
		_box(_stage, point + Vector3(0, 0.57, 0), Vector3(0.23, 0.05, 0.23), CYAN * 0.7, true)
	# Fixed decorative stars: no RNG and no playback clock dependency.
	for index in range(31):
		var star := SphereMesh.new()
		star.radius = 0.015 + float(index % 3) * 0.007
		star.height = star.radius * 2.0
		star.radial_segments = 6
		star.rings = 3
		_mesh(_stage, star, Vector3(-13.0 + float((index * 37) % 270) / 10.0,
			3.0 + float((index * 17) % 70) / 10.0, -10.5), _material(Color(0.35, 0.5, 0.67), true))


func _build_actors(fixture: Dictionary) -> void:
	var ordered_ids: Array = []
	# Stage by topology, while retaining the server's identities and resources.
	for event in fixture.get("events", []):
		if event.get("link") is Dictionary:
			var source: Dictionary = event["source"]
			var link: Dictionary = event["link"]
			ordered_ids = [source["owner_id"], link["controller_id"], link["recipient_id"]]
			_roles[source["owner_id"]] = "A"
			_roles[link["controller_id"]] = "B"
			_roles[link["recipient_id"]] = "C"
			break
	for actor in fixture.get("initial_actors", []):
		if not ordered_ids.has(actor["id"]):
			ordered_ids.append(actor["id"])
	var palette: Array[Color] = [CYAN, AMBER, VIOLET]
	for index in range(ordered_ids.size()):
		var actor_id: String = str(ordered_ids[index])
		var position := Vector3(-2.9 + float(index % 3) * 3.55, 0, float(index / 3) * -3.0)
		var color: Color = palette[index % palette.size()]
		_positions[actor_id] = position
		_colors[actor_id] = color
		if not _roles.has(actor_id):
			_roles[actor_id] = ["A", "B", "C"][index] if index < 3 else "ACTOR %d" % (index + 1)
		var actor_root := Node3D.new()
		actor_root.name = "Actor_" + actor_id
		actor_root.position = position
		_effects.add_child(actor_root)
		_actor_nodes[actor_id] = actor_root
		_ring(actor_root, Vector3(0, 0.02, 0), 0.69, 0.73, _material(color * 0.45, true))
		var torso := CapsuleMesh.new()
		torso.radius = 0.36
		torso.height = 1.3
		_mesh(actor_root, torso, Vector3(0, 1.0, 0), _material(color.darkened(0.4)))
		var helmet := SphereMesh.new()
		helmet.radius = 0.31
		helmet.height = 0.62
		_mesh(actor_root, helmet, Vector3(0, 1.78, 0), _material(Color(0.13, 0.18, 0.25)))
		_box(actor_root, Vector3(0, 1.80, 0.28), Vector3(0.43, 0.105, 0.08), color, true)
		_box(actor_root, Vector3(0, 1.25, 0.33), Vector3(0.12, 0.33, 0.06), color, true)
		for side in [-1, 1]:
			_box(actor_root, Vector3(float(side) * 0.42, 1.35, 0), Vector3(0.22, 0.36, 0.45), color.darkened(0.22))
			_box(actor_root, Vector3(float(side) * 0.2, 0.20, 0.08), Vector3(0.24, 0.4, 0.42), Color(0.10, 0.14, 0.2))
		var title := _label_3d(actor_root, str(_roles[actor_id]), Vector3(0, 2.55, 0), color, 31)
		title.name = "RoleLabel"
		var resource_label := _label_3d(actor_root, "", Vector3(0, 2.20, 0), Color(0.9, 0.95, 1), 24)
		resource_label.name = "ResourceLabel"


func _sync_presentation() -> void:
	if _case.is_empty() or not _error.is_empty():
		return
	var snapshot: Dictionary = model.get_snapshot()
	var actors: Dictionary = snapshot.get("actors", {})
	var sources: Dictionary = snapshot.get("sources", {})
	var links: Dictionary = snapshot.get("links", {})
	for actor_id in _actor_nodes:
		var actor: Dictionary = actors.get(actor_id, {})
		var node: Node3D = _actor_nodes[actor_id]
		node.visible = actor.get("present", false)
		var role_label: Label3D = node.get_node("RoleLabel")
		role_label.text = _actor_role_label(actor_id, snapshot)
		var resource_label: Label3D = node.get_node("ResourceLabel")
		resource_label.text = "%s  |  HP %d / %d\nST %d / %d" % [actor_id,
			int(actor.get("hp", 0)), int(actor.get("max_hp", 0)), int(actor.get("stamina", 0)), int(actor.get("max_stamina", 0))]
	_prune(_source_nodes, sources)
	for source_id in sources:
		if _source_nodes.has(source_id):
			continue
		var source: Dictionary = sources[source_id]
		var aura := Node3D.new()
		aura.name = "SourceAura_" + str(source_id)
		aura.position = _positions.get(source["owner_id"], Vector3.ZERO)
		_effects.add_child(aura)
		_source_nodes[source_id] = aura
		_ring(aura, Vector3(0, 0.08, 0), 0.83, 0.91, _material(CYAN, true))
		_ring(aura, Vector3(0, 0.10, 0), 1.03, 1.055, _material(CYAN * 0.65, true))
	_prune(_link_nodes, links)
	for link_id in links:
		if _link_nodes.has(link_id):
			continue
		var link: Dictionary = links[link_id]
		var source: Dictionary = sources.get(link["source_id"], {})
		if source.is_empty():
			continue
		var connection := Node3D.new()
		connection.name = "Redirect_" + str(link_id)
		_effects.add_child(connection)
		_link_nodes[link_id] = connection
		var route: Array[Vector3] = _route(source, link)
		_arrow(connection, route[0], route[1], CYAN)
		_arrow(connection, route[1], route[2], VIOLET)
		_label_3d(connection, "SOURCE → CONTROL", (route[0] + route[1]) * 0.5 + Vector3(0, 0.2, 0), CYAN, 18)
		_label_3d(connection, "REDIRECT →", (route[1] + route[2]) * 0.5 + Vector3(0, 0.2, 0), VIOLET, 18)
	_sync_pulses(snapshot, sources, links)
	_sync_interface(snapshot)


func _route(source: Dictionary, link: Dictionary) -> Array[Vector3]:
	var owner: String = source["owner_id"]
	var recipient: String = link["recipient_id"]
	var owner_position: Vector3 = _positions.get(owner, Vector3.ZERO)
	var recipient_position: Vector3 = _positions.get(recipient, Vector3.ZERO)
	var controller_position: Vector3 = _positions.get(link["controller_id"], Vector3.ZERO)
	var reverse := owner_position.x > recipient_position.x
	var offset := Vector3(0, 0.92 if reverse else 0.58, 0.45 if reverse else 0.72)
	# A successor may put the controller beyond its recipient in this fixed
	# staging. Separate the two directional segments instead of retracing a line.
	if controller_position.x < minf(owner_position.x, recipient_position.x) or controller_position.x > maxf(owner_position.x, recipient_position.x):
		controller_position.z += 1.5
	return [owner_position + offset, controller_position + offset, recipient_position + offset]


func _sync_pulses(snapshot: Dictionary, sources: Dictionary, links: Dictionary) -> void:
	var keep_pulses: Dictionary = {}
	var keep_responses: Dictionary = {}
	var response_rows: Dictionary = {}
	for row in snapshot.get("recent_pulses", []):
		var transition: Dictionary = row.get("transition", {})
		var source_id: String = str(transition.get("source_id", ""))
		var link_id: String = str(transition.get("link_id", "")) if transition.get("link_id") != null else ""
		if not sources.has(source_id) or (not link_id.is_empty() and not links.has(link_id)):
			continue
		var pulse_id: String = str(transition.get("pulse_id", ""))
		if pulse_id.is_empty():
			continue
		keep_pulses[pulse_id] = true
		var progress: float = clampf(float(row.get("visual_progress", 0.0)), 0.0, 1.0)
		if not _pulse_nodes.has(pulse_id):
			var pulse := Node3D.new()
			pulse.name = "Pulse_" + pulse_id
			_effects.add_child(pulse)
			_pulse_nodes[pulse_id] = pulse
			var orb := SphereMesh.new()
			orb.radius = 0.13
			orb.height = 0.26
			_mesh(pulse, orb, Vector3.ZERO, _material(Color(0.90, 0.98, 1.0), true))
		var pulse_node: Node3D = _pulse_nodes[pulse_id]
		if not link_id.is_empty():
			var route := _route(row["source"], row["link"])
			pulse_node.position = route[0].lerp(route[1], progress * 2.0) if progress < 0.5 else route[1].lerp(route[2], (progress - 0.5) * 2.0)
		else:
			pulse_node.position = _positions.get(transition["owner_id"], Vector3.ZERO) + Vector3(0, 0.5 + progress, 0)
		for allocation in ["donor", "recipient"]:
			var target_id = transition.get("owner_id") if allocation == "donor" else transition.get("recipient_id")
			if target_id == null or not _positions.has(target_id):
				continue
			var restored: int = int(transition.get(allocation + "_restored", 0))
			var raw: int = int(transition.get(allocation + "_raw", 0))
			var overheal: int = int(transition.get(allocation + "_overheal", 0))
			if raw == 0:
				continue
			var response_id := pulse_id + ":" + str(target_id)
			keep_responses[response_id] = true
			var row_index: int = int(response_rows.get(target_id, 0))
			response_rows[target_id] = row_index + 1
			if not _response_nodes.has(response_id):
				var response := Node3D.new()
				response.name = "ActualResponse_" + response_id
				response.position = _positions[target_id]
				_effects.add_child(response)
				_response_nodes[response_id] = response
				if restored > 0:
					_ring(response, Vector3(0, 0.15, 0), 0.58, 0.66, _material(GREEN, true))
				var wording := "+%d HP" % restored if restored > 0 else "0 HP restored"
				var response_label := _label_3d(response, "%s\nraw %d · overheal %d" % [wording, raw, overheal], Vector3(0, 3.15, 0), GREEN if restored > 0 else MUTED, 26)
				response_label.name = "RestorationLabel"
			# Concurrent independent pulses keep their own identity and visible row.
			var label: Label3D = _response_nodes[response_id].get_node("RestorationLabel")
			label.position.y = 3.15 + float(row_index) * 0.55
	_prune(_pulse_nodes, keep_pulses)
	_prune(_response_nodes, keep_responses)


func _build_interface() -> void:
	var layer := CanvasLayer.new()
	add_child(layer)
	var ui := Control.new()
	ui.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	ui.mouse_filter = Control.MOUSE_FILTER_IGNORE
	layer.add_child(ui)
	var title := _ui_label("HP LINK  /  PRESENTATION LAB", 27, Color(0.9, 0.96, 1.0))
	title.position = Vector2(26, 22)
	ui.add_child(title)
	var subtitle := _ui_label("Source → controller → recipient. Follow each authoritative allocation.", 15, MUTED)
	subtitle.position = Vector2(28, 59)
	ui.add_child(subtitle)
	var badge := _ui_label("EXPERIMENTAL  ·  LOCAL FIXTURE", 13, CYAN)
	badge.position = Vector2(1090, 30)
	ui.add_child(badge)
	var debug_panel := PanelContainer.new()
	debug_panel.position = Vector2(24, 112)
	debug_panel.size = Vector2(310, 650)
	debug_panel.add_theme_stylebox_override("panel", _panel_style())
	ui.add_child(debug_panel)
	var debug_box := VBoxContainer.new()
	debug_box.add_theme_constant_override("separation", 10)
	debug_panel.add_child(debug_box)
	debug_box.add_child(_ui_label("EVENT INSPECTOR", 14, CYAN))
	_status_label = _ui_label("Awaiting fixture", 16, Color.WHITE)
	_status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	debug_box.add_child(_status_label)
	_debug_label = RichTextLabel.new()
	_debug_label.bbcode_enabled = true
	_debug_label.fit_content = false
	_debug_label.custom_minimum_size = Vector2(272, 535)
	_debug_label.add_theme_font_size_override("normal_font_size", 14)
	_debug_label.add_theme_color_override("default_color", Color(0.8, 0.86, 0.93))
	debug_box.add_child(_debug_label)
	var staging_note := _ui_label("Presentation staging · positions are illustrative\nHP and stamina are absolute server snapshots", 12, MUTED)
	staging_note.position = Vector2(355, 661)
	ui.add_child(staging_note)
	for index in range(3):
		var card := PanelContainer.new()
		card.position = Vector2(355 + index * 350, 704)
		card.size = Vector2(332, 74)
		card.add_theme_stylebox_override("panel", _panel_style())
		ui.add_child(card)
		var label := _ui_label("", 15, [CYAN, AMBER, VIOLET][index])
		card.add_child(label)
		_cards.append(label)
	var controls := PanelContainer.new()
	controls.position = Vector2(24, 798)
	controls.size = Vector2(1392, 80)
	controls.add_theme_stylebox_override("panel", _panel_style())
	ui.add_child(controls)
	var rows := VBoxContainer.new()
	rows.add_theme_constant_override("separation", 7)
	controls.add_child(rows)
	var buttons := HBoxContainer.new()
	buttons.add_theme_constant_override("separation", 10)
	rows.add_child(buttons)
	_case_picker = OptionButton.new()
	_case_picker.custom_minimum_size = Vector2(280, 30)
	_case_picker.item_selected.connect(func(index: int): load_case(str(_cases[index]["case_id"])))
	buttons.add_child(_case_picker)
	_play_button = Button.new()
	_play_button.text = "Play"
	_play_button.custom_minimum_size.x = 90
	_play_button.pressed.connect(func(): set_playing(not model.get_snapshot().get("playing", false)))
	buttons.add_child(_play_button)
	var restart_button := Button.new()
	restart_button.text = "Restart"
	restart_button.pressed.connect(restart_viewer)
	buttons.add_child(restart_button)
	_speed_picker = OptionButton.new()
	for speed in [0.25, 0.5, 1.0, 2.0]:
		_speed_picker.add_item(str(speed) + "×")
	_speed_picker.select(2)
	_speed_picker.item_selected.connect(func(index: int): set_speed([0.25, 0.5, 1.0, 2.0][index]))
	buttons.add_child(_speed_picker)
	buttons.add_child(_ui_label("PLAYBACK", 12, MUTED))
	_clock_label = _ui_label("", 15, Color.WHITE)
	_clock_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_clock_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	buttons.add_child(_clock_label)
	_slider = HSlider.new()
	_slider.step = 0.1
	_slider.custom_minimum_size.y = 15
	_slider.value_changed.connect(func(value: float):
		if not _ui_sync:
			seek_tick(value))
	rows.add_child(_slider)
	_error_label = _ui_label("", 22, Color(1.0, 0.53, 0.42))
	_error_label.position = Vector2(380, 220)
	_error_label.size = Vector2(960, 300)
	_error_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	ui.add_child(_error_label)


func _sync_interface(snapshot: Dictionary) -> void:
	_ui_sync = true
	_slider.value = float(snapshot.get("position_tick", 0))
	_play_button.text = "Pause" if snapshot.get("playing", false) else "Play"
	var speeds := [0.25, 0.5, 1.0, 2.0]
	_speed_picker.select(-1)
	for index in range(speeds.size()):
		if is_equal_approx(float(speeds[index]), float(snapshot.get("speed", 1.0))):
			_speed_picker.select(index)
	_clock_label.text = "TICK %.1f / %d    ·    %.2f s    ·    %s×" % [
		float(snapshot.get("position_tick", 0)), int(snapshot.get("end_tick", 0)),
		float(snapshot.get("position_tick", 0)) / maxf(1.0, float(snapshot.get("tick_rate", 10))),
		str(snapshot.get("speed", 1.0))]
	_ui_sync = false
	var reason: String = str(snapshot.get("terminal_reason", ""))
	_status_label.text = str(_case.get("label", ""))
	var debug := "[color=#8196ad]SOURCE / REDIRECT / PULSE[/color]\n%d  /  %d  /  %d active\n" % [_source_nodes.size(), _link_nodes.size(), _pulse_nodes.size()]
	var last: Dictionary = snapshot.get("last_event", {})
	if not last.is_empty():
		var transition: Dictionary = last.get("transition", {})
		debug += "\n[color=#8196ad]AUTHORITATIVE EVENT[/color]\n%s\ntick %d · order %d:%d\n" % [
			str(transition.get("kind", "")).to_upper(), int(last.get("tick", 0)), int(last.get("seq", 0)), int(transition.get("sequence", 0))]
		debug += "\nsource  %s\nowner   %s\nlink       %s\ncontrol  %s\nreceive  %s\n" % [
			str(transition.get("source_id", "—")), str(transition.get("owner_id", "—")),
			str(transition.get("link_id", "—")), str(transition.get("controller_id", "—")), str(transition.get("recipient_id", "—"))]
		if transition.get("kind", "") == "pulse":
			debug += "\n[color=#8196ad]ALLOCATION / ACTUAL HP[/color]\nS %d · redirect %.1f%%\n%s raw %d → +%d HP · overheal %d\n%s raw %d → +%d HP · overheal %d\n%s upkeep %d stamina\npulse  %s\n" % [
				int(transition.get("source_raw", 0)), float(transition.get("fraction_ppm", 0)) / 10000.0,
				str(transition.get("owner_id", "—")),
				int(transition.get("donor_raw", 0)), int(transition.get("donor_restored", 0)), int(transition.get("donor_overheal", 0)),
				str(transition.get("recipient_id", "—")),
				int(transition.get("recipient_raw", 0)), int(transition.get("recipient_restored", 0)), int(transition.get("recipient_overheal", 0)),
				str(transition.get("payer_id", "—")), int(transition.get("paid_stamina", 0)), str(transition.get("pulse_id", ""))]
	else:
		debug += "\nBefore activation.\nNo source or redirect is active."
	if not reason.is_empty():
		var terminal: Dictionary = snapshot.get("last_terminal_event", {})
		var record: Dictionary = terminal.get("transition", {})
		var identity: String = str(record.get("link_id")) if record.get("link_id") != null else str(record.get("source_id", ""))
		debug += "\n[color=#ffbc67]LAST TERMINATION[/color]\n%s · tick %d\n%s" % [identity, int(terminal.get("tick", 0)), reason]
	_debug_label.text = debug
	var actor_ids: Array = _positions.keys()
	for index in range(_cards.size()):
		if index >= actor_ids.size():
			_cards[index].text = ""
			continue
		var actor_id: String = actor_ids[index]
		var actor: Dictionary = snapshot.get("actors", {}).get(actor_id, {})
		var presence := "" if actor.get("present", false) else " · ABSENT"
		_cards[index].text = "%s%s\nHP %d / %d     ST %d / %d" % [_actor_role_label(actor_id, snapshot), presence,
			int(actor.get("hp", 0)), int(actor.get("max_hp", 0)), int(actor.get("stamina", 0)), int(actor.get("max_stamina", 0))]


func _actor_role_label(actor_id: String, snapshot: Dictionary) -> String:
	var roles: Array[String] = []
	for source in snapshot.get("sources", {}).values():
		if source.get("owner_id") == actor_id and not roles.has("SOURCE"):
			roles.append("SOURCE")
	for link in snapshot.get("links", {}).values():
		if link.get("controller_id") == actor_id and not roles.has("CONTROL"):
			roles.append("CONTROL")
		if link.get("recipient_id") == actor_id and not roles.has("RECIPIENT"):
			roles.append("RECIPIENT")
	return "%s · %s · %s" % [_roles.get(actor_id, "ACTOR"), actor_id, " / ".join(roles) if not roles.is_empty() else "IDLE"]


func _material(color: Color, unshaded: bool = false) -> StandardMaterial3D:
	var result := StandardMaterial3D.new()
	result.albedo_color = color
	result.roughness = 0.7
	result.metallic = 0.25 if not unshaded else 0.0
	if unshaded:
		result.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	return result


func _mesh(parent: Node3D, shape: Mesh, position: Vector3, material: Material) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.mesh = shape
	instance.position = position
	instance.material_override = material
	parent.add_child(instance)
	return instance


func _box(parent: Node3D, position: Vector3, size: Vector3, color: Color, unshaded: bool = false) -> void:
	var shape := BoxMesh.new()
	shape.size = size
	_mesh(parent, shape, position, _material(color, unshaded))


func _ring(parent: Node3D, position: Vector3, inner: float, outer: float, material: Material) -> void:
	var shape := TorusMesh.new()
	shape.inner_radius = inner
	shape.outer_radius = outer
	shape.rings = 40
	shape.ring_segments = 8
	_mesh(parent, shape, position, material)


func _arrow(parent: Node3D, from: Vector3, to: Vector3, color: Color) -> void:
	var direction := (to - from).normalized()
	var start := from + direction * 0.65
	var finish := to - direction * 0.65
	var line := CylinderMesh.new()
	line.top_radius = 0.025
	line.bottom_radius = 0.025
	line.height = start.distance_to(finish)
	line.radial_segments = 8
	var stem := _mesh(parent, line, (start + finish) * 0.5, _material(color * 0.65, true))
	stem.quaternion = Quaternion(Vector3.UP, direction)
	var tip := CylinderMesh.new()
	tip.top_radius = 0.0
	tip.bottom_radius = 0.13
	tip.height = 0.32
	tip.radial_segments = 12
	var head := _mesh(parent, tip, finish - direction * 0.12, _material(color, true))
	head.quaternion = Quaternion(Vector3.UP, direction)


func _label_3d(parent: Node3D, text: String, position: Vector3, color: Color, font_size: int) -> Label3D:
	var label := Label3D.new()
	label.text = text
	label.position = position
	label.modulate = color
	label.font_size = font_size
	label.pixel_size = 0.006
	label.outline_size = 4
	label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	label.no_depth_test = true
	parent.add_child(label)
	return label


func _ui_label(text: String, font_size: int, color: Color) -> Label:
	var label := Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_color_override("font_color", color)
	return label


func _panel_style() -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.025, 0.043, 0.075, 0.95)
	style.border_color = Color(0.12, 0.23, 0.32)
	style.set_border_width_all(1)
	style.set_corner_radius_all(8)
	style.content_margin_left = 16
	style.content_margin_right = 16
	style.content_margin_top = 12
	style.content_margin_bottom = 12
	return style
