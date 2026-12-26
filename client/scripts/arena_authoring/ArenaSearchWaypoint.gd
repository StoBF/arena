@tool
extends Node3D

const ArenaMarkerShape := preload("res://scripts/arena_authoring/ArenaMarkerShape.gd")

@export var waypoint_id: String = ""
@export var tags: Array[String] = ["search"]
@export_enum("any", "A", "B") var team_preference: String = "any"
@export var priority: int = 0
@export var radius_cm: int = 150
@export var metadata: Dictionary = {}


func get_arena_marker_kind() -> String:
	return "search_waypoint"


func to_arena_json(root: Node) -> Dictionary:
	var marker_id: String = waypoint_id.strip_edges()
	if marker_id == "":
		push_warning("[ArenaSearchWaypoint] Missing waypoint_id node=%s" % str(name))
		return {}
	var data: Dictionary = ArenaMarkerShape.base_shape(self, root, marker_id, "circle", tags, metadata)
	data["priority"] = priority
	data["radius_cm"] = max(1, radius_cm)
	if team_preference.strip_edges().to_lower() != "any":
		data["team_preference"] = team_preference
	return data
