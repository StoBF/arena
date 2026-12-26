extends SceneTree
## Only the explicitly selected disposable loopback installation. Uses Main,
## the real Login form, and the same command deck as a manually signed-in player.
var ui: Node
var app: Node
var shell: Node
var configuration: Node
var network: Node
var mode: String
var failed := false

func _initialize() -> void:
    boot.call_deferred()

func until(condition: Callable, timeout_ms := 60000) -> bool:
    var start := Time.get_ticks_msec()
    while not bool(condition.call()):
        if Time.get_ticks_msec() - start > timeout_ms or failed:
            return false
        await process_frame
    return true

func fail(reason: String) -> void:
    failed = true
    push_error("[LocalArena] " + reason)
    quit(2)

func scene_is(route: String) -> bool:
    return is_instance_valid(ui) and ui.get("_current_scene_name") == route and is_instance_valid(ui.get("_current_scene"))

func page() -> Node:
    return ui.get("_current_scene")

func boot() -> void:
    ui = root.get_node("UIManager")
    app = root.get_node("AppState")
    configuration = root.get_node("ServerConfig")
    network = root.get_node("NetworkManager")
    var close_marker := OS.get_environment("ARENA_LOCAL_CLOSE_MARKER")
    if not close_marker.is_empty():
        var watcher := Timer.new()
        watcher.wait_time = 1.0
        root.add_child(watcher)
        watcher.timeout.connect(func():
            if FileAccess.file_exists(close_marker):
                watcher.stop()
                ui.request_quit())
        watcher.start()
    mode = OS.get_environment("ARENA_LOCAL_MODE")
    var port := int(OS.get_environment("ARENA_LOCAL_PORT"))
    var origin := "http://127.0.0.1:%d" % port
    if not (mode in ["one_v_one", "five_v_five"]) or port < 49152 or configuration.base_url() != origin or not bool(configuration.snapshot().demo_override):
        fail("Refusing non-local server")
        return
    var path := OS.get_environment("ARENA_LOCAL_ACCOUNT")
    if not FileAccess.file_exists(path):
        fail("Missing local account")
        return
    var credentials: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not credentials is Dictionary or not credentials.has("id"):
        fail("Invalid local profile")
        return
    app.clear_tokens()
    var health: Dictionary = await network.get_json("/health/ready")
    if health.get("ready") != true or health.get("_status_code") != 200 or health.get("code") != "READY":
        fail("API not ready")
        return
    var window_size := root.size
    root.get_node("ClientSettings").set_display_settings(window_size, "windowed", false)
    shell = load("res://scenes/Main.tscn").instantiate()
    root.add_child(shell)
    if not await until(func(): return scene_is("Login")):
        fail("Login did not open")
        return
    if configuration.base_url() != origin:
        fail("Origin changed")
        return
    page().get("_login_field").text = str(credentials.email)
    page().get("_password_field").text = str(credentials.password)
    page().get("_login_btn").pressed.emit()
    if not await until(func(): return scene_is("PlayerHub") and app.is_logged_in()):
        fail("Login did not reach PlayerHub")
        return
    if app.user_id() != int(credentials.id) or configuration.base_url() != origin:
        fail("Wrong session or server")
        return
    credentials.clear()
    print("[LocalArena] authenticated hub ", app.user_id())
    await process_frame
    await hub_ready()

func hub_ready() -> void:
    var buttons: Dictionary = shell.get("_command_deck").get("_buttons")
    buttons["Arena"].pressed.emit()
    if not await until(func(): return scene_is("Arena")):
        fail("Arena did not open")
        return
    await process_frame
    await arena_opened()

func arena_opened() -> void:
    var name := "%OneVsOneBtn" if mode == "one_v_one" else "%FiveVsFiveBtn"
    var button: Button = page().get_node(name)
    if button.is_visible_in_tree() and not button.disabled:
        button.pressed.emit()
    print("[LocalArena] choose heroes and approach: ", mode)
