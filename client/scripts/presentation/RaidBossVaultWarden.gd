extends Node3D
## Reproducible, texture-free reference interpretation. +Z front, +Y up.
## Articulated mesh batches are presentation only; no combat collision is added.
const VISUAL_KEY := "raid_boss.vault_warden_v1"
const STONE := 0
const BRASS := 1
const CYAN := 2
const JOINT := 3
var _bones: Dictionary = {}
var _rest: Dictionary = {}
var _batches: Dictionary = {}
var _materials: Array[StandardMaterial3D] = []
var _triangles := 0
var _meshes := 0
var _clock := 0.0
var _elapsed := 0.0
var _duration := 1.0
var _action := "idle"
var _paused := false
var _built := false
var _origin: Marker3D
var _replay_driven := false
var _action_start_ms := 0.0
var _step_phase_anchor := 0.0
var _step_anchor_ms := 0.0
var _step_rate := 1.0

func _ready() -> void:
	_build()

func _process(delta: float) -> void:
	if _paused or _replay_driven:
		return
	_clock += delta
	_elapsed += delta
	_pose()

func configure_from_snapshot(_snapshot: Dictionary) -> void:
	_build()
	_replay_driven = true
	# Actor roots face Godot -Z. This asset is authored +Z, like the supplied sheet.
	rotation_degrees.y = 180.0

func _joint(parent: Node3D, key: String, at: Vector3) -> Node3D:
	var joint := Node3D.new()
	joint.name = key
	joint.position = at
	parent.add_child(joint)
	_bones[key] = joint
	return joint

func _build() -> void:
	if _built:
		return
	_built = true
	for color: Color in [Color("3b3e40"), Color("9b8464"), Color("38ded5"), Color("191f21")]:
		var material := StandardMaterial3D.new()
		material.albedo_color = color
		material.vertex_color_use_as_albedo = true
		material.roughness = 0.80
		material.metallic = 0.65 if _materials.size() == BRASS else 0.20
		_materials.append(material)
	_materials[CYAN].emission_enabled = true
	_materials[CYAN].emission = Color("1ddbd0")
	_materials[CYAN].emission_energy_multiplier = 1.5
	var rig := _joint(self, "rig", Vector3.ZERO)
	var pelvis := _joint(rig, "pelvis", Vector3(0, 1.30, 0))
	var torso := _joint(pelvis, "torso", Vector3(0, 0.37, 0))
	var head := _joint(torso, "head", Vector3(0, 0.99, -0.02))
	_box(pelvis, Vector3.ZERO, Vector3(0.77, 0.24, 0.51), JOINT)
	_plate(pelvis, Vector3(0, -0.05, 0.19), [Vector2(-0.38, 0.15), Vector2(0.38, 0.15), Vector2(0.25, -0.22), Vector2(-0.25, -0.22)], 0.35, STONE)
	_box(pelvis, Vector3(0, -0.13, 0.36), Vector3(0.30, 0.23, 0.12), STONE)
	_plate(torso, Vector3.ZERO, [Vector2(-0.34, -0.24), Vector2(0.34, -0.24), Vector2(0.55, 0.42), Vector2(0.43, 0.91), Vector2(-0.43, 0.91), Vector2(-0.55, 0.42)], 0.66, STONE)
	var horizontal := Basis.from_euler(Vector3(PI * 0.5, 0, 0))
	_ring(torso, Vector3(0, 0.91, -0.02), 0.30, 0.23, 0.09, BRASS, horizontal)
	# Layered vault-door breastplate and four radial locking lugs.
	for ring: Array in [[0.465, 0.001, 0.35, JOINT], [0.445, 0.397, 0.425, BRASS], [0.391, 0.323, 0.445, STONE], [0.316, 0.282, 0.485, BRASS], [0.276, 0.187, 0.495, STONE], [0.181, 0.001, 0.525, JOINT], [0.160, 0.123, 0.556, BRASS], [0.112, 0.001, 0.582, CYAN]]:
		_ring(torso, Vector3(0, 0.43, float(ring[2])), float(ring[0]), float(ring[1]), 0.055, int(ring[3]))
	for side: float in [-1.0, 1.0]:
		_box(torso, Vector3(side * 0.319, 0.43, 0.535), Vector3(0.235, 0.105, 0.10), STONE)
		_box(torso, Vector3(0, 0.43 + side * 0.319, 0.535), Vector3(0.105, 0.235, 0.10), STONE)
		_box(pelvis, Vector3(side * 0.38, 0.07, 0.04), Vector3(0.20, 0.18, 0.47), STONE)
		_box(pelvis, Vector3(side * 0.38, 0.145, 0.08), Vector3(0.19, 0.035, 0.40), BRASS)
		_beam(torso, Vector3(side * 0.37, 0.34, -0.335), Vector3(side * 0.24, 0.05, -0.345), 0.04, BRASS)
	for index: int in range(3):
		_box(torso, Vector3(0, 0.77 - index * 0.235, -0.38), Vector3(0.48 - index * 0.065, 0.185, 0.16), STONE)
	_box(head, Vector3(0, 0.15, 0), Vector3(0.37, 0.41, 0.34), STONE)
	_box(head, Vector3(0, 0.315, 0), Vector3(0.30, 0.07, 0.29), BRASS)
	_box(head, Vector3(0, 0.195, 0.177), Vector3(0.285, 0.095, 0.055), JOINT)
	_box(head, Vector3(0, 0.255, 0.187), Vector3(0.325, 0.065, 0.08), STONE)
	_box(head, Vector3(0, 0.09, 0.198), Vector3(0.055, 0.14, 0.065), STONE)
	for side: float in [-1.0, 1.0]:
		_box(head, Vector3(side * 0.075, 0.199, 0.212), Vector3(0.084, 0.027, 0.018), CYAN)
		_box(head, Vector3(side * 0.11, 0.075, 0.18), Vector3(0.09, 0.145, 0.065), STONE)
		_arm(torso, side)
		_leg(pelvis, side)
	_origin = Marker3D.new()
	_origin.position = Vector3(0, -0.65, 0.27)
	_bones.forearm_r.add_child(_origin)
	for entry: Dictionary in _batches.values():
		var instance := MeshInstance3D.new()
		instance.mesh = (entry.tool as SurfaceTool).commit()
		instance.material_override = _materials[int(entry.material)]
		(entry.owner as Node3D).add_child(instance)
		_meshes += 1
	_batches.clear()
	for key: String in _bones:
		_rest[key] = (_bones[key] as Node3D).transform

