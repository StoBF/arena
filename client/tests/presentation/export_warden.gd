extends SceneTree
func _initialize() -> void:
	call_deferred("_run")

func _own(node: Node, owner_node: Node) -> void:
	for child: Node in node.get_children():
		child.owner = owner_node
		_own(child, owner_node)

func _run() -> void:
	var boss: Node3D = load("res://scenes/presentation/RaidBossVaultWarden.tscn").instantiate()
	root.add_child(boss)
	boss.set_preview_pose()
	_own(boss, boss)
	var state := GLTFState.new()
	var exporter := GLTFDocument.new()
	assert(exporter.append_from_scene(boss, state) == OK)
	DirAccess.make_dir_recursive_absolute("res://3d_models/RAID_BOSS/vault_warden")
	var path := "res://3d_models/RAID_BOSS/vault_warden/vault_warden_geometry.glb"
	assert(exporter.write_to_filesystem(state, ProjectSettings.globalize_path(path)) == OK)
	print("[WardenExport] PASS ", path)
	boss.queue_free()
	await process_frame
	quit(0)
