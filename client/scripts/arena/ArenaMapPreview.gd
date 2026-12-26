extends Control
## Small navigation preview from the same canonical geometry used by replay.
var arena_id := ""
var definition: Dictionary = {}
func configure(id: String) -> void:
	arena_id = id
	var result: Dictionary = preload("res://scripts/combat_replay/CombatArenaRegistry.gd").new().load_local_arena_definition(id)
	definition = result.get("definition", {}) if bool(result.get("ok", false)) else {}
	queue_redraw()
func _draw() -> void:
	if definition.is_empty():
		return
	var b: Dictionary = definition.bounds
	var w := float(b.max_x - b.min_x)
	var h := float(b.max_z - b.min_z)
	var factor := minf((size.x - 8.0) / w, (size.y - 8.0) / h)
	var origin := (size - Vector2(w, h) * factor) * 0.5
	var map_rect := Rect2(origin, Vector2(w, h) * factor)
	draw_rect(map_rect, Color(0.07, 0.11, 0.14, 0.95), true)
	draw_rect(map_rect, Color(0.20, 0.68, 0.72, 0.85), false, 1.0)
	for obstacle: Dictionary in definition.obstacles:
		if str(obstacle.shape) != "rect": continue
		var p := origin + Vector2(float(obstacle.min_x - b.min_x), float(obstacle.min_z - b.min_z)) * factor
		var s := Vector2(float(obstacle.max_x - obstacle.min_x), float(obstacle.max_z - obstacle.min_z)) * factor
		draw_rect(Rect2(p, s), Color(0.58, 0.64, 0.65, 1.0), true)
	for spawn: Dictionary in definition.spawn_zones:
		var x := (float(spawn.min_x + spawn.max_x) * 0.5 - float(b.min_x)) * factor
		var z := (float(spawn.min_z + spawn.max_z) * 0.5 - float(b.min_z)) * factor
		draw_circle(origin + Vector2(x, z), 2.5, Color(0.2, 0.95, 1.0) if str(spawn.team).to_upper() == "A" else Color(1.0, 0.58, 0.22))
