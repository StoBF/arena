extends SceneTree
const Text := preload("res://scripts/arena/ArenaText.gd")
var label := "before"
func _initialize() -> void:
	call_deferred("run")
func run() -> void:
	var args := OS.get_cmdline_user_args()
	if not args.is_empty(): label = args[0]
	root.size = Vector2i(1366, 768)
	root.get_node("AppState").set_user({"id": 7, "nickname": "Pilot", "balance": 1000})
	var heroes: Array = []
	for i in range(10):
		heroes.append({"id": 10+i, "name": ["Олександр Довгий Позивний", "Astra", "Maksymilian Niezwyciężony", "Kira", "Ion"][i%5], "owner_id": 7 if i < 5 else 8, "primary_role": "STRIKER", "available_for_gameplay": true, "stats": {"health": 120, "stamina": 90, "defense": 20, "speed": 12}, "equipment": [], "skills": [{"name": "Pulse"}]})
	root.get_node("HeroManager")._heroes = heroes.slice(0,5)
	var scene = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	root.add_child(scene)
	scene._mode = "five_v_five"
	scene._selected_room_id = 77
	scene._current_room = {"id":77, "mode":"five_v_five", "status":"planning", "team_a_ids":[7], "team_b_ids":[8], "team_a_hero_ids":[10,11,12,13,14], "team_b_hero_ids":[15,16,17,18,19], "team_a_heroes":heroes.slice(0,5), "team_b_heroes":heroes.slice(5,10), "ready_a":[7], "ready_b":[], "planning_ends_at":"2026-11-22T15:00:00"}
	scene._sync_selected_roster_from_room(scene._current_room)
	scene._sync_readiness_from_room(scene._current_room)
	scene._set_state(scene.ArenaState.ROOM_VIEW)
	var out := "res://../artifacts/closed-upgrade/visual/"
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(out))
	for resolution in [Vector2i(1366,768), Vector2i(1920,1080)]:
		root.size = resolution
		for locale in (["uk"] if label == "before" else ["en","uk","pl"]):
			Text.locale = locale
			scene._localize_arena()
			scene._render_room_view()
			for frame in range(6): await process_frame
			await RenderingServer.frame_post_draw
			var path := out + "%s-%s-%dx%d.png" % [label,locale,resolution.x,resolution.y]
			assert(root.get_texture().get_image().save_png(path) == OK)
			print("CAPTURE ",path)
	scene.queue_free()
	await process_frame
	quit(0)
