@tool
extends Node3D

const ArenaMarkerShape := preload("res://scripts/arena_authoring/ArenaMarkerShape.gd")

@export var zone_id: String = ""
@export_enum("A", "B") var team: String = "A"
@export_enum("rect") var shape: String = "rect"
@export var tags: Array[String] = ["spawn"]
@export var size_cm: Vector2i = Vector2i(250, 600)
@export var facing_deg: int = 90
@export var slot_order: String = "center_out"
@export var metadata: Dictionary = {}


func get_arena_marker_kind() -> String:
	return "spawn_zone"


func to_arena_json(root: Node) -> Dictionary:
	var marker_id: String = zone_id.strip_edges()
	if marker_id == "":
		push_warning("[ArenaSpawnZone] Missing zone_id node=%s" % str(name))
		return {}
	var shape_data: Dictionary = ArenaMarkerShape.base_shape(self, root, marker_id, shape, _tags_with_team(), metadata)
	shape_data["team"] = team
	shape_data["facing_deg"] = clamp(facing_deg, 0, 359)
	shape_data["slot_order"] = slot_order
	return shape_data


func _tags_with_team() -> Array[String]:
	var output: Array[String] = tags.duplicate()
	output.append("team_%s" % team.to_lower())
	return output
