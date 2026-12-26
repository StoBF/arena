extends SceneTree
## Synthetic, in-engine replay-clock pose showcase; not live battle evidence.
var folder := "res://../artifacts/navigation-locomotion-showcase"
func _initialize() -> void:
 call_deferred("_run")
func frame(name: String) -> void:
 await process_frame
 await RenderingServer.frame_post_draw
 var err := root.get_texture().get_image().save_png(folder + "/" + name + ".png")
 if err != OK:
  push_error("capture failed " + str(err))
func _run() -> void:
 var large := "large" in OS.get_cmdline_user_args()
 root.size = Vector2i(1920,1080) if large else Vector2i(1366,768)
 DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(folder))
 var world := Node3D.new()
 root.add_child(world)
 var camera := Camera3D.new()
 world.add_child(camera)
 camera.position = Vector3(5,5,10)
 camera.look_at(Vector3(0,1,0),Vector3.UP)
 camera.projection = Camera3D.PROJECTION_ORTHOGONAL
 camera.size = 8.0
 camera.current = true
 var light := DirectionalLight3D.new()
 light.rotation_degrees = Vector3(-50,-30,0)
 light.light_energy = 1.3
 world.add_child(light)
 var floor := MeshInstance3D.new()
 var floor_mesh := PlaneMesh.new()
 floor_mesh.size = Vector2(30,30)
 floor.mesh = floor_mesh
 var mat := StandardMaterial3D.new()
 mat.albedo_color = Color(0.18,0.20,0.23)
 floor.material_override = mat
 world.add_child(floor)
 var visual_script: Variant = load("res://scripts/combat_replay/ReplayCombatant3D.gd")
 var hero: Variant = visual_script.new()
 var boss: Variant = visual_script.new()
 var hs := {"combatant_id":"hero", "team_id":"a", "max_hp":100, "starting_hp":100,"spawn_x_cm":-250,"spawn_z_cm":0}
 var bs := {"combatant_id":"boss", "team_id":"boss", "max_hp":100, "starting_hp":100, "spawn_x_cm":100,"spawn_z_cm":0,"snapshot_diagnostics":{"actor_type":"raid_boss","canonical_boss_code":"mvp_vault_warden","content_revision":"mvp-vault-warden-r2","presentation_boss_key":"raid_boss.vault_warden_v2"}}
 hero.set_initial_snapshot(hs)
 boss.set_initial_snapshot(bs)
 world.add_child(hero)
 world.add_child(boss)
 hero.configure_from_snapshot(hs)
 boss.configure_from_snapshot(bs)
 assert(not hero._hero_visual.get_visual_status().uses_fallback)
 assert(boss.is_warden_v2())
 hero.set_replay_time(1000)
 boss.set_replay_time(1000)
 hero.move_to_world_position(Vector2(-90,0),1000,1000)
 boss.move_to_world_position(Vector2(260,0),1000,1000)
 var prefix := ("1920x1080" if large else "1366x768") + "-"
 for pose in [{"name":"walk-a","ms":1125.0},{"name":"walk-b","ms":1375.0},{"name":"walk-c","ms":1625.0},{"name":"walk-d","ms":1875.0}]:
  hero.set_replay_time(pose.ms)
  boss.set_replay_time(pose.ms)
  await frame(prefix + pose.name)
 hero.set_replay_time(2000)
 boss.set_replay_time(2000)
 hero.set_facing(90)
 boss.set_facing(90)
 await frame(prefix + "turn-stop")
 var traversal := {"traversal_id":"showcase", "link_id":"demo", "from":{"x":-90,"z":0}, "landing":{"x":70,"z":0}, "start_tick":20, "landing_tick":28, "arc_height_cm":80}
 hero.begin_traversal(traversal, 100.0)
 hero.move_to_world_position(Vector2(70,0),2000,800)
 for pose in [{"name":"jump-takeoff","ms":2050.0},{"name":"jump-airborne","ms":2400.0},{"name":"jump-landing","ms":2750.0}]:
  hero.set_replay_time(pose.ms)
  await frame(prefix + pose.name)
 hero.set_replay_time(2800)
 hero.finish_traversal({"traversal_id":"showcase","landing":{"x":70,"z":0},"recovery_until_tick":30},100.0,false)
 await frame(prefix + "jump-grounded")
 print("[LocomotionShowcase] PASS synthetic frames=9 resolution=", root.size)
 world.free()
 quit(0)