func _arm(torso: Node3D, side: float) -> void:
	var suffix := "r" if side > 0 else "l"
	var shoulder := _joint(torso, "shoulder_" + suffix, Vector3(side * 0.64, 0.85, 0))
	var upper := _joint(shoulder, "upper_" + suffix, Vector3(side * 0.10, -0.12, 0))
	upper.rotation.z = side * 0.10
	var forearm := _joint(upper, "forearm_" + suffix, Vector3(side * 0.06, -0.50, 0))
	_plate(shoulder, Vector3(side * 0.06, 0.05, 0), [Vector2(side * -0.20, 0.15), Vector2(side * -0.15, 0.48), Vector2(side * 0.16, 0.63), Vector2(side * 0.44, 0.31), Vector2(side * 0.55, -0.03), Vector2(side * 0.24, -0.25), Vector2(side * -0.12, -0.16)], 0.66, STONE)
	_beam(shoulder, Vector3(side * 0.22, 0.61, 0.345), Vector3(side * 0.49, 0.12, 0.350), 0.049, BRASS)
	_beam(shoulder, Vector3(side * 0.49, 0.12, 0.350), Vector3(side * 0.22, -0.12, 0.350), 0.049, BRASS)
	_beam(shoulder, Vector3(side * -0.06, 0.105, 0.359), Vector3(side * 0.075, -0.095, 0.359), 0.025, CYAN)
	var axis := Basis.from_euler(Vector3(0, PI * 0.5, 0))
	_ring(upper, Vector3.ZERO, 0.205, 0.01, 0.34, JOINT, axis)
	_box(upper, Vector3(0, -0.25, 0.02), Vector3(0.36, 0.40, 0.39), STONE)
	_ring(forearm, Vector3.ZERO, 0.154, 0.01, 0.37, JOINT, axis)
	_plate(forearm, Vector3(0, -0.245, 0.02), [Vector2(-0.18, 0.225), Vector2(0.19, 0.225), Vector2(0.255, 0.045), Vector2(0.20, -0.235), Vector2(-0.19, -0.235), Vector2(-0.24, 0.02)], 0.46, STONE)
	_box(forearm, Vector3(0, -0.36, 0.025), Vector3(0.435, 0.085, 0.465), BRASS)
	_box(forearm, Vector3(0, -0.47, 0.015), Vector3(0.285, 0.155, 0.305), JOINT)
	_box(forearm, Vector3(0, -0.605, 0.035), Vector3(0.365, 0.25, 0.35), STONE)
	for finger: int in range(4):
		var x := (finger - 1.5) * 0.085
		_box(forearm, Vector3(x, -0.692, 0.205), Vector3(0.080, 0.145, 0.125), STONE)
		_box(forearm, Vector3(x, -0.775, 0.130), Vector3(0.079, 0.110, 0.135), STONE)
	_box(forearm, Vector3(-side * 0.215, -0.615, 0.14), Vector3(0.125, 0.225, 0.175), STONE)

