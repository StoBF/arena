extends SceneTree
## Localized replay status on the actual version-gated 3D visual.
const Language := preload("res://scripts/arena/ArenaText.gd")
const OUT := "res://../artifacts/warden-v2-showcase/status-locales-final/"

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	root.size = Vector2i(1366, 768)
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(OUT))
	var scene := Node3D.new()
	root.add_child(scene)
	var environment := WorldEnvironment.new()
	environment.environment = Environment.new()
	environment.environment.background_mode = Environment.BG_COLOR
	environment.environment.background_color = Color("515962")
	environment.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.environment.ambient_light_color = Color("d8e6ff")
	environment.environment.ambient_light_energy = 0.85
	scene.add_child(environment)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-35, -30, 0)
	light.light_energy = 1.6
	scene.add_child(light)
	var ground := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(20, 20)
	ground.mesh = plane
	var ground_mat := StandardMaterial3D.new()
	ground_mat.albedo_color = Color("474c54")
	ground.material_override = ground_mat
	scene.add_child(ground)
	var camera := Camera3D.new()
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 4.7
	camera.position = Vector3(-3, 2.9, -8)
	scene.add_child(camera)
	camera.look_at(Vector3(0, 1.9, 0))
	camera.current = true
	var snapshot := {"combatant_id": "warden:status-test", "team_id": "boss", "max_hp": 100, "starting_hp": 100, "snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2", "presentation_boss_key": "raid_boss.vault_warden_v2"}}
	# Dynamic load after autoload initialization in --script mode.
	var view: Variant = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	view.set_initial_snapshot(snapshot)
	scene.add_child(view)
	view.configure_from_snapshot(snapshot)
	var boss: Variant = view._hero_visual
	assert(boss.get_presentation_status().visual_key == "raid_boss.vault_warden_v2")
	view.set_warden_state(1, 1000.0, 2000.0)
	view.set_replay_time(999.0)
	assert(not boss._core_status_label.visible)
	view.set_replay_time(1000.0)
	assert(boss._core_status_label.visible)
	var saved_locale: String = Language.locale
	var expected := {"en": "Core exposed", "uk": "Ядро відкрите", "pl": "Rdzeń odsłonięty"}
	for locale: String in ["en", "uk", "pl"]:
		Language.locale = locale
		view.set_replay_time(1500.0)
		assert(boss._core_status_label.visible and boss._core_status_label.text == expected[locale])
		await process_frame
		await RenderingServer.frame_post_draw
		assert(root.get_texture().get_image().save_png(OUT + locale + ".png") == OK)
		print("[WardenCoreStatus] locale=", locale, " text=", boss._core_status_label.text)
	Language.locale = saved_locale
	view.set_replay_time(1999.0)
	assert(boss._core_status_label.visible)
	view.set_replay_time(2000.0)
	assert(not boss._core_status_label.visible)
	view.set_replay_time(1500.0)
	assert(boss._core_status_label.visible)
	boss.reset_for_replay_seek()
	assert(not boss._core_status_label.visible)
	view.set_warden_state(2, 1000.0, 2000.0)
	view.set_replay_time(1500.0)
	assert(boss._core_status_label.visible)
	view.set_hp(0, 100)
	view.set_runtime_state("dead")
	assert(not boss._core_status_label.visible)
	var legacy_snapshot: Dictionary = snapshot.duplicate(true)
	legacy_snapshot.snapshot_diagnostics.content_revision = "mvp-vault-warden-r1"
	legacy_snapshot.snapshot_diagnostics.presentation_boss_key = "raid_boss.oscar_creature_v1"
	var legacy: Variant = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	legacy.set_initial_snapshot(legacy_snapshot)
	scene.add_child(legacy)
	legacy.configure_from_snapshot(legacy_snapshot)
	assert(legacy._hero_visual.get_presentation_status().visual_key == "raid_boss.vault_warden_v1")
	assert(legacy._hero_visual.find_child("CoreExposedStatus", true, false) == null)
	print("[WardenCoreStatus] PASS locale/start/end/seek/reset/death/r1")
	scene.free()
	await process_frame
	quit(0)
