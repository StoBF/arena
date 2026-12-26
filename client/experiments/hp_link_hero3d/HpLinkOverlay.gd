extends Node3D
## Deliberately no combatant references, action APIs, AnimationPlayer or timers.
## The only integration inputs are immutable display snapshots and world anchors.

const SOURCE_COLOR := Color(0.12, 0.65, 0.79)
const REDIRECT_COLOR := Color(0.59, 0.37, 0.83)
const RESTORE_COLOR := Color(0.35, 0.95, 0.61)
var _sources: Dictionary = {}
var _links: Dictionary = {}
var _pulses: Dictionary = {}
var _responses: Dictionary = {}
var _anchors: Dictionary = {}
var _routes: Dictionary = {}


func update_overlay(snapshot: Dictionary, anchors: Dictionary) -> void:
	_anchors = anchors.duplicate(true)
	var sources: Dictionary = snapshot.get("sources", {})
	var links: Dictionary = snapshot.get("links", {})
	_prune(_sources, sources)
	for source_id in sources:
		var owner: String = sources[source_id].owner_id
		if not anchors.has(owner):
			continue
		if not _sources.has(source_id):
			var aura := Node3D.new()
			add_child(aura)
			_ring(aura, 0.64, 0.69, SOURCE_COLOR)
			_sources[source_id] = aura
		_sources[source_id].position = anchors[owner] - Vector3(0, 1.0, 0)
	_prune(_links, links)
	_routes.clear()
	for link_id in links:
		var link: Dictionary = links[link_id]
		var source: Dictionary = sources.get(link.source_id, {})
		if source.is_empty() or not anchors.has(source.owner_id) or not anchors.has(link.controller_id) or not anchors.has(link.recipient_id):
			continue
		var route: Array[Vector3] = [anchors[source.owner_id], anchors[link.controller_id], anchors[link.recipient_id]]
		# Small routing separation preserves opposite independent links.
		var lift := Vector3(0, 0.14 if route[0].x > route[2].x else -0.14, 0)
		for index in range(3):
			route[index] += lift
		_routes[link_id] = route
		if not _links.has(link_id):
			var connection := Node3D.new()
			add_child(connection)
			_segment(connection, SOURCE_COLOR)
			_segment(connection, REDIRECT_COLOR)
			_links[link_id] = connection
		var root_node: Node3D = _links[link_id]
		_update_segment(root_node.get_child(0), route[0], route[1])
		_update_segment(root_node.get_child(1), route[1], route[2])
	var pulse_keep: Dictionary = {}
	var response_keep: Dictionary = {}
	var response_rows: Dictionary = {}
	for event in snapshot.get("recent_pulses", []):
		var record: Dictionary = event.transition
		var pulse_id: String = record.pulse_id
		if not sources.has(record.source_id) or record.link_id != null and not links.has(record.link_id):
			continue
		pulse_keep[pulse_id] = true
		if not _pulses.has(pulse_id):
			var sphere := SphereMesh.new()
			sphere.radius = 0.075
			sphere.height = 0.15
			_pulses[pulse_id] = _mesh(self, sphere, Color(0.80, 0.95, 1.0))
		var progress: float = float(event.get("visual_progress", 0.0))
		if record.link_id != null and _routes.has(record.link_id):
			var route: Array = _routes[record.link_id]
			_pulses[pulse_id].position = route[0].lerp(route[1], progress * 2.0) if progress < 0.5 else route[1].lerp(route[2], progress * 2.0 - 1.0)
		elif anchors.has(record.owner_id):
			_pulses[pulse_id].position = anchors[record.owner_id] + Vector3(0, progress * 0.3, 0)
		for allocation in ["donor", "recipient"]:
			var actor_id = record.owner_id if allocation == "donor" else record.recipient_id
			var restored: int = int(record[allocation + "_restored"])
			if restored <= 0 or actor_id == null or not anchors.has(actor_id):
				continue
			var response_id: String = pulse_id + ":" + str(actor_id)
			response_keep[response_id] = true
			var row: int = int(response_rows.get(actor_id, 0))
			response_rows[actor_id] = row + 1
			if not _responses.has(response_id):
				var response := Node3D.new()
				add_child(response)
				_ring(response, 0.47, 0.51, RESTORE_COLOR)
				var label := Label3D.new()
				label.name = "ActualRestoration"
				label.text = "+%d HP" % restored
				label.font_size = 26
				label.pixel_size = 0.005
				label.modulate = RESTORE_COLOR
				label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
				label.no_depth_test = true
				response.add_child(label)
				_responses[response_id] = response
			_responses[response_id].position = anchors[actor_id] - Vector3(0, 0.95, 0)
			_responses[response_id].get_node("ActualRestoration").position.y = 2.6 + float(row) * 0.28
	_prune(_pulses, pulse_keep)
	_prune(_responses, response_keep)


