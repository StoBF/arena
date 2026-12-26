extends SceneTree
## Synthetic presentation showcase. This does not simulate combat or claim a
## real raid: timestamps below are deliberately supplied by this fixture.
const Model := preload("res://scenes/presentation/RaidBossVaultWardenV2.tscn")
const Registry := preload("res://scripts/combat_replay/RaidBossVisualRegistry.gd")
const OUT := "res://../artifacts/warden-v2-showcase/"

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var size := Vector2i(1366, 768)
	if "large" in OS.get_cmdline_user_args():
		size = Vector2i(1920, 1080)
	root.size = size
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(OUT))
	var scene := Node3D.new()
	root.add_child(scene)
	var environment := WorldEnvironment.new()
	environment.environment = Environment.new()
	environment.environment.background_mode = Environment.BG_COLOR
	environment.environment.background_color = Color("777c84")
	environment.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.environment.ambient_light_color = Color("e0ecff")
	environment.environment.ambient_light_energy = 0.8
	scene.add_child(environment)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-38, -30, 0)
	light.light_energy = 1.7
	scene.add_child(light)
	var floor_node := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(50, 50)
	floor_node.mesh = plane
	var floor_material := StandardMaterial3D.new()
	floor_material.albedo_color = Color("545961")
	floor_node.material_override = floor_material
	scene.add_child(floor_node)
	var boss: Node3D = Model.instantiate()
	scene.add_child(boss)
	boss.configure_from_snapshot({})
	assert(boss.get_presentation_status().preallocated_effect_mesh_count == 8)
	var mesh_count: int = boss.get_presentation_status().mesh_count
	var camera := Camera3D.new()
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 4.5
	camera.position = Vector3(-5, 3.2, -7)
	scene.add_child(camera)
	camera.look_at(Vector3(0, 1.5, 0))
	camera.current = true
	var snapshot := {"snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2", "presentation_boss_key": "raid_boss.vault_warden_v2"}}
	assert(Registry.resolve_snapshot(snapshot).visual_key == "raid_boss.vault_warden_v2")
	snapshot.snapshot_diagnostics.presentation_boss_key = "raid_boss.oscar_creature_v1"
	assert(Registry.resolve_snapshot(snapshot).visual_key == "raid_boss.vault_warden_v1")
	var actions := ["warden_punch_left", "warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam"]
	var measurements := {}
	for action: String in actions:
		boss.play_action(action, {"event_time_ms": 1000.0, "impact_time_ms": 1800.0, "duration_ms": 2000.0})
		var poses := []
		for sample: Dictionary in [{"name": "anticipation", "ms": 1550.0}, {"name": "contact", "ms": 1800.0}, {"name": "recovery", "ms": 2450.0}]:
			boss.advance_replay_animation_to(sample.ms)
			if action == "warden_slam" and sample.name == "contact":
				var left_bottom := _lowest_vertex(boss, "forearm_l")
				var right_bottom := _lowest_vertex(boss, "forearm_r")
				print("[WardenV2Showcase] slam fist lowest local vertices m left=", left_bottom, " right=", right_bottom)
				assert(absf(left_bottom) < 0.01 and absf(right_bottom) < 0.01)
			poses.append({"left": boss._bones.upper_l.rotation, "right": boss._bones.upper_r.rotation, "torso": boss._bones.torso.rotation})
			await process_frame
			await RenderingServer.frame_post_draw
			var image := root.get_texture().get_image()
			assert(image.save_png(OUT + "%dx%d-%s-%s.png" % [size.x, size.y, action, sample.name]) == OK)
		assert(not poses[0].right.is_equal_approx(poses[1].right) or not poses[0].left.is_equal_approx(poses[1].left))
		assert(not poses[1].right.is_equal_approx(poses[2].right) or not poses[1].left.is_equal_approx(poses[2].left))
		measurements[action] = poses
	assert(absf(measurements.warden_punch_left[1].left.x) > 1.0)
	assert(absf(measurements.warden_punch_left[1].right.x) < 0.01)
	assert(absf(measurements.warden_punch_right[1].right.x) > 1.0)
	assert(absf(measurements.warden_punch_right[1].left.x) < 0.01)
	assert(absf(measurements.warden_slam[1].left.x) > 0.7 and absf(measurements.warden_slam[1].right.x) > 0.7)
	assert(is_equal_approx(float(boss.get_presentation_status().impact_fraction), 0.4))
	# Effects are a bounded, preallocated, presentation-only time projection.
	boss.play_action("warden_slam", {"event_time_ms": 1000.0, "impact_time_ms": 1800.0, "duration_ms": 2000.0})
	boss.advance_replay_animation_to(1950.0)
	assert(boss._impact_pulse.visible and boss._dust[0].visible)
	await process_frame
	await RenderingServer.frame_post_draw
	assert(root.get_texture().get_image().save_png(OUT + "%dx%d-synthetic-slam-pulse.png" % [size.x, size.y]) == OK)
	boss.advance_replay_animation_to(2300.0)
	assert(not boss._impact_pulse.visible and not boss._dust[0].visible)
	boss.advance_replay_animation_to(1600.0)
	assert(not boss._impact_pulse.visible)
	boss.advance_replay_animation_to(2300.0)
	assert(not boss._impact_pulse.visible)
	boss.play_action("warden_punch_left", {"event_time_ms": 1000.0, "impact_time_ms": 1800.0, "duration_ms": 2000.0})
	boss.advance_replay_animation_to(1750.0)
	assert(boss._fist_trails[0].visible and not boss._fist_trails[1].visible)
	boss.show_warden_plate_glint(1750.0)
	assert(boss._plate_glint.visible)
	await process_frame
	await RenderingServer.frame_post_draw
	assert(root.get_texture().get_image().save_png(OUT + "%dx%d-synthetic-trail-and-glint.png" % [size.x, size.y]) == OK)
	boss.advance_replay_animation_to(1980.0)
	assert(not boss._plate_glint.visible and not boss._fist_trails[0].visible)
	boss.advance_replay_animation_to(1700.0)
	assert(not boss._plate_glint.visible)
	boss.advance_replay_animation_to(1980.0)
	assert(not boss._plate_glint.visible and boss.get_presentation_status().mesh_count == mesh_count)
	# Rewinding the same absolute replay time reconstructs exactly the same pose.
	boss.play_action("warden_sweep", {"event_time_ms": 1000.0, "impact_time_ms": 1800.0, "duration_ms": 2000.0})
	boss.advance_replay_animation_to(1800.0)
	var expected: Transform3D = boss._bones.upper_r.transform
	boss.advance_replay_animation_to(2450.0)
	boss.advance_replay_animation_to(1800.0)
	assert(expected.is_equal_approx(boss._bones.upper_r.transform))
	# Different authoritative windup, same contact pose at the new impact tick.
	boss.play_action("warden_sweep", {"event_time_ms": 1000.0, "impact_time_ms": 1250.0, "duration_ms": 2000.0})
	boss.advance_replay_animation_to(1250.0)
	assert(expected.is_equal_approx(boss._bones.upper_r.transform))
	boss.set_presentation_paused(true)
	await process_frame
	assert(expected.is_equal_approx(boss._bones.upper_r.transform))
	boss.advance_replay_animation_to(1800.0)
	boss.set_warden_state(2, 1700.0, 3200.0, 1400.0)
	assert(boss._cracks[3].visible)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
	await RenderingServer.frame_post_draw
	assert(root.get_texture().get_image().save_png(OUT + "%dx%d-exposed-phase.png" % [size.x, size.y]) == OK)
	boss.advance_replay_animation_to(3200.0)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier < 2.5)
	boss.play_action("death", {"event_time_ms": 3200.0, "duration_ms": 1000.0})
	boss.advance_replay_animation_to(4200.0)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier < 0.2)
	boss.reset_for_replay_seek()
	assert(boss.get_presentation_status().warden_phase == 0 and not boss._cracks[0].visible)
	var status: Dictionary = boss.get_presentation_status()
	print("[WardenV2Showcase] resources meshes=", status.mesh_count, " materials=", status.material_count, " triangles=", status.triangle_count, " effects=", status.preallocated_effect_mesh_count)
	print("[WardenV2Showcase] PASS ", size, " synthetic timeline; 5 poses, contact, bounded VFX, seek, pause, phase, exposure")
	scene.queue_free()
	await process_frame
	quit(0)


func _lowest_vertex(boss: Node3D, bone: String) -> float:
	var minimum := INF
	var owner: Node3D = boss._bones[bone]
	for child: Node in owner.get_children():
		if child is MeshInstance3D and child.mesh != null:
			var instance: MeshInstance3D = child
			for surface: int in range(instance.mesh.get_surface_count()):
				var arrays: Array = instance.mesh.surface_get_arrays(surface)
				for vertex: Vector3 in arrays[Mesh.ARRAY_VERTEX]:
					minimum = minf(minimum, boss.to_local(instance.to_global(vertex)).y)
	return minimum
