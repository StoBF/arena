extends SceneTree

## Focused contract test for the real Boss #1 visual.  The package is generated
## by the canonical Phase 2F server flow; this test only exercises client
## projection through CombatReplayLoader -> CombatReplayScene.

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const RegistryScript := preload("res://scripts/combat_replay/RaidBossVisualRegistry.gd")
const ReplayCombatant3DScript := preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const ReplayControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")
const ArenaScene := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const GeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")

const BOSS_CODE := "phase2f-oscar-creature-v1"
const VISUAL_KEY := "raid_boss.oscar_creature_v1"
const EXPECTED_SCENE := "res://scenes/presentation/RaidBossOscarCreature.tscn"

var _failures: Array[String] = []
var _assertions := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var package := _load_canonical_package()
	if package.is_empty():
		_finish()
		return
	_test_registry(package)
	await _test_production_replay_pipeline(package)
	await _test_fallback()
	_finish()


func _load_canonical_package() -> Dictionary:
	var path: String = OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	_expect(path != "" and FileAccess.file_exists(path), "persisted canonical replay package is available")
	if path == "" or not FileAccess.file_exists(path):
		return {}
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	_expect(raw is Dictionary, "persisted replay package parses as JSON")
	if not (raw is Dictionary):
		return {}
	var source: Dictionary = raw
	var package: Dictionary = LoaderScript.new().load_replay_package(
		source.get("manifest", {}), source.get("events", []), source.get("checkpoints", [])
	)
	_expect(bool(package.get("ok", false)), "CombatReplayLoader accepts canonical persisted package")
	return package if bool(package.get("ok", false)) else {}


func _test_registry(package: Dictionary) -> void:
	var boss: Dictionary = _boss_snapshot(package)
	_expect(not boss.is_empty(), "canonical package has a raid_boss participant")
	_expect(str(boss.get("snapshot_diagnostics", {}).get("canonical_boss_code", "")) == BOSS_CODE, "durable canonical Boss #1 identity is persisted")
	_expect(str(boss.get("snapshot_diagnostics", {}).get("presentation_boss_key", "")) == VISUAL_KEY, "durable visual key is persisted")
	var resolved: Dictionary = RegistryScript.resolve_snapshot(boss)
	_expect(not bool(resolved.get("fallback", true)), "canonical identity resolves a real model")
	_expect(str(resolved.get("scene_path", "")) == EXPECTED_SCENE, "registry resolves the reusable Boss #1 scene")


func _test_direct_visual_contract(visual: Node3D) -> void:
	_expect(visual != null, "Boss #1 reusable scene instantiates through production Replay")
	if visual == null:
		return
	var status: Dictionary = visual.call("get_presentation_status") as Dictionary
	_expect(not bool(status.get("fallback", true)), "real model is active rather than a placeholder")
	_expect(bool(status.get("native_animation_available", false)), "native imported animation clip is available")
	_expect(int(status.get("skeleton_bone_count", 0)) >= 100, "imported skeleton is retained")
	_expect(int(status.get("material_slots", 0)) >= 20, "mesh material slots are present")
	_expect(int(status.get("textured_material_slots", 0)) == int(status.get("material_slots", -1)), "all model material slots receive texture bindings")
	_expect((status.get("missing_texture_slots", []) as Array).is_empty(), "no material texture binding is missing")
	_expect(abs(float(status.get("effective_scale", 0.0)) - 1.776) < 0.04, "boss scale normalizes skinned pose height to 3.2m")
	var bounds: AABB = status.get("aabb", AABB()) as AABB
	_expect(abs(bounds.position.y) < 0.001 and abs(bounds.size.y - 3.2) < 0.02, "feet ground at y=0 without changing combat coordinates")
	_expect(str(status.get("projectile_anchor_bone", "")) == "hand_r", "stable presentation projectile anchor uses hand_r")
	var anchor: Vector3 = visual.call("get_projectile_origin_world") as Vector3
	_expect(visual.to_local(anchor).y > 0.4, "projectile anchor is above the boss presentation root")
	for action: String in ["idle", "move", "attack", "hit", "cast", "skill", "stun", "block"]:
		visual.call("play_action", action)
		status = visual.call("get_presentation_status") as Dictionary
		_expect(bool(status.get("animation_is_looping", false)), "%s has an explicit safe playback fallback" % action)
	visual.call("play_action", "death")
	status = visual.call("get_presentation_status") as Dictionary
	_expect(not bool(status.get("animation_is_looping", true)) and bool(status.get("terminal_pose_frozen", false)), "death is non-looping terminal presentation")


