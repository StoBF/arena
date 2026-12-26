extends SceneTree
## Scripted real-client journey against an explicit owned UNIT loopback API.
## Account registration is an API setup action; all navigation after it uses
## the production Login form and the authenticated shell's button signals.

var out := ""
var steps: Array = []
var nav: Node
var app: Node
var shell: Control

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	out = OS.get_environment("ARENA_ORBITAL_RUN")
	var server := root.get_node("ServerConfig")
	if server.base_url() != "http://127.0.0.1:18766" or out.is_empty():
		fail("Explicit loopback API is required")
		return
	var login := OS.get_environment("ARENA_ORBITAL_LOGIN")
	var password := OS.get_environment("ARENA_ORBITAL_PASSWORD")
	var network := root.get_node("NetworkManager")
	var registered: Dictionary = await network.post_json("/auth/register", {"email": login + "@example.com", "nickname": login, "password": password})
	if not registered.get("ok", false):
		fail("Disposable account registration failed: " + str(registered.get("error", "unknown")))
		return
	steps.append({"step":"synthetic_account_registered", "via":"real API", "user_id":registered.get("id")})
	app = root.get_node("AppState")
	app.clear_tokens()
	nav = root.get_node("UIManager")
	shell = load("res://scenes/Main.tscn").instantiate()
	root.add_child(shell)
	if not await _wait_route("Login"):
		fail("Login route did not open")
		return
	for size: Vector2i in [Vector2i(1366,768), Vector2i(1920,1080)]:
		root.size = size
		await _capture("login", size)
	var form: Node = nav._current_scene
	form._login_field.text = login
	form._password_field.text = password
	form._login_btn.pressed.emit()
	if not await _wait_route("PlayerHub") or not app.is_logged_in():
		fail("Production login form did not reach authenticated Hub")
		return
	steps.append({"step":"login_form_to_hub", "authenticated":true, "user_id":app.user_id()})
	for size: Vector2i in [Vector2i(1366,768), Vector2i(1920,1080)]:
		root.size = size
		if not await _visit("PlayerHub", size): return
		if not await _visit("Arena", size): return
		var arena: Node = nav._current_scene
		arena._one_vs_one_btn.pressed.emit()
		await create_timer(1.5).timeout
		await _capture("arena-1v1-list", size)
		steps.append({"step":"arena_1v1", "state":int(arena._current_state), "size":str(size)})
		if not await _visit("PlayerHub", size): return
		if not await _visit("Warehouse", size): return
		var warehouse: Node = nav._current_scene
		var start := Time.get_ticks_msec()
		while not warehouse._equipment_state_known and Time.get_ticks_msec() - start < 20000:
			await create_timer(0.2).timeout
		if not warehouse._equipment_state_known:
			fail("Warehouse API state did not load")
			return
		await _capture("warehouse-loaded", size)
		var recipes: int = warehouse._recipe_list.item_count
		if recipes > 0:
			warehouse._recipe_list.item_selected.emit(0)
			await _capture("forge-real-recipe", size)
			steps.append({"step":"forge_real_recipe", "loaded_recipe_count":recipes, "modal_visible":warehouse._modal_overlay.visible, "size":str(size)})
		else:
			steps.append({"step":"forge_real_recipe", "loaded_recipe_count":0, "gap":"UNIT catalog has no selectable recipe", "size":str(size)})
		if not await _visit("Auction", size): return
		await create_timer(1.5).timeout
		await _capture("auction-loaded", size)
	var file := FileAccess.open(out.path_join("journey.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify({"api":"real app routes; background workers disabled to preserve UNIT fixtures", "client":"production Main and Login; scripted button signals, not manual OS input", "steps":steps}, "\t"))
	file.close()
	quit(0)

func _wait_route(route: String) -> bool:
	var start := Time.get_ticks_msec()
	while Time.get_ticks_msec() - start < 30000:
		if nav._current_scene_name == route and is_instance_valid(nav._current_scene):
			await create_timer(1.2).timeout
			return true
		await create_timer(0.1).timeout
	return false

func _visit(route: String, size: Vector2i) -> bool:
	if nav._current_scene_name != route:
		var deck: Node = shell._command_deck
		if not deck._buttons.has(route):
			fail("Shell has no route button for " + route)
			return false
		deck._buttons[route].pressed.emit()
		if not await _wait_route(route):
			fail("Route did not open: " + route)
			return false
	await _capture(route.to_lower(), size)
	steps.append({"step":"route", "route":route, "size":str(size)})
	return true

func _capture(label: String, size: Vector2i) -> void:
	for frame in range(5): await process_frame
	await RenderingServer.frame_post_draw
	var filename := "%s-%dx%d.png" % [label, size.x, size.y]
	if root.get_texture().get_image().save_png(out.path_join(filename)) != OK:
		fail("Capture failed: " + filename)
	print("CAPTURE ", filename)

func fail(message: String) -> void:
	push_error("[OrbitalLiveJourney] " + message)
	var file := FileAccess.open(out.path_join("failure.json"), FileAccess.WRITE)
	if file:
		file.store_string(JSON.stringify({"error":message, "steps":steps}, "\t"))
	quit(2)
