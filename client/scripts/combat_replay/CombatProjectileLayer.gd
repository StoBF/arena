extends Control

signal debug_message(message: String)

const ReplayProjectileScript := preload("res://scripts/combat_replay/ReplayProjectile.gd")
const ReplayProjectile3DScript := preload("res://scripts/combat_replay/ReplayProjectile3D.gd")
const VisualPolicyScript := preload("res://scripts/combat_replay/ReplayProjectileVisualPolicy.gd")
const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")

var _arena_surface: Control
var _arena_3d: Node
var _arena_controller: Node
var _projectile_root_3d: Node3D
var _world_bounds_cm: Dictionary = {}
var _tick_rate: int = 1
var _current_time_ms: float = 0.0
var _projectiles_by_id: Dictionary = {}
var _projectiles_3d_by_id: Dictionary = {}
var _terminal_by_id: Dictionary = {}
var _effect_by_id: Dictionary = {}
var _degraded_by_id: Dictionary = {}
var _target_position_provider: Callable
var _warning_keys: Dictionary = {}


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	anchors_preset = PRESET_FULL_RECT
	anchor_right = 1.0
	anchor_bottom = 1.0


func configure(arena_surface: Control, arena_3d: Node = null) -> void:
	_arena_surface = arena_surface
	_arena_3d = arena_3d
	_arena_controller = arena_3d
	_projectile_root_3d = _resolve_projectile_root()


func set_target_position_provider(provider: Callable) -> void:
	_target_position_provider = provider
	for projectile_id: Variant in _projectiles_by_id.keys():
		var projectile: ReplayProjectileScript = _tracked_projectile(projectile_id)
		if projectile != null and projectile.has_method("set_target_position_provider"):
			projectile.call("set_target_position_provider", Callable(self, "_target_view_position"))
	for projectile_id: Variant in _projectiles_3d_by_id.keys():
		var projectile_3d: ReplayProjectile3DScript = _tracked_projectile_3d(projectile_id)
		if projectile_3d != null and projectile_3d.has_method("set_target_position_provider"):
			projectile_3d.call("set_target_position_provider", provider)


func set_world_bounds(bounds: Dictionary) -> void:
	_world_bounds_cm = bounds.duplicate(true)
	refresh_layouts()


func set_tick_rate(value: int) -> void:
	_tick_rate = max(1, value)


func reset() -> void:
	for child in get_children():
		child.queue_free()
	_projectiles_by_id.clear()
	for projectile_id: Variant in _projectiles_3d_by_id.keys():
		var raw_projectile_3d: Variant = _projectiles_3d_by_id.get(projectile_id)
		if raw_projectile_3d != null and is_instance_valid(raw_projectile_3d):
			var projectile_3d: Node = raw_projectile_3d as Node
			if projectile_3d != null:
				projectile_3d.queue_free()
	_projectiles_3d_by_id.clear()
	_terminal_by_id.clear()
	_effect_by_id.clear()
	_degraded_by_id.clear()


func set_replay_time(current_time_ms: float) -> void:
	_current_time_ms = current_time_ms
	var projectile_ids: Array = _projectiles_by_id.keys()
	for projectile_id: Variant in projectile_ids:
		var projectile: ReplayProjectileScript = _tracked_projectile(projectile_id)
		if projectile == null:
			continue
		projectile.update_for_time(_current_time_ms)
		var data: Dictionary = projectile.get_meta("projectile_data", {})
		if _current_time_ms > float(data.get("end_time_ms", _current_time_ms)) and not _terminal_by_id.has(str(projectile_id)):
			_warn_once("missing_terminal_%s" % str(projectile_id), "[CombatProjectileLayer] Missing terminal event; hiding projectile id=%s." % str(projectile_id))
	var projectile_3d_ids: Array = _projectiles_3d_by_id.keys()
	for projectile_id: Variant in projectile_3d_ids:
		var projectile_3d: ReplayProjectile3DScript = _tracked_projectile_3d(projectile_id)
		if projectile_3d == null:
			continue
		projectile_3d.update_for_time(_current_time_ms)