func _test_production_replay_pipeline(package: Dictionary) -> void:
	var arena: Node = ArenaScene.instantiate()
	var surface := Control.new()
	surface.size = Vector2(1440, 900)
	var container := Control.new()
	get_root().add_child(arena)
	get_root().add_child(surface)
	get_root().add_child(container)
	var controller: Node = ReplayControllerScript.new()
	get_root().add_child(controller)
	controller.call("setup", surface, container, null, null, arena)
	controller.call("load_replay_package", package)
	for _frame in range(6):
		await process_frame
	var boss: Dictionary = _boss_snapshot(package)
	var boss_id: String = str(boss.get("combatant_id", ""))
	var applier: Variant = controller.get("_applier")
	var combatant_root: Node = applier.get("_combatant_root_3d") as Node if applier != null else null
	var replay_boss: Node = _find_combatant_by_id(combatant_root, boss_id)
	_expect(replay_boss != null, "production Replay spawning creates the raid boss combatant")
	var boss_visual: Node = _find_named(replay_boss, "RaidBossVisual") if replay_boss != null else null
	_expect(boss_visual != null and boss_visual.get_script() != null, "production Replay spawns the dedicated boss scene, not Hero3D")
	_test_direct_visual_contract(boss_visual as Node3D)
	if replay_boss != null:
		for facing: float in [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0]:
			replay_boss.call("set_facing", int(facing))
			var holder: Node3D = replay_boss.get_node_or_null("ModelHolder") as Node3D
			var expected: Vector3 = GeometryScript.server_facing_to_world_direction(facing)
			var actual: Vector3 = (holder.global_transform.basis * Vector3.FORWARD).normalized() if holder != null else Vector3.ZERO
			_expect(actual.dot(expected) > 0.999, "authoritative facing %.0f maps once through the boss presentation root" % facing)
	_expect(controller != null, "production Replay controller is available")
	if controller != null:
		for speed: float in [0.5, 1.0, 2.0, 4.0]:
			controller.call("set_replay_speed", speed)
			_expect(abs(float(controller.get("_replay_speed")) - speed) < 0.001, "playback speed %.1fx is preserved" % speed)
		controller.call("play")
		await process_frame
		controller.call("pause")
		_expect(not bool(controller.get("_is_playing")), "pause/resume remains controller-authoritative")
		var events: Array = package.get("events", []) as Array
		controller.call("seek_to_event_index", min(8, events.size() - 1))
		await process_frame
		_expect(_count_combatants_by_id(combatant_root, boss_id) == 1, "forward seek does not duplicate the boss node")
		# Backward seek invokes the same reset/restore path.  Its one rendering
		# frame is deliberately checked separately to avoid repeatedly importing
		# this high-detail FBX in a headless contract test.
		controller.call("seek_to_event_index", 0)
		await process_frame
		_expect(_count_combatants_by_id(combatant_root, boss_id) == 1, "backward seek/reset does not duplicate the boss node")
	controller.free()
	arena.free()
	surface.free()
	container.free()
	await process_frame


func _test_fallback() -> void:
	var unknown := _boss_snapshot_from_identity("raid_boss.unknown")
	var resolved: Dictionary = RegistryScript.resolve_snapshot(unknown)
	_expect(bool(resolved.get("fallback", false)), "unknown visual key resolves a dedicated Raid Boss fallback")
	_expect(str(resolved.get("scene_path", "")) == RegistryScript.RAID_BOSS_PLACEHOLDER_SCENE, "fallback never selects a Hero model")
	var unavailable: Dictionary = RegistryScript.resolve_for_test(_boss_snapshot_from_identity(VISUAL_KEY), true)
	_expect(bool(unavailable.get("fallback", false)) and str(unavailable.get("diagnostic", "")) == "RAID_BOSS_ASSET_UNAVAILABLE", "unavailable model resource is safe and diagnostic")
	var combatant: Node3D = ReplayCombatant3DScript.new()
	combatant.set_initial_snapshot(unknown)
	get_root().add_child(combatant)
	await process_frame
	combatant.configure_from_snapshot(unknown)
	await process_frame
	_expect(_find_named(combatant, "RaidBossVisual") != null, "fallback replay combatant remains a dedicated Raid Boss visual")
	combatant.free()


func _boss_snapshot(package: Dictionary) -> Dictionary:
	for participant: Dictionary in package.get("initial_state", {}).get("participants", []):
		if str(participant.get("snapshot_diagnostics", {}).get("actor_type", "")) == "raid_boss":
			return participant
	return {}


func _boss_snapshot_from_identity(visual_key: String) -> Dictionary:
	return {
		"combatant_id": "raid-boss:visual-test",
		"display_name": "Boss #1",
		"hero_id": 9000001,
		"user_id": 9000001,
		"team_id": "b",
		"slot_index": 0,
		"max_hp": 100,
		"starting_hp": 100,
		"stamina_base": 0,
		"starting_stamina": 0,
		"spawn_x_cm": 0,
		"spawn_z_cm": 0,
		"spawn_facing_deg": 0,
		"snapshot_diagnostics": {
			"actor_type": "raid_boss",
			"canonical_boss_code": BOSS_CODE,
			"presentation_boss_key": visual_key,
		},
	}


func _find_named(node: Node, target_name: String) -> Node:
	if node == null:
		return null
	if str(node.name) == target_name:
		return node
	for child: Node in node.get_children():
		var found: Node = _find_named(child, target_name)
		if found != null:
			return found
	return null


func _find_combatant_by_id(node: Node, combatant_id: String) -> Node:
	if node == null:
		return null
	if str(node.get("combatant_id")) == combatant_id:
		return node
	for child: Node in node.get_children():
		var found: Node = _find_combatant_by_id(child, combatant_id)
		if found != null:
			return found
	return null


func _count_combatants_by_id(node: Node, combatant_id: String) -> int:
	if node == null:
		return 0
	var count := 1 if str(node.get("combatant_id")) == combatant_id else 0
	for child: Node in node.get_children():
		count += _count_combatants_by_id(child, combatant_id)
	return count


func _expect(condition: bool, label: String) -> void:
	_assertions += 1
	if not condition:
		_failures.append(label)


func _finish() -> void:
	if not _failures.is_empty():
		for failure: String in _failures:
			push_error("[RaidBossOscarVisual] %s" % failure)
		print("[RaidBossOscarVisual] FAIL assertions=%d failures=%d" % [_assertions, _failures.size()])
		quit(1)
		return
	print("[RaidBossOscarVisual] PASS assertions=%d" % _assertions)
	quit(0)