func clear() -> void:
	for nodes in [_sources, _links, _pulses, _responses]:
		_prune(nodes, {})
	_anchors.clear()
	_routes.clear()


func get_snapshot() -> Dictionary:
	var anchors: Dictionary = {}
	for id in _anchors:
		anchors[id] = _vector(_anchors[id])
	var routes: Dictionary = {}
	for id in _routes:
		routes[id] = [_vector(_routes[id][0]), _vector(_routes[id][1]), _vector(_routes[id][2])]
	return {"enabled": visible, "source_ids": _keys(_sources), "link_ids": _keys(_links),
		"pulse_ids": _keys(_pulses), "response_ids": _keys(_responses),
		"source_count": _sources.size(), "link_count": _links.size(),
		"pulse_count": _pulses.size(), "response_count": _responses.size(),
		"anchors": anchors, "link_endpoints": routes, "node_count": _count(self)}


func _vector(value: Vector3) -> Array:
	return [value.x, value.y, value.z]


func _keys(values: Dictionary) -> Array:
	var result: Array = values.keys()
	result.sort()
	return result


func _count(node: Node) -> int:
	var result := 1
	for child in node.get_children():
		result += _count(child)
	return result


func _prune(nodes: Dictionary, keep: Dictionary) -> void:
	for id in nodes.keys():
		if not keep.has(id):
			var node: Node = nodes[id]
			nodes.erase(id)
			remove_child(node)
			node.free()


func _material(color: Color) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	return material


func _mesh(parent: Node3D, shape: Mesh, color: Color) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	node.mesh = shape
	node.material_override = _material(color)
	parent.add_child(node)
	return node


func _ring(parent: Node3D, inner: float, outer: float, color: Color) -> void:
	var ring := TorusMesh.new()
	ring.inner_radius = inner
	ring.outer_radius = outer
	ring.rings = 40
	ring.ring_segments = 6
	_mesh(parent, ring, color)


func _segment(parent: Node3D, color: Color) -> void:
	var root_node := Node3D.new()
	parent.add_child(root_node)
	var line := CylinderMesh.new()
	line.top_radius = 0.014
	line.bottom_radius = 0.014
	line.height = 1.0
	line.radial_segments = 8
	_mesh(root_node, line, color)
	var cone := CylinderMesh.new()
	cone.top_radius = 0.0
	cone.bottom_radius = 0.075
	cone.height = 0.22
	cone.radial_segments = 10
	_mesh(root_node, cone, color)


func _update_segment(node: Node3D, from: Vector3, to: Vector3) -> void:
	var delta := to - from
	var distance := delta.length()
	node.visible = distance > 0.05
	if not node.visible:
		return
	var direction := delta / distance
	var stem: MeshInstance3D = node.get_child(0)
	stem.position = (from + to) * 0.5
	stem.scale.y = maxf(0.01, distance - 0.45)
	stem.quaternion = Quaternion(Vector3.UP, direction)
	var tip: MeshInstance3D = node.get_child(1)
	tip.position = to - direction * 0.3
	tip.quaternion = Quaternion(Vector3.UP, direction)
