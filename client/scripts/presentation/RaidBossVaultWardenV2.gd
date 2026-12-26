extends "res://scripts/presentation/RaidBossVaultWarden.gd"
## Presentation-only, in-place poses for an explicitly selected v2 visual.
## Impact timing comes from the caller's authoritative timeline, never damage.

const V2_VISUAL_KEY := "raid_boss.vault_warden_v2"
const WardenText := preload("res://scripts/arena/VaultWardenKitText.gd")
var _impact_fraction := 0.5
var _warden_phase := 0
var _exposure_start_ms := -1.0
var _exposure_end_ms := -1.0
var _phase_start_ms := -1.0
var _reaction_start_ms := -10000.0
var _ring_segments: Array[Node3D] = []
var _cracks: Array[Node3D] = []
var _core_material: StandardMaterial3D
var _effects_ready := false
var _impact_pulse: MeshInstance3D
var _fist_trails: Array[MeshInstance3D] = []
var _dust: Array[MeshInstance3D] = []
var _plate_glint: MeshInstance3D
var _effect_meshes: Array[MeshInstance3D] = []
var _pulse_material: StandardMaterial3D
var _dust_material: StandardMaterial3D
var _glint_material: StandardMaterial3D
var _plate_glint_ms := -10000.0
var _telegraph_sector: MeshInstance3D
var _telegraph_circle: MeshInstance3D
var _telegraph_action := ""
var _telegraph_start_ms := -1.0
var _telegraph_impact_ms := -1.0
var _telegraph_material: StandardMaterial3D
var _core_status_label: Label3D


func _ready() -> void:
	super._ready()
	_build_v2_details()


func _build_v2_details() -> void:
	if not _ring_segments.is_empty():
		return
	var torso: Node3D = _bones.torso
	_core_material = StandardMaterial3D.new()
	_core_material.albedo_color = Color("37dcd0")
	_core_material.emission_enabled = true
	_core_material.emission = Color("37dcd0")
	_core_material.emission_energy_multiplier = 1.0
	_core_material.metallic = 0.55
	for i: int in range(4):
		var pivot := Node3D.new()
		pivot.position = Vector3(0, 0.43, 0.61)
		pivot.rotation.z = i * PI * 0.5
		torso.add_child(pivot)
		var mesh := MeshInstance3D.new()
		var box := BoxMesh.new()
		box.size = Vector3(0.08, 0.14, 0.045)
		mesh.mesh = box
		mesh.position.y = 0.215
		mesh.material_override = _materials[BRASS]
		pivot.add_child(mesh)
		_ring_segments.append(pivot)
	for i: int in range(4):
		var crack := MeshInstance3D.new()
		var bar := BoxMesh.new()
		bar.size = Vector3(0.018, 0.19 if i < 2 else 0.26, 0.012)
		crack.mesh = bar
		crack.material_override = _core_material
		crack.position = Vector3((-0.36 if i % 2 == 0 else 0.36), 0.37 + (0.23 if i >= 2 else 0.0), 0.355)
		crack.rotation.z = (0.38 if i % 2 == 0 else -0.38)
		crack.visible = false
		torso.add_child(crack)
		_cracks.append(crack)
	_core_status_label = Label3D.new()
	_core_status_label.name = "CoreExposedStatus"
	_core_status_label.position = Vector3(0, 3.55, 0)
	_core_status_label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	_core_status_label.font_size = 30
	_core_status_label.pixel_size = 0.006
	_core_status_label.outline_size = 8
	_core_status_label.outline_modulate = Color(0.03, 0.06, 0.08, 0.95)
	_core_status_label.modulate = Color(0.55, 1.0, 0.96, 1.0)
	_core_status_label.visible = false
	add_child(_core_status_label)
	_build_effects()


