@tool
extends Node3D

const ArenaMarkerShape := preload("res://scripts/arena_authoring/ArenaMarkerShape.gd")

@export var obstacle_id: String = ""
@export_enum("rect", "circle", "polygon", "segment") var shape: String = "rect"
@export var tags: Array[String] = ["blocking", "vision_blocking"]
@export var size_cm: Vector2i = Vector2i(100, 100)
@export var radius_cm: int = 50
@export var thickness_cm: int = 20
@export var polygon_points_cm: Array[Vector2i] = []
@export var metadata: Dictionary = {}
@export var debug_draw: bool = true


func get_arena_marker_kind() -> String:
	return "obstacle"


func get_obstacle_authoring_info() -> Dictionary:
	return {
		"obstacle_id": obstacle_id.strip_edges(),
		"shape": shape,
		"tags": tags.duplicate(),
		"metadata": metadata.duplicate(true),
		"node_path": str(get_path()) if is_inside_tree() else str(name),
	}


func to_arena_json(root: Node) -> Dictionary:
	var marker_id: String = obstacle_id.strip_edges()
	if marker_id == "":
		push_warning("[ArenaGameplayObstacle] Missing obstacle_id node=%s" % str(name))
		return {}
	return ArenaMarkerShape.base_shape(self, root, marker_id, shape, tags, metadata)
