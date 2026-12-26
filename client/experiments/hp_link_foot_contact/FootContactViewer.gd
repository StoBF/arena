extends "res://AuthoritativeHpLinkViewer.gd"
## Isolated A1.8 viewer; markers and camera never select or sample an action.
const ContactTimeline = preload("res://FootContactTimeline.gd")
const ContactDriver = preload("res://FootContactDriver.gd")
const MODES := ["baseline", "inference", "correction"]
var _contact_mode := "correction"
var _contact_markers_enabled := false
var _contact_markers: Dictionary = {}
var _contact_root: Node3D
var _contact_picker: OptionButton
var _marker_toggle: CheckButton
var _feet_closeup := false
var _closeup_actor := ""


func _ready() -> void:
	timeline = ContactTimeline.new()
	_contact_root = Node3D.new()
	_contact_root.name = "ReadOnlyContactMarkers"
	add_child(_contact_root)
	super._ready()
	_build_contact_controls()


func _clear_actors() -> void:
	if is_instance_valid(_contact_root):
		for node in _contact_root.get_children(): node.free()
	_contact_markers.clear()
	super._clear_actors()


func _create_actor(actor_view: Dictionary) -> void:
	super._create_actor(actor_view)
	var id: String = str(actor_view.id)
	var driver = ContactDriver.new()
	driver.bind(combatants[id])
	driver.set_contact_validator(Callable(timeline, "validate_contact_descriptor"))
	driver.set_contact_mode(_contact_mode)
	drivers[id] = driver
	_contact_markers[id] = {}
	for foot in ["left", "right"]:
		var support := _marker_sphere(0.025, Color(0.3, 1.0, 0.55))
		var anchor := _marker_sphere(0.035, Color(1.0, 0.82, 0.18))
		var line := MeshInstance3D.new()
		var cylinder := CylinderMesh.new()
		cylinder.top_radius = 0.006
		cylinder.bottom_radius = 0.006
		cylinder.height = 1.0
		line.mesh = cylinder
		line.material_override = _marker_material(Color(1.0, 0.67, 0.17))
		_contact_root.add_child(line)
		_contact_markers[id][foot] = {"support": support, "anchor": anchor, "line": line}


func _marker_material(color: Color) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.albedo_color = color
	material.no_depth_test = true
	return material


func _marker_sphere(radius: float, color: Color) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	var sphere := SphereMesh.new()
	sphere.radius = radius
	sphere.height = radius * 2.0
	node.mesh = sphere
	node.material_override = _marker_material(color)
	_contact_root.add_child(node)
	return node


func _build_contact_controls() -> void:
	var panel := PanelContainer.new()
	panel.position = Vector2(1092, 78)
	panel.size = Vector2(330, 112)
	_ui.add_child(panel)
	var box := VBoxContainer.new()
	panel.add_child(box)
	var label := Label.new()
	label.text = "EXPERIMENTAL VISUAL FOOT CONTACT"
	label.add_theme_font_size_override("font_size", 12)
	box.add_child(label)
	_contact_picker = OptionButton.new()
	for text in ["A · A1.7 baseline", "B · Inference only", "C · Bounded foot correction"]:
		_contact_picker.add_item(text)
	_contact_picker.select(MODES.find(_contact_mode))
	_contact_picker.item_selected.connect(func(index: int): set_contact_mode(MODES[index]))
	box.add_child(_contact_picker)
	_marker_toggle = CheckButton.new()
	_marker_toggle.text = "Support / anchor debug markers"
	_marker_toggle.toggled.connect(set_contact_markers_enabled)
	box.add_child(_marker_toggle)


func set_contact_mode(value: String) -> bool:
	if not value in MODES:
		return false
	_contact_mode = value
	for driver in drivers.values(): driver.set_contact_mode(value)
	if is_instance_valid(_contact_picker): _contact_picker.select(MODES.find(value))
	if _validated: _sync()
	return true


func set_contact_markers_enabled(value: bool) -> void:
	_contact_markers_enabled = value
	if is_instance_valid(_marker_toggle): _marker_toggle.set_pressed_no_signal(value)
	_update_contact_markers()


