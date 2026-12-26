extends SceneTree
## Render real UIManager routes with isolated offline identity. No mutations.
const Words := preload("res://scripts/arena/ArenaText.gd")
var phase := "baseline"
var captures: Array = []

func _initialize() -> void:
	call_deferred("run")

func run() -> void:
	var args := OS.get_cmdline_user_args()
	if not args.is_empty(): phase = args[0]
	var output := "res://../artifacts/orbital-circuit/" + phase + "/"
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(output))
	root.size = Vector2i(1366, 768)
	var app := root.get_node("AppState")
	var network := root.get_node("NetworkManager")
	var navigation := root.get_node("UIManager")
	network._auth_state = "recovering"
	network._refresh_retry_after = 2147483647
	var manager: Node = load("res://tests/test_hub_chat_binding.gd").CounterChat.new()
	root.add_child(manager)
	var shell: Control = load("res://scenes/Main.tscn").instantiate()
	shell.set_script(load("res://tests/closed_upgrade_shell_probe.gd"))
	shell.chat_manager = manager
	root.add_child(shell)
	for dimensions in [Vector2i(1366,768),Vector2i(1920,1080)]:
		root.size = dimensions
		Words.set_locale("uk")
		for route in ["Login","Register","PlayerHub","Hero","DeletedHeroes","Generate","Arena","Warehouse","Auction","Medical","Settings","CombatReplay"]:
			if route in ["Login","Register"]:
				app.clear_tokens()
			else:
				app.store_tokens("offline-layout-only", "offline-layout-only")
				app.set_user({"id":7,"nickname":"Тестовий пілот / layout fixture","balance":1000})
			shell._update_application_space(app.user_id())
			var started := Time.get_ticks_usec()
			var texture_before := Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)
			navigation.navigate_to(route)
			shell._conceal_legacy_navigation()
			for frame in range(12): await process_frame
			await RenderingServer.frame_post_draw
			var ready_ms := (Time.get_ticks_usec()-started)/1000.0
			var texture_after := Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)
			var file := "%s-%dx%d.png" % [route,dimensions.x,dimensions.y]
			var err := root.get_texture().get_image().save_png(output+file)
			if err != OK:
				push_error("Capture failed: " + file)
				quit(2)
				return
			captures.append({"route":route,"width":dimensions.x,"height":dimensions.y,"file":file,"data":"offline isolated fixture; actual route", "navigation_to_frame_ms":ready_ms, "texture_memory_before_bytes":texture_before, "texture_memory_after_bytes":texture_after})
			print("CAPTURE ",file)
			if route == "Warehouse":
				var page: Control = navigation._current_scene
				page._show_recipe_modal({"id":1, "name":"UI FIXTURE / Resonance token", "craft_time_sec":60, "grade":1, "resources":[{"item_template_id":2,"quantity":3,"item_template":{"name":"Alloy / fixture"}}]})
				assert(page.get_node("OrbitalBackdrop")._route == "Forge" and page._modal_overlay.visible)
				for frame in range(6): await process_frame
				await RenderingServer.frame_post_draw
				var forge_file := "Forge-fixture-%dx%d.png" % [dimensions.x,dimensions.y]
				assert(root.get_texture().get_image().save_png(output+forge_file) == OK)
				page._hide_recipe_modal()
				assert(page.get_node("OrbitalBackdrop")._route == "Warehouse")
				print("CAPTURE ",forge_file)
	var manifest := FileAccess.open(output+"coverage.json",FileAccess.WRITE)
	manifest.store_string(JSON.stringify(captures,"\t"))
	manifest.close()
	quit(0)