func _leg(pelvis: Node3D, side: float) -> void:
	var suffix := "r" if side > 0 else "l"
	var thigh := _joint(pelvis, "thigh_" + suffix, Vector3(side * 0.30, -0.02, 0))
	var shin := _joint(thigh, "shin_" + suffix, Vector3(0, -0.50, 0))
	var foot := _joint(shin, "foot_" + suffix, Vector3(0, -0.54, 0))
	var axis := Basis.from_euler(Vector3(0, PI * 0.5, 0))
	_ring(thigh, Vector3.ZERO, 0.18, 0.01, 0.32, JOINT, axis)
	_box(thigh, Vector3(0, -0.255, 0.0), Vector3(0.34, 0.43, 0.36), JOINT)
	_plate(thigh, Vector3(0, -0.255, 0.085), [Vector2(-0.17, 0.235), Vector2(0.17, 0.235), Vector2(0.215, -0.10), Vector2(0.12, -0.245), Vector2(-0.15, -0.245), Vector2(-0.21, -0.065)], 0.39, STONE)
	_beam(thigh, Vector3(side * 0.145, -0.055, 0.295), Vector3(side * 0.18, -0.31, 0.295), 0.022, CYAN)
	_ring(shin, Vector3.ZERO, 0.153, 0.01, 0.36, JOINT, axis)
	_box(shin, Vector3(0, -0.035, 0.218), Vector3(0.325, 0.285, 0.19), STONE)
	_box(shin, Vector3(0, 0.09, 0.225), Vector3(0.325, 0.047, 0.18), BRASS)
	_plate(shin, Vector3(0, -0.305, 0.015), [Vector2(-0.19, 0.225), Vector2(0.19, 0.225), Vector2(0.24, -0.005), Vector2(0.16, -0.235), Vector2(-0.16, -0.235), Vector2(-0.235, -0.005)], 0.46, STONE)
	_beam(shin, Vector3(side * 0.207, -0.11, 0.19), Vector3(side * 0.183, -0.40, 0.235), 0.022, CYAN)
	_box(shin, Vector3(0, -0.455, 0.03), Vector3(0.385, 0.080, 0.44), BRASS)
	_box(foot, Vector3(0, -0.105, 0.06), Vector3(0.45, 0.21, 0.61), STONE)
	_box(foot, Vector3(0, 0.015, 0), Vector3(0.275, 0.17, 0.29), JOINT)
	for toe: int in range(3):
		_box(foot, Vector3((toe - 1) * 0.145, -0.13, 0.315), Vector3(0.135, 0.22, 0.235), STONE)
	_box(foot, Vector3(0, -0.075, -0.205), Vector3(0.36, 0.20, 0.20), STONE)

func _face(owner: Node3D, material: int, vertices: Array[Vector3], outward: Vector3, center: Vector3, basis := Basis.IDENTITY) -> void:
	var key := str(owner.get_instance_id()) + ":" + str(material)
	if not _batches.has(key):
		var surface := SurfaceTool.new()
		surface.begin(Mesh.PRIMITIVE_TRIANGLES)
		_batches[key] = {"tool": surface, "owner": owner, "material": material}
	var tool: SurfaceTool = _batches[key].tool
	var normal := (vertices[1] - vertices[0]).cross(vertices[2] - vertices[0]).normalized()
	var reverse := normal.dot(outward) < 0
	if reverse:
		normal = -normal
	var tone := 0.91 + float((_triangles * 13) % 11) * 0.009
	for i: int in range(1, vertices.size() - 1):
		# Godot uses clockwise front faces; winding is opposite the outward cross.
		for v: Vector3 in [vertices[0], vertices[i] if reverse else vertices[i + 1], vertices[i + 1] if reverse else vertices[i]]:
			tool.set_normal(basis * normal)
			tool.set_color(Color(tone, tone, tone, 1))
			tool.add_vertex(center + basis * v)
		_triangles += 1

