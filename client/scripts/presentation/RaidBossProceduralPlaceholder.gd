extends Node3D

## Dedicated safe fallback for an unresolved Raid boss visual.  It is never a
## player Hero model and has no influence on replay authority.

var _body: MeshInstance3D
var _aabb := AABB(Vector3(-0.9, 0.0, -0.9), Vector3(1.8, 2.8, 1.8))


func _ready() -> void:
	if _body != null:
		return
	_body = MeshInstance3D.new()
	_body.name = "RaidBossPlaceholderMesh"
	var mesh := CapsuleMesh.new()
	mesh.radius = 0.72
	mesh.height = 2.65
	_body.mesh = mesh
	_body.position.y = 1.325
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.34, 0.12, 0.42, 1.0)
	material.metallic = 0.32
	material.roughness = 0.48
	_body.material_override = material
	add_child(_body)


func configure_from_snapshot(_snapshot: Dictionary) -> void:
	pass


func play_action(_logical_action: String, _timing: Dictionary = {}) -> void:
	pass


func get_presentation_bounds() -> AABB:
	return _aabb


func get_presentation_status() -> Dictionary:
	return {
		"model_path": "procedural_raid_boss_placeholder",
		"fallback": true,
		"diagnostic": "RAID_BOSS_VISUAL_FALLBACK",
		"aabb": _aabb,
		"ground_offset_m": 0.0,
		"effective_scale": 1.0,
	}


func get_projectile_origin_world() -> Vector3:
	return global_position + Vector3(0.0, 1.75, 0.0)


func get_presentation_label_height_m() -> float:
	return 3.15
