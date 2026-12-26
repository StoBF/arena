extends SceneTree

const Registry = preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const EXPECTED := {
	"signal_ring_v1": {"signal_north_west": Vector3(-4.5, 2.4, -7.25), "signal_north_east": Vector3(4.5, 2.4, -7.25)},
	"relay_station_v1": {"relay_north_west": Vector3(-6.5, 3.9, -12.25), "relay_north_east": Vector3(6.5, 3.9, -12.25), "relay_south_west": Vector3(-6.5, 3.9, 12.25), "relay_south_east": Vector3(6.5, 3.9, 12.25)},
	"vault_warden_lair_v1": {"vault_service_north": Vector3(-8, 3, -12.25), "vault_service_south": Vector3(-8, 3, 12.25)},
}
var failures := 0
func _initialize() -> void:
	call_deferred("_run")
func check(value: bool, what: String) -> void:
	if not value:
		failures += 1
		push_error(what)
func _run() -> void:
	for id: String in EXPECTED:
		var packed: PackedScene = Registry.new().load_arena_scene(id)
		var arena := packed.instantiate()
		var second := packed.instantiate()
		root.add_child(arena)
		root.add_child(second)
		var board_root := arena.get_node("Visuals/SponsorBoards")
		check(board_root.get_child_count() == EXPECTED[id].size(), id + " count")
		var materials: Array[Material] = []
		for slot: String in EXPECTED[id]:
			var board := board_root.get_node(slot) as MeshInstance3D
			var other := second.get_node("Visuals/SponsorBoards/" + slot) as MeshInstance3D
			check(board != null and board.get_meta("slot_id") == slot, slot + " metadata")
			check(board.position.is_equal_approx(EXPECTED[id][slot]), slot + " position")
			check((board.mesh as QuadMesh).size == Vector2(4, 1), slot + " 4:1 geometry")
			check(board.material_override != other.material_override, slot + " instance isolation")
			check(board.material_override is StandardMaterial3D and (board.material_override as StandardMaterial3D).albedo_texture != null, slot + " neutral bundled texture")
			check(not materials.has(board.material_override), slot + " separate per-slot material")
			materials.append(board.material_override)
			check(board.get_child_count() == 0, slot + " no child physics or hitbox")
		arena.queue_free()
		second.queue_free()
		await process_frame
	print("ARENA_ART_BOARDS failures=%d" % failures)
	quit(1 if failures else 0)