func _box(owner: Node3D, center: Vector3, size: Vector3, material: int, basis := Basis.IDENTITY) -> void:
	var h := size * 0.5
	var bevel := minf(0.045, minf(h.x, minf(h.y, h.z)) * 0.35)
	# A chamfered octagonal prism, with inset front/back facets and bevel ring.
	var outline: Array[Vector2] = [Vector2(-h.x + bevel, -h.y), Vector2(h.x - bevel, -h.y), Vector2(h.x, -h.y + bevel), Vector2(h.x, h.y - bevel), Vector2(h.x - bevel, h.y), Vector2(-h.x + bevel, h.y), Vector2(-h.x, h.y - bevel), Vector2(-h.x, -h.y + bevel)]
	_prism(owner, center, outline, size.z, bevel, material, basis)

func _plate(owner: Node3D, center: Vector3, outline: Array[Vector2], depth: float, material: int) -> void:
	_prism(owner, center, outline, depth, 0.035, material)

func _prism(owner: Node3D, center: Vector3, outline: Array[Vector2], depth: float, bevel: float, material: int, basis := Basis.IDENTITY) -> void:
	var centroid := Vector2.ZERO
	for p: Vector2 in outline:
		centroid += p
	centroid /= outline.size()
	var h := depth * 0.5
	var b := minf(bevel, h * 0.6)
	for s: float in [-1.0, 1.0]:
		var front: Array[Vector3] = []
		for p: Vector2 in outline:
			var inset := p.move_toward(centroid, b)
			front.append(Vector3(inset.x, inset.y, s * h))
		_face(owner, material, front, Vector3(0, 0, s), center, basis)
	for i: int in range(outline.size()):
		var p := outline[i]
		var q := outline[(i + 1) % outline.size()]
		var radial := Vector3((p.x + q.x) * 0.5 - centroid.x, (p.y + q.y) * 0.5 - centroid.y, 0)
		_face(owner, material, [Vector3(p.x, p.y, -h + b), Vector3(q.x, q.y, -h + b), Vector3(q.x, q.y, h - b), Vector3(p.x, p.y, h - b)], radial, center, basis)
		for s: float in [-1.0, 1.0]:
			var pi := p.move_toward(centroid, b)
			var qi := q.move_toward(centroid, b)
			_face(owner, material, [Vector3(p.x, p.y, s * (h - b)), Vector3(q.x, q.y, s * (h - b)), Vector3(qi.x, qi.y, s * h), Vector3(pi.x, pi.y, s * h)], radial + Vector3(0, 0, s), center, basis)

func _beam(owner: Node3D, a: Vector3, b: Vector3, width: float, material: int) -> void:
	var y := (b - a).normalized()
	var x := y.cross(Vector3.BACK).normalized()
	_box(owner, (a + b) * 0.5, Vector3(width, a.distance_to(b), width * 0.65), material, Basis(x, y, x.cross(y)))

func _ring(owner: Node3D, center: Vector3, outer: float, inner: float, depth: float, material: int, basis := Basis.IDENTITY) -> void:
	var h := depth * 0.5
	for i: int in range(20):
		var a := Vector2(cos(TAU * i / 20.0), sin(TAU * i / 20.0))
		var b := Vector2(cos(TAU * (i + 1) / 20.0), sin(TAU * (i + 1) / 20.0))
		for s: float in [-1.0, 1.0]:
			_face(owner, material, [Vector3(a.x * outer, a.y * outer, s * h), Vector3(b.x * outer, b.y * outer, s * h), Vector3(b.x * inner, b.y * inner, s * h), Vector3(a.x * inner, a.y * inner, s * h)], Vector3(0, 0, s), center, basis)
		for r: float in [outer, inner]:
			_face(owner, material, [Vector3(a.x * r, a.y * r, -h), Vector3(b.x * r, b.y * r, -h), Vector3(b.x * r, b.y * r, h), Vector3(a.x * r, a.y * r, h)], Vector3(a.x + b.x, a.y + b.y, 0) * (1 if r == outer else -1), center, basis)

func play_action(action: String, timing: Dictionary = {}) -> void:
	_build()
	_action = "attack" if action.begins_with("basic_") or action == "counter_punch" else "hit" if action.begins_with("hit_") or action == "knockback" else "move" if action == "run" else action
	_action_start_ms = float(timing.get("event_time_ms", _clock * 1000.0))
	if _action == "move":
		_step_phase_anchor = 0.0
		_step_anchor_ms = _action_start_ms
	_elapsed = float(timing.get("elapsed_seconds", 0.0))
	_duration = maxf(0.05, float(timing.get("duration_ms", 1100.0 if _action == "attack" else 450.0 if _action == "hit" else 1650.0 if action == "death" else 1000.0)) / 1000.0)
	if timing.get("seek_to_end", false):
		_elapsed = _duration
	_pose()

