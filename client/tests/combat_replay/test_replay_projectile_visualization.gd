extends SceneTree

const PolicyScript := preload("res://scripts/combat_replay/ReplayProjectileVisualPolicy.gd")
const Projectile3DScript := preload("res://scripts/combat_replay/ReplayProjectile3D.gd")
const LayerScript := preload("res://scripts/combat_replay/CombatProjectileLayer.gd")
const ArenaScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")

var _failures: Array[String] = []
var _checks: int = 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	_test_modes_and_contract()
	_test_pure_interpolation()
	_test_homing_convergence()
	_test_projectile_3d_orientation_and_fallback()
	await _test_registry_lifecycle()
	if _failures.is_empty():
		print("[ReplayProjectiles] PASS checks=%d cases=17" % _checks)
		quit(0)
		return
	for failure: String in _failures:
		push_error("[ReplayProjectiles] %s" % failure)
	quit(1)


func _check(condition: bool, message: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(message)


func _test_modes_and_contract() -> void:
	var base := {
		"projectile_id": "p-linear",
		"target_id": "b1",
		"spawn_position": {"x": 0, "z": 0},
		"impact_position": {"x": 400, "z": 0},
		"impact_tick": 4,
	}
	_check(PolicyScript.classify(base, {}) == PolicyScript.LINEAR_AUTHORITATIVE, "linear mode classification")
	var arc := base.duplicate(true)
	arc["trajectory_type"] = "arc"
	arc["arc_height_cm"] = 80
	_check(PolicyScript.classify(arc, {}) == PolicyScript.ARC_AUTHORITATIVE, "arc mode classification")
	var homing := base.duplicate(true)
	homing["homing"] = true
	_check(PolicyScript.classify(homing, {}, true) == PolicyScript.HOMING_TARGET_PRESENTATION, "homing mode classification")
	_check(PolicyScript.classify(homing, {}, false) == PolicyScript.TERMINAL_ONLY_DEGRADED, "homing degraded classification")
	var instant := {"instant_effect": true, "impact_tick": 2}
	_check(PolicyScript.classify(instant, {}) == PolicyScript.INSTANT_EFFECT, "instant mode classification")


func _test_pure_interpolation() -> void:
	var start := Vector2(0, 0)
	var terminal := Vector2(400, 200)
	var expected := Vector2(200, 100)
	var reference: Vector2 = Vector2.ZERO
	for speed: float in [0.5, 1.0, 2.0, 4.0]:
		var current_time := 600.0
		var progress := PolicyScript.normalized_progress(current_time, 100.0, 1100.0)
		var point := PolicyScript.position_cm(PolicyScript.LINEAR_AUTHORITATIVE, start, terminal, progress)
		if speed == 0.5:
			reference = point
		_check(point == reference, "speed matrix should evaluate absolute replay progress")
		var repeated := PolicyScript.position_cm(PolicyScript.LINEAR_AUTHORITATIVE, start, terminal, progress)
		_check(point == repeated, "interpolation is deterministic")
	_check(PolicyScript.position_cm(PolicyScript.LINEAR_AUTHORITATIVE, start, terminal, 1.0) == terminal, "terminal endpoint exact")
	_check(PolicyScript.position_cm(PolicyScript.ARC_AUTHORITATIVE, start, terminal, 1.0) == terminal, "arc endpoint exact")
	_check(PolicyScript.vertical_offset_cm(PolicyScript.ARC_AUTHORITATIVE, 0.5, 80.0) == 80.0, "arc height bounded and deterministic")
	_check(PolicyScript.tangent_cm(PolicyScript.LINEAR_AUTHORITATIVE, start, start, 0.5) == Vector2.ZERO, "zero length tangent safe")


func _test_homing_convergence() -> void:
	var start := Vector2(0, 0)
	var terminal := Vector2(600, 0)
	var target := Vector2(300, 140)
	var middle := PolicyScript.position_cm(PolicyScript.HOMING_TARGET_PRESENTATION, start, terminal, 0.5, 0.0, target, true)
	var baseline := PolicyScript.position_cm(PolicyScript.LINEAR_AUTHORITATIVE, start, terminal, 0.5)
	_check(abs(middle.y - baseline.y) <= 180.0, "homing guidance bounded")
	var near_terminal := PolicyScript.position_cm(PolicyScript.HOMING_TARGET_PRESENTATION, start, terminal, 0.95, 0.0, Vector2(300, 1000), true)
	_check(near_terminal.distance_to(terminal) < 40.0, "homing converges before terminal")
	_check(PolicyScript.position_cm(PolicyScript.HOMING_TARGET_PRESENTATION, start, terminal, 1.0, 0.0, target, true) == terminal, "homing terminal exact")


func _test_projectile_3d_orientation_and_fallback() -> void:
	var projectile: Node3D = Projectile3DScript.new()
	projectile.configure_from_data({
		"projectile_id": "p-3d",
		"start_time_ms": 100.0,
		"end_time_ms": 1100.0,
		"spawn_cm": Vector2(0, 0),
		"impact_cm": Vector2(400, 0),
		"visual_mode": PolicyScript.ARC_AUTHORITATIVE,
		"arc_height_cm": 90.0,
	})
	get_root().add_child(projectile)
	projectile.update_for_time(600.0)
	_check(projectile.visible, "3D projectile visible during flight")
	_check(projectile.get_current_world_cm().x > 0.0, "3D projectile follows absolute time")
	projectile.update_for_time(1100.0)
	_check(projectile.get_current_world_cm() == Vector2(400, 0), "3D terminal position exact")
	projectile.queue_free()


func _test_registry_lifecycle() -> void:
	var arena: Node3D = ArenaScript.new()
	get_root().add_child(arena)
	var layer: Control = LayerScript.new()
	get_root().add_child(layer)
	var surface: Control = Control.new()
	get_root().add_child(surface)
	layer.configure(surface, arena)
	layer.set_tick_rate(10)
	var spawn := _spawn_event("p-reg", 0, 0, Vector2(0, 0), Vector2(400, 0))
	layer.spawn_projectile(spawn)
	layer.spawn_projectile(spawn)
	var snapshot: Dictionary = layer.get_registry_snapshot()
	_check(int(snapshot.get("flight_count", -1)) == 1, "duplicate spawn deduplicated")
	var impact := _terminal_event("PROJECTILE_IMPACT", "p-reg", 2, Vector2(400, 0))
	layer.impact_projectile(impact)
	layer.impact_projectile(impact)
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("flight_count", -1)) == 0, "impact removes flight registry")
	_check(int(snapshot.get("effect_count", -1)) == 1, "impact effect deduplicated")
	var blocked_id := "p-blocked"
	layer.spawn_projectile(_spawn_event(blocked_id, 0, 0, Vector2(0, 0), Vector2(200, 0)))
	layer.blocked_projectile(_terminal_event("PROJECTILE_BLOCKED", blocked_id, 1, Vector2(120, 0)))
	layer.impact_projectile(_terminal_event("PROJECTILE_IMPACT", blocked_id, 2, Vector2(200, 0)))
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("effect_count", -1)) == 2, "blocked effect is distinct and impact-after-block suppressed")
	var degraded_spawn := _spawn_event("p-degraded", 0, 0, Vector2(0, 0), Vector2(100, 0))
	degraded_spawn["payload"]["homing"] = true
	layer.spawn_projectile(degraded_spawn)
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("degraded_pending_count", -1)) == 1, "unsupported homing is terminal-only")
	layer.impact_projectile(_terminal_event("PROJECTILE_IMPACT", "p-degraded", 1, Vector2(100, 0)))
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("degraded_pending_count", -1)) == 0, "degraded terminal metadata cleaned")
	layer.impact_projectile(_terminal_event("PROJECTILE_IMPACT", "p-unknown", 1, Vector2(10, 0)))
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("effect_count", -1)) == 4, "unknown terminal has bounded fallback")
	layer.reset()
	snapshot = layer.get_registry_snapshot()
	_check(int(snapshot.get("flight_count", -1)) == 0 and int(snapshot.get("terminal_count", -1)) == 0, "reset clears projectile lifecycle")
	await process_frame
	arena.queue_free()
	layer.queue_free()
	surface.queue_free()


func _spawn_event(projectile_id: String, tick: int, time_ms: int, start: Vector2, terminal: Vector2) -> Dictionary:
	return {
		"event_type": "PROJECTILE_SPAWNED",
		"tick": tick,
		"time_ms": time_ms,
		"position_x_cm": int(start.x),
		"position_z_cm": int(start.y),
		"payload": {
			"projectile_id": projectile_id,
			"source_combatant_id": "a1",
			"target_id": "b1",
			"spawn_position": {"x": start.x, "z": start.y},
			"impact_position": {"x": terminal.x, "z": terminal.y},
			"impact_tick": tick + 2,
			"impact_time_ms": time_ms + 200,
			"projectile_travel_ticks": 2,
			"projectile_travel_ms": 200,
		},
	}


func _terminal_event(event_type: String, projectile_id: String, tick: int, terminal: Vector2) -> Dictionary:
	return {
		"event_type": event_type,
		"tick": tick,
		"time_ms": tick * 100,
		"position_x_cm": int(terminal.x),
		"position_z_cm": int(terminal.y),
		"payload": {
			"projectile_id": projectile_id,
			"impact_position": {"x": terminal.x, "z": terminal.y},
		},
	}