func set_feet_closeup(value: bool, actor_id: String = "a0") -> void:
	_feet_closeup = value and combatants.has(actor_id)
	_closeup_actor = actor_id if _feet_closeup else ""
	if _feet_closeup:
		# Capture once; later sync leaves this camera fixed over the whole segment.
		_camera.size = 3.0
		var focus: Vector3 = combatants[actor_id].global_position + Vector3(-0.555, 0.12, 0.0)
		_camera.position = focus + Vector3(0.0, 2.4, 5.0)
		_camera.look_at(focus, Vector3.UP)
	else:
		_frame_actors()


func _frame_actors() -> void:
	if not _feet_closeup:
		super._frame_actors()


func _sync() -> void:
	super._sync()
	_update_contact_markers()


func _update_contact_markers() -> void:
	if not is_instance_valid(_contact_root): return
	_contact_root.visible = _contact_markers_enabled and _validated
	for actor_id in _contact_markers:
		var captured: Dictionary = drivers[actor_id].get_snapshot() if drivers.has(actor_id) else {}
		for foot in _contact_markers[actor_id]:
			var nodes: Dictionary = _contact_markers[actor_id][foot]
			var contact: Dictionary = captured.get("foot_contacts", {}).get(foot, {})
			var has_support: bool = contact.has("support_world")
			nodes.support.visible = has_support
			nodes.anchor.visible = has_support and contact.get("has_anchor", false)
			nodes.line.visible = nodes.anchor.visible
			if not has_support: continue
			var support: Vector3 = contact.support_world
			nodes.support.position = support
			var colors := {"swing": Color(0.5, 0.6, 0.7), "candidate": Color(1, 0.85, 0.1), "stance": Color(0.2, 1, 0.5), "release": Color(1, 0.4, 0.75)}
			nodes.support.material_override.albedo_color = colors.get(str(contact.get("state", "swing")), Color.WHITE)
			if not nodes.anchor.visible: continue
			var anchor: Vector3 = contact.anchor_world
			nodes.anchor.position = anchor
			var delta: Vector3 = anchor - support
			if delta.length() < 0.00001:
				nodes.line.visible = false
			else:
				nodes.line.transform = Transform3D(Basis(Quaternion(Vector3.UP, delta.normalized())), (anchor + support) * 0.5)
				nodes.line.scale = Vector3(1.0, delta.length(), 1.0)


func get_visual_snapshot() -> Dictionary:
	var result: Dictionary = super.get_visual_snapshot()
	var state: Dictionary = timeline.get_snapshot() if _validated else {}
	result.pose_blend_policy_version = state.get("pose_blend_policy_version", "")
	result.pose_blends = state.get("pose_blends", {}).duplicate(true)
	result.foot_contact_policy_version = state.get("foot_contact_policy_version", "")
	result.contacts = state.get("contacts", {}).duplicate(true)
	result.contact_mode = _contact_mode
	result.contact_markers_enabled = _contact_markers_enabled
	result.contact_marker_node_count = _contact_root.get_child_count() if is_instance_valid(_contact_root) else 0
	result.feet_closeup = _feet_closeup
	result.closeup_actor = _closeup_actor
	return result


func _sync_ui(snapshot: Dictionary) -> void:
	super._sync_ui(snapshot)
	if _validated:
		_badge.text = "VALIDATED LOCAL SERVER CAPTURE · visual foot contact · " + _contact_mode
		_inspector.tooltip_text += "\nFoot contact is a calibrated visual heuristic, not a server/physics contact.\nHorizontal placement only; original root, action, gait and HP-link clocks are unchanged."
	for id in _cards:
		var contacts: Dictionary = drivers[id].get_snapshot().get("foot_contacts", {})
		for foot in ["left", "right"]:
			var state: Dictionary = contacts.get(foot, {})
			_cards[id].tooltip_text += "\n%s foot: %s · applied=%s · %s" % [foot, state.get("state", "unavailable"), state.get("applied", false), state.get("fallback_reason", "")]