func _effect_material(color: Color, emission: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.emission_enabled = emission > 0.0
	material.emission = color
	material.emission_energy_multiplier = emission
	return material


func _effect(parent: Node3D, mesh: Mesh, material: StandardMaterial3D) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.mesh = mesh
	instance.material_override = material
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	instance.visible = false
	parent.add_child(instance)
	_effect_meshes.append(instance)
	return instance


func _build_effects() -> void:
	if _effects_ready:
		return
	_effects_ready = true
	_pulse_material = _effect_material(Color(0.15, 0.95, 0.90, 0.55), 1.2)
	_dust_material = _effect_material(Color(0.56, 0.55, 0.48, 0.38), 0.0)
	_glint_material = _effect_material(Color(0.72, 1.0, 0.94, 0.85), 1.5)
	var ring := TorusMesh.new()
	ring.inner_radius = 0.42
	ring.outer_radius = 0.50
	ring.rings = 16
	ring.ring_segments = 6
	_impact_pulse = _effect(self, ring, _pulse_material)
	_impact_pulse.position.y = 0.035
	var trail_mesh := BoxMesh.new()
	trail_mesh.size = Vector3(0.06, 0.06, 0.36)
	for suffix: String in ["l", "r"]:
		var trail := _effect(_bones["forearm_" + suffix], trail_mesh, _pulse_material)
		trail.position = Vector3(0, -0.66, -0.08)
		_fist_trails.append(trail)
	var dust_mesh := SphereMesh.new()
	dust_mesh.radius = 0.10
	dust_mesh.height = 0.20
	dust_mesh.radial_segments = 8
	dust_mesh.rings = 4
	for i: int in range(4):
		var puff := _effect(self, dust_mesh, _dust_material)
		puff.position = Vector3(-0.58 if i % 2 == 0 else 0.58, 0.08, -0.28 if i < 2 else 0.28)
		_dust.append(puff)
	var spark_mesh := SphereMesh.new()
	spark_mesh.radius = 0.07
	spark_mesh.height = 0.14
	spark_mesh.radial_segments = 8
	spark_mesh.rings = 4
	_plate_glint = _effect(_bones.torso, spark_mesh, _glint_material)
	_plate_glint.position = Vector3(0.31, 0.46, 0.61)
	_telegraph_material = _effect_material(Color(0.04, 0.72, 0.68, 0.48), 0.55)
	_telegraph_material.cull_mode = BaseMaterial3D.CULL_DISABLED
	_telegraph_sector = _effect(self, _sector_mesh(TAU / 3.0, 32), _telegraph_material)
	_telegraph_circle = _effect(self, _sector_mesh(TAU, 64), _telegraph_material)
	_telegraph_sector.top_level = true
	_telegraph_circle.top_level = true


func _sector_mesh(arc: float, segments: int) -> ArrayMesh:
	# Unit-radius XZ fan, authored once per model. +Z is forward; scale is R.
	var surface := SurfaceTool.new()
	surface.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i: int in range(segments):
		var a := -arc * 0.5 + arc * float(i) / float(segments)
		var b := -arc * 0.5 + arc * float(i + 1) / float(segments)
		for vertex: Vector3 in [Vector3.ZERO, Vector3(sin(a), 0.0, cos(a)), Vector3(sin(b), 0.0, cos(b))]:
			surface.set_normal(Vector3.UP)
			surface.add_vertex(vertex)
	return surface.commit()


func play_action(action: String, timing: Dictionary = {}) -> void:
	# Only explicitly selected v2 events use these names. The base model and
	# historical replay retain their existing mapping and fixed attack pose.
	super.play_action("stun" if action == "stun_idle" else action, timing)
	var start_ms := float(timing.get("event_time_ms", _action_start_ms))
	var impact_ms := float(timing.get("impact_time_ms", start_ms + _duration * 500.0))
	_impact_fraction = clampf((impact_ms - start_ms) / (_duration * 1000.0), 0.01, 0.99)
	_pose()


func set_warden_state(phase: int, exposure_start_ms: float, exposure_end_ms: float, transition_start_ms: float = -1.0) -> void:
	_warden_phase = clampi(phase, 0, 2)
	_exposure_start_ms = exposure_start_ms
	_exposure_end_ms = maxf(exposure_start_ms, exposure_end_ms)
	_phase_start_ms = transition_start_ms
	_pose()


func set_warden_phase(phase: int, transition_start_ms: float) -> void:
	_warden_phase = clampi(phase, 0, 2)
	_phase_start_ms = transition_start_ms
	_pose()


func set_warden_exposure(start_ms: float, end_ms: float) -> void:
	_exposure_start_ms = start_ms
	_exposure_end_ms = maxf(start_ms, end_ms)
	_pose()


func set_warden_telegraph(action: String, origin_world: Vector3, facing_deg: float, radius_m: float, start_ms: float, impact_ms: float) -> void:
	if action not in ["warden_sweep", "warden_slam"] or radius_m <= 0.0 or impact_ms <= start_ms:
		return
	_telegraph_action = action
	_telegraph_start_ms = start_ms
	_telegraph_impact_ms = impact_ms
	var mesh := _telegraph_sector if action == "warden_sweep" else _telegraph_circle
	mesh.global_position = origin_world + Vector3(0, 0.025, 0)
	mesh.rotation.y = deg_to_rad(90.0 - facing_deg)
	mesh.scale = Vector3(radius_m, 1.0, radius_m)
	_pose()


func show_warden_hit(time_ms: float) -> void:
	_reaction_start_ms = time_ms
	_pose()


func show_warden_plate_glint(time_ms: float) -> void:
	# Presentation cue only; no confirmed server mitigation-event mapping yet.
	_plate_glint_ms = time_ms
	_pose()


func reset_for_replay_seek() -> void:
	_warden_phase = 0
	_exposure_start_ms = -1.0
	_exposure_end_ms = -1.0
	_phase_start_ms = -1.0
	_reaction_start_ms = -10000.0
	_plate_glint_ms = -10000.0
	_telegraph_action = ""
	_telegraph_start_ms = -1.0
	_telegraph_impact_ms = -1.0
	super.reset_for_replay_seek()


func _pose() -> void:
	super._pose()
	if not _built:
		return
	_build_v2_details()
	var t := clampf(_elapsed / _duration, 0.0, 1.0)
	var impact := _impact_fraction
	var wind := smoothstep(0.0, impact * 0.72, t)
	var strike := smoothstep(impact * 0.72, impact, t)
	var settle := 1.0 - smoothstep(impact, 1.0, t)
	var torso: Node3D = _bones.torso
	var rig: Node3D = _bones.rig
	match _action:
		"stun":
			# A held interruption pose; server control expiry releases it.
			torso.rotation.x = -0.16 + sin(_clock * 2.0) * 0.015
			_bones.upper_l.rotation.x = 0.12
			_bones.upper_r.rotation.x = 0.12
		"warden_punch_left", "warden_punch_right":
			var side := -1.0 if _action.ends_with("left") else 1.0
			var suffix := "l" if side < 0.0 else "r"
			_bones["upper_" + suffix].rotation.x = lerpf(0.35 * wind, -1.48, strike) * settle
			_bones["forearm_" + suffix].rotation.x = lerpf(-1.05 * wind, -0.06, strike) * settle
			torso.rotation.y = side * lerpf(-0.19 * wind, 0.28, strike) * settle
		"warden_uppercut":
			rig.position.y -= 0.15 * wind * (1.0 - strike) * settle
			_bones.upper_r.rotation.x = lerpf(0.48 * wind, -2.35, strike) * settle
			_bones.forearm_r.rotation.x = lerpf(-1.35 * wind, -0.44, strike) * settle
			_bones.upper_l.rotation.x = -0.30 * wind * settle
			_bones.thigh_l.rotation.x = 0.22 * wind * settle
			torso.rotation.y = lerpf(-0.23 * wind, 0.30, strike) * settle
		"warden_sweep":
			_bones.upper_r.rotation.x = -1.12 * wind * settle
			_bones.upper_r.rotation.z = lerpf(-0.9 * wind, 1.10, strike) * settle
			_bones.forearm_r.rotation.x = -0.85 * wind * settle
			torso.rotation.y = lerpf(-0.52 * wind, 0.62, strike) * settle
			_bones.thigh_l.rotation.x = 0.12 * wind * settle
		"warden_slam":
			var raised := lerpf(PI * wind, -1.20, strike)
			for suffix: String in ["l", "r"]:
				_bones["upper_" + suffix].rotation.x = raised * settle
				_bones["forearm_" + suffix].rotation.x = lerpf(-0.30 * wind, 0.0, strike) * settle
				_bones["foot_" + suffix].position.y += 0.488 * strike * settle
			rig.position.y -= 0.488 * strike * settle
			torso.rotation.x = 1.35 * strike * settle
			_bones.thigh_l.rotation.x = 0.23 * wind * settle
			_bones.thigh_r.rotation.x = 0.23 * wind * settle
	var now_ms := _clock * 1000.0
	var exposed := _action != "death" and _exposure_start_ms >= 0.0 and now_ms >= _exposure_start_ms and now_ms < _exposure_end_ms
	_core_status_label.visible = exposed
	if exposed:
		var localized := WardenText.text("core_exposed_status")
		if _core_status_label.text != localized:
			_core_status_label.text = localized
	for i: int in range(_ring_segments.size()):
		_ring_segments[i].rotation.z = i * PI * 0.5 + (0.34 if exposed else 0.0)
	for i: int in range(_cracks.size()):
		_cracks[i].visible = _warden_phase > 0 and (i < 2 or _warden_phase > 1)
	var transition := 0.0
	if _phase_start_ms >= 0.0:
		transition = sin(clampf((now_ms - _phase_start_ms) / 500.0, 0.0, 1.0) * PI)
	torso.rotation.z += transition * 0.06
	var recoil := 1.0 - clampf((now_ms - _reaction_start_ms) / 250.0, 0.0, 1.0)
	if now_ms >= _reaction_start_ms:
		torso.rotation.x -= sin(recoil * PI) * 0.09
	_materials[CYAN].emission_energy_multiplier = (2.8 if exposed else 1.5 + _warden_phase * 0.30) + transition * 0.3
	_core_material.emission_energy_multiplier = 1.0 + _warden_phase * 0.6 + (0.8 if exposed else 0.0)
	if _action == "death":
		var power := 1.0 - smoothstep(0.12, 0.9, t)
		_materials[CYAN].emission_energy_multiplier = lerpf(0.16, _materials[CYAN].emission_energy_multiplier, power)
		_core_material.emission_energy_multiplier *= power
	_pose_effects(now_ms)


func _pose_effects(now_ms: float) -> void:
	var in_windup := now_ms >= _telegraph_start_ms and now_ms < _telegraph_impact_ms
	_telegraph_sector.visible = in_windup and _action == "warden_sweep" and _telegraph_action == _action
	_telegraph_circle.visible = in_windup and _action == "warden_slam" and _telegraph_action == _action
	var punch := _action in ["warden_punch_left", "warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam"]
	var impact_ms := _action_start_ms + _duration * 1000.0 * _impact_fraction
	var from_impact := now_ms - impact_ms
	var trail_visible := punch and from_impact >= -100.0 and from_impact < 120.0
	_fist_trails[0].visible = trail_visible and _action in ["warden_punch_left", "warden_slam"]
	_fist_trails[1].visible = trail_visible and _action in ["warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam"]
	var slam_pulse := _action == "warden_slam" and from_impact >= 0.0 and from_impact < 450.0
	_impact_pulse.visible = slam_pulse
	if slam_pulse:
		var progress := from_impact / 450.0
		# Decorative pulse only: no radius is inferred for combat telegraphs.
		var radius := lerpf(1.2, 4.0, progress)
		_impact_pulse.scale = Vector3(radius, 0.12, radius)
		_pulse_material.albedo_color.a = 0.55 * (1.0 - progress)
	else:
		_pulse_material.albedo_color.a = 0.55
	var dust_visible := _action == "warden_slam" and from_impact >= 0.0 and from_impact < 350.0
	for puff: MeshInstance3D in _dust:
		puff.visible = dust_visible
		if dust_visible:
			var size := lerpf(0.55, 1.3, from_impact / 350.0)
			puff.scale = Vector3(size, size * 0.65, size)
	_dust_material.albedo_color.a = 0.38 * (1.0 - clampf(from_impact / 350.0, 0.0, 1.0)) if dust_visible else 0.38
	var glint_age := now_ms - _plate_glint_ms
	_plate_glint.visible = glint_age >= 0.0 and glint_age < 220.0 and _action != "death"
	if _plate_glint.visible:
		_glint_material.albedo_color.a = 0.85 * (1.0 - glint_age / 220.0)




func get_presentation_status() -> Dictionary:
	var status: Dictionary = super.get_presentation_status()
	status.visual_key = V2_VISUAL_KEY
	status.model_path = "procedural_vault_warden_v2"
	status.warden_phase = _warden_phase
	status.impact_fraction = _impact_fraction
	status.mesh_count = int(status.mesh_count) + _ring_segments.size() + _cracks.size() + _effect_meshes.size()
	var effect_triangles := 0
	for effect: MeshInstance3D in _effect_meshes:
		effect_triangles += int(effect.mesh.get_faces().size() / 3)
	status.triangle_count = int(status.triangle_count) + 12 * (_ring_segments.size() + _cracks.size()) + effect_triangles
	status.material_count = int(status.material_count) + (5 if _effects_ready else 0)
	status.preallocated_effect_mesh_count = _effect_meshes.size() - (2 if _effects_ready else 0)
	status.preallocated_telegraph_mesh_count = 2 if _effects_ready else 0
	status.status_label_node_count = 1 if _core_status_label != null else 0
	return status