func refresh_layouts() -> void:
	var projectile_ids: Array = _projectiles_by_id.keys()
	for projectile_id: Variant in projectile_ids:
		var projectile: ReplayProjectileScript = _tracked_projectile(projectile_id)
		if projectile == null:
			continue
		var entry: Dictionary = projectile.get_meta("projectile_data", {})
		_apply_path_geometry(projectile, entry)


func spawn_projectile(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var projectile_id: String = str(payload.get("projectile_id", ""))
	if projectile_id == "":
		debug_message.emit("[CombatProjectileLayer] PROJECTILE_SPAWNED missing projectile_id.")
		return
	if _terminal_by_id.has(projectile_id):
		_warn_once("duplicate_spawn_terminal_%s" % projectile_id, "[CombatProjectileLayer] Duplicate spawn after terminal ignored id=%s." % projectile_id)
		return
	if _projectiles_by_id.has(projectile_id) or _degraded_by_id.has(projectile_id):
		_warn_once("duplicate_spawn_%s" % projectile_id, "[CombatProjectileLayer] Duplicate projectile spawn ignored id=%s." % projectile_id)
		return
	var hints: Dictionary = event.get("presentation_hints", {}) if event.get("presentation_hints", {}) is Dictionary else {}
	var visual_mode: String = VisualPolicyScript.classify(payload, hints, _target_position_provider.is_valid())
	if visual_mode == VisualPolicyScript.TERMINAL_ONLY_DEGRADED:
		_warn_once("degraded_%s" % projectile_id, "[CombatProjectileLayer] Projectile %s uses terminal-only degraded visual mode." % projectile_id)

	var entry: Dictionary = {
		"projectile_id": projectile_id,
		"source_combatant_id": str(payload.get("source_combatant_id", event.get("actor_combatant_id", ""))),
		"target_combatant_id": str(payload.get("target_id", "")),
		"start_time_ms": float(event.get("time_ms", 0.0)),
		"end_time_ms": _impact_time_ms(event),
		"projectile_speed_cm_per_tick": int(payload.get("projectile_speed_cm_per_tick", 0)),
		"projectile_type": str(payload.get("projectile_type", payload.get("source_kind", "projectile"))),
		"trajectory_type": str(payload.get("trajectory_type", payload.get("projectile_trajectory", "linear"))),
		"visual_mode": visual_mode,
		"arc_height_cm": float(payload.get("arc_height_cm", payload.get("arc_height", hints.get("arc_height_cm", 0.0)))),
		"blocked_obstacle_id": str(payload.get("blocked_by_obstacle_id", "")),
		"ability_id": str(payload.get("skill_id", payload.get("ability_id", ""))),
		"visual_asset_hint": str(payload.get("visual_asset_hint", payload.get("animation_hint", hints.get("animation_hint", "")))),
		"spawn_cm": _world_point(
			payload.get("spawn_position", {}),
			Vector2(
				float(_coerce_int(event.get("position_x_cm", 0))),
				float(_coerce_int(event.get("position_z_cm", 0))),
			)
		),
		"impact_cm": _world_point(
			payload.get("impact_position", payload.get("target_point", {})),
			Vector2(
				float(_coerce_int(event.get("position_x_cm", 0))),
				float(_coerce_int(event.get("position_z_cm", 0))),
			)
		),
	}
	if visual_mode in [VisualPolicyScript.TERMINAL_ONLY_DEGRADED, VisualPolicyScript.INSTANT_EFFECT]:
		# Keep only bounded metadata until the terminal event arrives. No flight
		# tracer is emitted, so the client cannot imply an unsupported trajectory.
		_degraded_by_id[projectile_id] = entry
		return

	var projectile: ReplayProjectileScript = ReplayProjectileScript.new()
	projectile.name = "ReplayProjectile_%s" % projectile_id
	add_child(projectile)
	projectile.configure_from_data(
		{
			"projectile_id": projectile_id,
			"source_combatant_id": entry["source_combatant_id"],
			"target_combatant_id": entry["target_combatant_id"],
			"start_time_ms": entry["start_time_ms"],
			"end_time_ms": entry["end_time_ms"],
			"color": _projectile_color(str(entry["source_combatant_id"])),
			"trail_color": Color(1.0, 0.82, 0.18, 0.32),
			"visual_mode": visual_mode,
			"arc_height_cm": entry["arc_height_cm"],
		}
	)
	if projectile.has_method("set_target_position_provider"):
		projectile.call("set_target_position_provider", Callable(self, "_target_view_position"))
	projectile.set_meta("projectile_data", entry)
	_projectiles_by_id[projectile_id] = projectile
	_apply_path_geometry(projectile, entry)
	projectile.update_for_time(_current_time_ms)
	_spawn_projectile_3d(entry)


func impact_projectile(event: Dictionary) -> void:
	_apply_terminal(event, false, true)


func blocked_projectile(event: Dictionary) -> void:
	_apply_terminal(event, true, true)


func _apply_terminal(event: Dictionary, blocked: bool, emit_effect: bool = true) -> void:
	var payload: Dictionary = event.get("payload", {})
	var projectile_id: String = str(payload.get("projectile_id", ""))
	if projectile_id == "":
		debug_message.emit("[CombatProjectileLayer] %s missing projectile_id." % ("PROJECTILE_BLOCKED" if blocked else "PROJECTILE_IMPACT"))
		return
	var terminal_type: String = "blocked" if blocked else "impact"
	if _terminal_by_id.has(projectile_id):
		var previous: String = str(_terminal_by_id.get(projectile_id, ""))
		if previous == "blocked" or previous == terminal_type:
			_warn_once("duplicate_terminal_%s" % projectile_id, "[CombatProjectileLayer] Duplicate terminal event ignored id=%s." % projectile_id)
			return
		_warn_once("terminal_conflict_%s" % projectile_id, "[CombatProjectileLayer] Conflicting terminal events suppressed id=%s previous=%s next=%s." % [projectile_id, previous, terminal_type])
		return
	_terminal_by_id[projectile_id] = terminal_type
	var projectile: ReplayProjectileScript = _tracked_projectile(projectile_id)
	if projectile == null:
		debug_message.emit("[CombatProjectileLayer] Terminal for unknown projectile %s; bounded fallback." % projectile_id)
		var degraded_entry: Dictionary = _degraded_by_id.get(projectile_id, {})
		_degraded_by_id.erase(projectile_id)
		var degraded_fallback: Vector2 = _coerce_vector2(degraded_entry.get("impact_cm", Vector2.ZERO), Vector2.ZERO)
		var fallback_impact_cm: Vector2 = _world_point(
			payload.get("impact_position", payload.get("target_point", {})),
			degraded_fallback if degraded_entry.has("impact_cm") else Vector2(
				float(_coerce_int(event.get("position_x_cm", 0))),
				float(_coerce_int(event.get("position_z_cm", 0)))
			)
		)
		if emit_effect:
			_spawn_terminal_3d(fallback_impact_cm, blocked, projectile_id)
		return

	var entry: Dictionary = projectile.get_meta("projectile_data", {})
	var fallback_impact_cm: Vector2 = _coerce_vector2(entry.get("impact_cm", Vector2.ZERO), Vector2.ZERO)
	entry["impact_cm"] = _world_point(payload.get("impact_position", payload.get("target_point", {})), fallback_impact_cm)
	entry["end_time_ms"] = _terminal_event_time_ms(event, float(entry.get("end_time_ms", _current_time_ms)))
	projectile.set_meta("projectile_data", entry)
	if projectile.has_method("set_terminal_time"):
		projectile.call("set_terminal_time", entry["end_time_ms"])
	_apply_path_geometry(projectile, entry)
	projectile.force_complete()
	projectile.queue_free()
	_projectiles_by_id.erase(projectile_id)
	if _projectiles_3d_by_id.has(projectile_id):
		var projectile_3d: ReplayProjectile3DScript = _tracked_projectile_3d(projectile_id)
		if projectile_3d != null:
			if projectile_3d.is_inside_tree():
				if projectile_3d.has_method("set_terminal_time"):
					projectile_3d.call("set_terminal_time", entry["end_time_ms"])
				projectile_3d.set_world_path(
					_coerce_vector2(entry.get("spawn_cm", Vector2.ZERO), Vector2.ZERO),
					_coerce_vector2(entry.get("impact_cm", Vector2.ZERO), Vector2.ZERO)
				)
				projectile_3d.force_complete()
			projectile_3d.queue_free()
		_projectiles_3d_by_id.erase(projectile_id)
	if emit_effect:
		_spawn_terminal_3d(_coerce_vector2(entry.get("impact_cm", Vector2.ZERO), Vector2.ZERO), blocked, projectile_id)


func reconstruct_from_timeline(events: Array, applied_event_count: int, current_time_ms: float) -> void:
	# Checkpoint seek reconstruction is presentation-only. Rebuilding this
	# registry does not replay launch, impact, blocked, sound or damage effects.
	reset()
	_current_time_ms = current_time_ms
	var limit: int = clamp(applied_event_count, 0, events.size())
	for index: int in range(limit):
		var event: Variant = events[index]
		if not (event is Dictionary):
			continue
		var event_type: String = str(event.get("event_type", "")).to_upper()
		if event_type == "PROJECTILE_SPAWNED":
			spawn_projectile(event)
		elif event_type == "PROJECTILE_IMPACT":
			_apply_terminal(event, false, false)
		elif event_type == "PROJECTILE_BLOCKED":
			_apply_terminal(event, true, false)
	set_replay_time(current_time_ms)


func get_registry_snapshot() -> Dictionary:
	return {
		"flight_count": _projectiles_by_id.size(),
		"flight_3d_count": _projectiles_3d_by_id.size(),
		"terminal_count": _terminal_by_id.size(),
		"effect_count": _effect_by_id.size(),
		"degraded_pending_count": _degraded_by_id.size(),
	}


func _tracked_projectile(projectile_id: Variant) -> ReplayProjectileScript:
	var raw_projectile: Variant = _projectiles_by_id.get(projectile_id)
	if raw_projectile == null:
		return null
	if not is_instance_valid(raw_projectile):
		_projectiles_by_id.erase(projectile_id)
		return null
	var projectile: ReplayProjectileScript = raw_projectile as ReplayProjectileScript
	if projectile == null:
		_projectiles_by_id.erase(projectile_id)
	return projectile


func _tracked_projectile_3d(projectile_id: Variant) -> ReplayProjectile3DScript:
	var raw_projectile: Variant = _projectiles_3d_by_id.get(projectile_id)
	if raw_projectile == null:
		return null
	if not is_instance_valid(raw_projectile):
		_projectiles_3d_by_id.erase(projectile_id)
		return null
	var projectile: ReplayProjectile3DScript = raw_projectile as ReplayProjectile3DScript
	if projectile == null:
		_projectiles_3d_by_id.erase(projectile_id)
	return projectile


func _apply_path_geometry(projectile: ReplayProjectileScript, entry: Dictionary) -> void:
	var start_cm: Vector2 = _coerce_vector2(entry.get("spawn_cm", Vector2.ZERO), Vector2.ZERO)
	var impact_cm: Vector2 = _coerce_vector2(entry.get("impact_cm", start_cm), start_cm)
	projectile.set_view_path(_to_view_position(start_cm), _to_view_position(impact_cm))


func _spawn_projectile_3d(entry: Dictionary) -> void:
	var projectile_root: Node3D = _resolve_projectile_root()
	if projectile_root == null:
		_warn_once("missing_projectile_root", "[CombatProjectileLayer] ProjectileRoot missing; skipping 3D projectile visuals.")
		return
	if not projectile_root.is_inside_tree():
		_warn_once("projectile_root_not_inside_tree", "[CombatProjectileLayer] ProjectileRoot is not inside the scene tree; skipping 3D projectile visual.")
		return
	var projectile_id: String = str(entry.get("projectile_id", ""))
	if projectile_id == "":
		return
	if _projectiles_3d_by_id.has(projectile_id):
		var existing: Node = _tracked_projectile_3d(projectile_id)
		if existing != null and is_instance_valid(existing):
			existing.queue_free()
		_projectiles_3d_by_id.erase(projectile_id)

	var projectile: ReplayProjectile3DScript = ReplayProjectile3DScript.new()
	projectile.name = "ReplayProjectile3D_%s" % projectile_id
	projectile_root.add_child(projectile)
	if projectile.has_method("set_arena_controller"):
		projectile.call("set_arena_controller", _arena_controller)
	projectile.configure_from_data({
		"projectile_id": projectile_id,
		"source_combatant_id": str(entry.get("source_combatant_id", "")),
		"target_combatant_id": str(entry.get("target_combatant_id", "")),
		"start_time_ms": float(entry.get("start_time_ms", 0.0)),
		"end_time_ms": float(entry.get("end_time_ms", 0.0)),
		"spawn_cm": _coerce_vector2(entry.get("spawn_cm", Vector2.ZERO), Vector2.ZERO),
		"impact_cm": _coerce_vector2(entry.get("impact_cm", Vector2.ZERO), Vector2.ZERO),
		"visual_mode": str(entry.get("visual_mode", VisualPolicyScript.LINEAR_AUTHORITATIVE)),
		"arc_height_cm": float(entry.get("arc_height_cm", 0.0)),
		"color": Color(1.0, 0.42, 0.08, 1.0),
	})
	if projectile.has_method("set_target_position_provider"):
		projectile.call("set_target_position_provider", _target_position_provider)
	_projectiles_3d_by_id[projectile_id] = projectile
	projectile.update_for_time(_current_time_ms)


func _spawn_terminal_3d(impact_cm: Vector2, blocked: bool, projectile_id: String) -> void:
	if _effect_by_id.has(projectile_id):
		return
	_effect_by_id[projectile_id] = "blocked" if blocked else "impact"
	var projectile_root: Node3D = _resolve_projectile_root()
	if projectile_root == null:
		_warn_once("missing_projectile_root", "[CombatProjectileLayer] ProjectileRoot missing; skipping projectile terminal visual.")
		return
	if not projectile_root.is_inside_tree():
		_warn_once("projectile_root_not_inside_tree", "[CombatProjectileLayer] ProjectileRoot is not inside the scene tree; skipping projectile terminal visual.")
		return

	var world_position: Vector3 = _server_vector2_cm_to_world_position(impact_cm) + Vector3(0.0, 0.55, 0.0)
	var impact: MeshInstance3D = MeshInstance3D.new()
	impact.name = "ProjectileBlocked" if blocked else "ProjectileImpact"
	var sphere: SphereMesh = SphereMesh.new()
	sphere.radius = 0.22
	sphere.height = 0.44
	impact.mesh = sphere
	impact.material_override = _terminal_material(blocked)
	projectile_root.add_child(impact)
	if not impact.is_inside_tree():
		_warn_once("impact_not_inside_tree", "[CombatProjectileLayer] Projectile impact node failed to enter the scene tree; skipping impact visual.")
		impact.queue_free()
		return

	impact.position = projectile_root.to_local(world_position)
	var tween: Tween = impact.create_tween()
	tween.tween_property(impact, "scale", Vector3.ONE * 2.2, 0.22)
	tween.tween_callback(impact.queue_free)


func _terminal_material(blocked: bool) -> StandardMaterial3D:
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.albedo_color = Color(1.0, 0.72, 0.12, 0.52) if blocked else Color(1.0, 0.30, 0.08, 0.52)
	material.emission_enabled = true
	material.emission = Color(1.0, 0.60, 0.06, 1.0) if blocked else Color(1.0, 0.24, 0.06, 1.0)
	material.emission_energy_multiplier = 1.8
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	return material


func _impact_time_ms(event: Dictionary) -> float:
	var payload: Dictionary = event.get("payload", {})
	var hints_variant: Variant = event.get("presentation_hints", {})
	var hints: Dictionary = {}
	if hints_variant is Dictionary:
		hints = hints_variant
	if payload.has("impact_time_ms"):
		return float(payload.get("impact_time_ms", event.get("time_ms", 0.0)))
	if hints.has("impact_time_ms"):
		return float(hints.get("impact_time_ms", event.get("time_ms", 0.0)))
	if payload.has("projectile_travel_ms"):
		return float(event.get("time_ms", 0.0)) + max(0.0, float(payload.get("projectile_travel_ms", 0.0)))
	if hints.has("projectile_travel_ms"):
		return float(event.get("time_ms", 0.0)) + max(0.0, float(hints.get("projectile_travel_ms", 0.0)))
	if payload.has("impact_tick"):
		return float(_coerce_int(payload.get("impact_tick", event.get("tick", 0)))) * (1000.0 / float(_tick_rate))
	var speed_cm_per_tick: int = int(payload.get("projectile_speed_cm_per_tick", hints.get("projectile_speed_cm_per_tick", 0)))
	if speed_cm_per_tick > 0:
		var start_cm: Vector2 = _world_point(payload.get("spawn_position", {}), Vector2.ZERO)
		var impact_cm: Vector2 = _world_point(payload.get("impact_position", payload.get("target_point", {})), start_cm)
		var distance_cm: float = start_cm.distance_to(impact_cm)
		var travel_ticks: float = distance_cm / float(speed_cm_per_tick)
		return float(event.get("time_ms", 0.0)) + (travel_ticks * (1000.0 / float(_tick_rate)))
	return float(event.get("time_ms", 0.0))


func _terminal_event_time_ms(event: Dictionary, fallback: float) -> float:
	var event_time: float = float(event.get("time_ms", fallback))
	if is_finite(event_time):
		return max(0.0, event_time)
	return fallback


func _projectile_color(source_combatant_id: String) -> Color:
	return Palette.CYAN if source_combatant_id.begins_with("a") else Palette.GOLD


func _to_view_position(world_point_cm: Vector2) -> Vector2:
	var bounds: Dictionary = _world_bounds_cm if not _world_bounds_cm.is_empty() else {
		"min_x_cm": 0,
		"max_x_cm": 1000,
		"min_z_cm": 0,
		"max_z_cm": 600,
	}
	var size_ref: Vector2 = size if size != Vector2.ZERO else (_arena_surface.size if _arena_surface != null else Vector2(1000.0, 600.0))
	var usable_size: Vector2 = size_ref - Vector2(96.0, 96.0)
	usable_size.x = max(1.0, usable_size.x)
	usable_size.y = max(1.0, usable_size.y)
	var width_cm: float = max(1.0, float(_coerce_int(bounds.get("max_x_cm", 1000)) - _coerce_int(bounds.get("min_x_cm", 0))))
	var height_cm: float = max(1.0, float(_coerce_int(bounds.get("max_z_cm", 600)) - _coerce_int(bounds.get("min_z_cm", 0))))
	var norm_x: float = (world_point_cm.x - float(_coerce_int(bounds.get("min_x_cm", 0)))) / width_cm
	var norm_z: float = (world_point_cm.y - float(_coerce_int(bounds.get("min_z_cm", 0)))) / height_cm
	return Vector2(48.0 + (norm_x * usable_size.x), 48.0 + (norm_z * usable_size.y))


func _target_view_position(combatant_id: String, replay_time_ms: float) -> Variant:
	if not _target_position_provider.is_valid():
		return null
	var world_position: Variant = _target_position_provider.call(combatant_id, replay_time_ms)
	return _to_view_position(world_position) if world_position is Vector2 else null


func _world_point(raw_point: Variant, fallback: Vector2) -> Vector2:
	if raw_point is Dictionary:
		var point: Dictionary = raw_point
		if point.has("x") and point.has("z"):
			return Vector2(float(_coerce_int(point.get("x", 0))), float(_coerce_int(point.get("z", 0))))
	return fallback


func _coerce_int(value: Variant) -> int:
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	return int(text) if text.is_valid_int() else 0


func _coerce_vector2(value: Variant, default_value: Vector2) -> Vector2:
	return value if value is Vector2 else default_value


func _resolve_projectile_root() -> Node3D:
	if _projectile_root_3d != null and is_instance_valid(_projectile_root_3d) and not _projectile_root_3d.is_queued_for_deletion():
		return _projectile_root_3d
	if _arena_3d != null and _arena_3d.has_method("get_projectile_root"):
		_projectile_root_3d = _arena_3d.call("get_projectile_root") as Node3D
	return _projectile_root_3d


func _warn_once(key: String, message: String) -> void:
	if _warning_keys.has(key):
		return
	_warning_keys[key] = true
	push_warning(message)
	debug_message.emit(message)


func _server_vector2_cm_to_world_position(pos_cm: Vector2) -> Vector3:
	if _arena_controller != null and _arena_controller.has_method("server_cm_to_world_position"):
		var result: Variant = _arena_controller.call("server_cm_to_world_position", {"x": pos_cm.x, "z": pos_cm.y})
		if result is Vector3:
			return result
	return CombatReplayArena3DScript.server_vector2_cm_to_godot_position(pos_cm)
