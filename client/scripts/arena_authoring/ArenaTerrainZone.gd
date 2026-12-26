@tool
extends Node3D

const ArenaMarkerShape := preload("res://scripts/arena_authoring/ArenaMarkerShape.gd")

@export var zone_id: String = ""
@export_enum("terrain", "water", "hazard", "elevation", "cover") var zone_type: String = "terrain"
@export_enum("rect", "circle", "polygon", "segment") var shape: String = "rect"
@export var tags: Array[String] = ["terrain.ground"]
@export var size_cm: Vector2i = Vector2i(100, 100)
@export var radius_cm: int = 50
@export var thickness_cm: int = 20
@export var polygon_points_cm: Array[Vector2i] = []
@export var movement_cost_multiplier: float = 1.0
@export var cover_type: String = "light"
@export var elevation_cm: int = 0
@export var depth_cm: int = 25
@export var hazard_type: String = "fire"
@export var tick_interval: int = 5
@export var damage: int = 0
@export var damage_type: String = "environment"
@export var starts_on_enter: bool = false
@export var first_tick_delay: int = 5
@export var metadata: Dictionary = {}


func get_arena_marker_kind() -> String:
	return "terrain_zone"


func to_arena_json(root: Node) -> Dictionary:
	var marker_id: String = zone_id.strip_edges()
	if marker_id == "":
		push_warning("[ArenaTerrainZone] Missing zone_id node=%s" % str(name))
		return {}
	var data: Dictionary = ArenaMarkerShape.base_shape(self, root, marker_id, shape, tags, metadata)
	data["_zone_type"] = zone_type
	match zone_type:
		"cover":
			data["cover_type"] = cover_type
		"elevation":
			data["elevation_cm"] = elevation_cm
		"water":
			data["depth_cm"] = max(0, depth_cm)
			data["movement_cost_multiplier"] = max(0.01, movement_cost_multiplier)
		"hazard":
			data["hazard_type"] = hazard_type
			data["tick_interval"] = max(1, tick_interval)
			data["damage"] = max(0, damage)
			data["damage_type"] = damage_type
			data["starts_on_enter"] = starts_on_enter
			data["first_tick_delay"] = max(0, first_tick_delay)
		_:
			data["movement_cost_multiplier"] = max(0.01, movement_cost_multiplier)
	return data
