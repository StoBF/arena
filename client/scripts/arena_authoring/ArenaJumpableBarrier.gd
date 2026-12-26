@tool
extends Node3D

const ArenaMarkerShape := preload("res://scripts/arena_authoring/ArenaMarkerShape.gd")

@export var barrier_id: String = ""
@export_enum("segment", "rect") var shape: String = "segment"
@export var tags: Array[String] = ["barrier.jumpable", "low_wall"]
@export var size_cm: Vector2i = Vector2i(640, 60)
@export var thickness_cm: int = 60
@export var required_agility: int = 1
@export var required_stamina: int = 5
@export var metadata: Dictionary = {}


func get_arena_marker_kind() -> String:
	return "jumpable_barrier"


func to_arena_json(root: Node) -> Dictionary:
	var marker_id: String = barrier_id.strip_edges()
	if marker_id == "":
		push_warning("[ArenaJumpableBarrier] Missing barrier_id node=%s" % str(name))
		return {}
	var data: Dictionary = ArenaMarkerShape.base_shape(self, root, marker_id, shape, tags, metadata)
	data["difficulty"] = max(1, required_agility)
	data["stamina_cost"] = max(0, required_stamina)
	return data