func set_locomotion_speed(speed_cm_s: float, time_ms: float) -> void:
	# Accumulate elapsed phase before changing cadence, avoiding a foot-pop
	# when consecutive authoritative segments have different speeds.
	_step_phase_anchor += maxf(0.0, time_ms - _step_anchor_ms) * 0.001 * _step_rate
	_step_anchor_ms = time_ms
	_step_rate = clampf(speed_cm_s / 160.0, 0.35, 1.5)

func advance_replay_animation_to(time_ms: float) -> void:
	_replay_driven = true
	_clock = maxf(0.0, time_ms / 1000.0)
	_elapsed = maxf(0.0, (time_ms - _action_start_ms) / 1000.0)
	_pose()

func set_presentation_paused(value: bool) -> void:
	_paused = value

func set_presentation_time(seconds: float, elapsed: float = -1.0) -> void:
	_clock = seconds
	if elapsed >= 0:
		_elapsed = elapsed
	_pose()

func reset_for_replay_seek() -> void:
	_clock = 0
	_elapsed = 0
	_action = "idle"
	_pose()

func set_preview_pose() -> void:
	_build()
	_paused = true
	reset_for_replay_seek()

func _pose() -> void:
	if not _built:
		return
	for key: String in _rest:
		(_bones[key] as Node3D).transform = _rest[key]
	var torso: Node3D = _bones.torso
	var rig: Node3D = _bones.rig
	var pulse := sin(_clock * 1.45)
	torso.rotation.x = pulse * 0.006
	torso.position.y += pulse * 0.006
	_materials[CYAN].emission_energy_multiplier = 1.5 + pulse * 0.1
	var t := clampf(_elapsed / _duration, 0, 1)
	match _action:
		"move":
			var phase := (_step_phase_anchor + maxf(0.0, _clock * 1000.0 - _step_anchor_ms) * 0.001 * _step_rate) * TAU
			rig.position.y = absf(sin(phase)) * 0.02
			for side: float in [-1.0, 1.0]:
				var suffix := "r" if side > 0 else "l"
				var swing := sin(phase + (PI if side < 0 else 0.0))
				_bones["thigh_" + suffix].rotation.x = swing * 0.24
				_bones["shin_" + suffix].rotation.x = -maxf(0, -swing) * 0.33
				_bones["upper_" + suffix].rotation.x = -swing * 0.20
		"attack", "cast", "skill", "special":
			var charge := smoothstep(0.0, 0.27, t)
			var strike := smoothstep(0.27, 0.45, t)
			var weight := 1.0 - smoothstep(0.58, 1.0, t)
			_bones.upper_r.rotation.x = lerpf(-0.42 * charge, -1.48, strike) * weight
			_bones.forearm_r.rotation.x = lerpf(-0.85 * charge, 0.08, strike) * weight
			_bones.upper_l.rotation.x = -0.32 * charge * weight
			torso.rotation.y = lerpf(-0.17 * charge, 0.19, strike) * weight
		"hit", "stun", "block":
			torso.rotation.x = -sin(t * PI) * 0.13
			torso.rotation.z = sin(t * PI) * 0.045
		"death":
			var collapse := smoothstep(0.12, 0.9, t)
			rig.rotation.x = -1.36 * collapse
			rig.position.y = 0.28 * collapse
			rig.position.z = -0.15 * collapse
			_materials[CYAN].emission_energy_multiplier = lerpf(1.5, 0.16, collapse)

func get_presentation_bounds() -> AABB:
	return AABB(Vector3(-1.27, 0, -0.46), Vector3(2.54, 3.2, 1.13))

func get_presentation_label_height_m() -> float:
	return 3.54

func get_projectile_origin_world() -> Vector3:
	return _origin.global_position

func get_presentation_status() -> Dictionary:
	return {"visual_key": VISUAL_KEY, "model_path": "procedural_vault_warden_v1", "fallback": false, "diagnostic": "MODEL_AVAILABLE", "current_action": _action, "triangle_count": _triangles, "mesh_count": _meshes, "material_count": _materials.size(), "texture_count": 0, "height_m": 3.2, "model_forward": "+Z", "ground_offset_m": 0.0, "effective_scale": 1.0, "aabb": get_presentation_bounds()}
