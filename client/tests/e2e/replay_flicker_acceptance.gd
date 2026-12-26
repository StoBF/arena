extends Node
## Explicit owned-loopback temporal acceptance. Never part of ordinary Main startup.

const EXPECTED_BATTLE := "984ba067-7211-5d2e-ad6b-b40699383e4c"
var _output := ""
var _config: Dictionary = {}
var _checks: Array[Dictionary] = []
var _marks: Array[Dictionary] = []
var _frames: Array[Dictionary] = []
var _peer: WebSocketPeer
var _message_received := false
var _message_marker := ""
var _main: Control
var _replay: Control
var _controller: Node
var _result: Dictionary = {}
var _dock_id := 0
var _result_redeliveries := 0

func _ready() -> void:
    call_deferred("_run")

func _process(_delta: float) -> void:
    if _peer != null:
        _peer.poll()

func _run() -> void:
    _output = OS.get_environment("ARENA_FLICKER_OUTPUT")
    var credentials_path := OS.get_environment("ARENA_FLICKER_LOGIN")
    if OS.get_environment("ARENA_FLICKER_ACCEPTANCE") != "true" or _output.is_empty() or credentials_path.is_empty() or ServerConfig.base_url() != "http://127.0.0.1:8778":
        push_error("Temporal acceptance requires its explicit owned-loopback launch.")
        get_tree().quit(2)
        return
    _config = JSON.parse_string(FileAccess.get_file_as_string(credentials_path))
    ClientSettings.set_display_settings(Vector2i(int(_config.width), int(_config.height)), "windowed", false)
    if not await _login(_config):
        _finish(3)
        return
    preload("res://scripts/arena/ArenaText.gd").set_locale("uk")
    _main = preload("res://scenes/Main.tscn").instantiate()
    get_tree().root.add_child(_main)
    DisplayServer.window_set_title("Hero Manager · Explicit Temporal Acceptance")
    _dock_id = UIManager.global_chat_dock.get_instance_id()
    await _wait_seconds(1.0)
    var result_deadline := Time.get_ticks_msec() + 30000
    while Time.get_ticks_msec() < result_deadline and _result.is_empty():
        await ChatManager.refresh_system_messages()
        for message: Dictionary in ChatManager.result_messages():
            if int(message.get("system_metadata", {}).get("room_id", 0)) == 1:
                _result = message
                break
        if _result.is_empty():
            await _wait_seconds(0.1)
    _check(not _result.is_empty(), "Authorized durable room1 result exists")
    if _result.is_empty():
        _finish(4)
        return
    if not await _open_replay():
        _finish(5)
        return
    var initial_size := Vector2i(int(_config.width), int(_config.height))
    _check(DisplayServer.window_get_size() == initial_size, "Initial native size matches this single profile")
    _check(float(_controller.get("_replay_speed")) == 0.75, "Replay retains default .75 presentation speed")
    _mark("full_playback_start")
    _controller.play()
    var playback_started := Time.get_ticks_msec()
    var last_frame := playback_started - 500
    var deadline := playback_started + 90000
    while Time.get_ticks_msec() < deadline and bool(_controller.get("_is_playing")):
        var elapsed := Time.get_ticks_msec() - playback_started
        if elapsed < 8000 and Time.get_ticks_msec() - last_frame >= 500:
            last_frame = Time.get_ticks_msec()
            await _capture("play-%02d" % _frames.size())
        await get_tree().process_frame
    _mark("full_playback_end")
    _check(not bool(_controller.get("_is_playing")), "Full recorded playback reaches its terminal state")
    _check(int(_controller.get("_applied_event_count")) == (_controller.get("_events") as Array).size(), "Every recorded event is applied exactly once before extra interactions")
    _check(int(_controller.get("_current_tick")) == int(_controller.get("_total_ticks")), "Full playback reaches final recorded tick")
    await _capture("terminal")

    _mark("pause_resume_seek_start")
    _controller.reset_replay()
    _controller.play()
    await _wait_seconds(1.5)
    _controller.pause()
    var paused_time := float(_controller.get("_playback_time_ms"))
    await _wait_seconds(1.5)
    _check(is_equal_approx(paused_time, float(_controller.get("_playback_time_ms"))), "Pause holds recorded replay time")
    _controller.play()
    await _wait_seconds(1.5)
    _check(float(_controller.get("_playback_time_ms")) > paused_time, "Resume advances recorded time")
    _controller.pause()
    var target := mini(200, (_controller.get("_events") as Array).size() - 1)
    _controller.seek_to_event_index(target)
    _check(int(_controller.get("_applied_event_count")) == target + 1, "Seek applies requested recorded event index")
    _mark("pause_resume_seek_end")

    await _peer_message()
    _mark("durable_result_redelivery_start")
    var event_id := str(_result.system_metadata.event_id)
    ChatManager.battle_result_received.connect(_on_result_redelivery)
    _main.get("_result_notice").hide()
    ChatManager._system_seen.erase(event_id)
    var redelivery_deadline := Time.get_ticks_msec() + 15000
    while Time.get_ticks_msec() < redelivery_deadline and _result_redeliveries == 0:
        await ChatManager.refresh_system_messages()
        await _wait_seconds(0.1)
    _check(_result_redeliveries > 0 and bool(_main.get("_result_notice").visible), "Existing real durable result redelivery displays its notification")
    _check(UIManager.global_chat_dock.get_instance_id() == _dock_id, "Chat instance survives result and replay updates")
    _mark("durable_result_redelivery_end")

    _mark("intentional_resize_start")
    var other_size := Vector2i(1920, 1080) if initial_size.x == 1366 else Vector2i(1366, 768)
    ClientSettings.set_display_settings(other_size, "windowed")
    await _wait_seconds(2.0)
    var settled := _geometry()
    await _wait_seconds(2.0)
    _check(_geometry() == settled, "Intentional resize remains geometrically settled for two seconds")
    _check(DisplayServer.window_get_size() == other_size, "Explicit other resolution remains applied")
    _check(UIManager.global_chat_dock.size == Vector2(360, 240), "Chat dimensions stay360x240 after intentional resize")
    ClientSettings.set_display_settings(initial_size, "windowed")
    await _wait_seconds(2.0)
    _mark("intentional_resize_end")

    _mark("exit_reopen_start")
    var old_page_id := _replay.get_instance_id()
    _replay._on_exit_replay_pressed()
    await _wait_seconds(1.0)
    _check(UIManager._current_scene_name == "PlayerHub", "Replay exit returns to ordinary hub")
    if await _open_replay():
        _check(_replay.get_instance_id() != old_page_id, "Explicit reopen creates a new viewer only after navigation")
        _check(UIManager.global_chat_dock.get_instance_id() == _dock_id, "Reopen preserves the application chat instance")
        _controller.play()
        await _wait_seconds(2.0)
        _controller.pause()
        await _capture("reopened")
    else:
        _check(false, "Explicit reopen loads same recorded battle")
    _mark("exit_reopen_end")
    _finish(0)

func _login(credentials: Dictionary) -> bool:
    var response: Dictionary = await NetworkManager.post_json("/auth/login", {"login": credentials.login, "password": credentials.password})
    if not response.get("ok", false):
        _check(false, "Owned loopback authentication")
        return false
    AppState.store_tokens(str(response.access_token), str(response.refresh_token))
    var me: Dictionary = await NetworkManager.get_json("/auth/me")
    AppState.consume_authenticated_me_response(me)
    return bool(me.get("ok", false))

func _open_replay() -> bool:
    await ChatManager.open_result_replay(_result.system_metadata)
    var deadline := Time.get_ticks_msec() + 30000
    while Time.get_ticks_msec() < deadline:
        if UIManager._current_scene_name == "CombatReplay":
            var page: Node = UIManager._current_scene
            var controller: Node = page.get("_controller")
            if controller != null and not (controller.get("_events") as Array).is_empty():
                _replay = page
                _controller = controller
                var package: Dictionary = controller.get("_replay_package")
                var battle := str(package.get("manifest", {}).get("battle_uuid", ""))
                _check(battle == EXPECTED_BATTLE, "Same persisted battle identity")
                var public_package: Dictionary = {}
                for key: String in ["ok", "manifest", "initial_state", "events", "checkpoints", "summary", "world_bounds_cm", "warnings"]:
                    if package.has(key):
                        public_package[key] = package[key]
                var package_file := FileAccess.open(_output.path_join("resolved-public-replay-package.json"), FileAccess.WRITE)
                package_file.store_string(JSON.stringify(public_package))
                await _wait_seconds(1.0)
                _mark("viewer_ready")
                return battle == EXPECTED_BATTLE
        await _wait_seconds(0.1)
    return false

func _peer_message() -> void:
    _mark("real_peer_chat_start")
    _message_marker = "Temporal acceptance " + str(Time.get_ticks_usec())
    ChatManager.message_received.connect(_on_message)
    var response: Dictionary = await NetworkManager.post_json("/auth/login", {"login": _config.peer.login, "password": _config.peer.password})
    if response.get("ok", false):
        _peer = WebSocketPeer.new()
        var error := _peer.connect_to_url(ServerConfig.ws_endpoint(ApiRoutes.WS_GENERAL) + "?token=" + str(response.access_token))
        var deadline := Time.get_ticks_msec() + 10000
        while error == OK and Time.get_ticks_msec() < deadline and _peer.get_ready_state() == WebSocketPeer.STATE_CONNECTING:
            await _wait_seconds(0.05)
        if error == OK and _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
            _peer.send_text(_message_marker)
            deadline = Time.get_ticks_msec() + 10000
            while Time.get_ticks_msec() < deadline and not _message_received:
                await _wait_seconds(0.05)
    _check(_message_received, "Real peer websocket message arrives while viewer is open")
    if _peer != null:
        _peer.close()
        _peer = null
    _mark("real_peer_chat_end")

func _on_message(channel: String, data: Dictionary) -> void:
    if channel == "general" and str(data.get("text", "")) == _message_marker:
        _message_received = true

func _on_result_redelivery(message: Dictionary) -> void:
    if message.get("system_metadata", {}).get("event_id") == _result.system_metadata.event_id:
        _result_redeliveries += 1

func _wait_seconds(seconds: float) -> void:
    await get_tree().create_timer(seconds).timeout

func _geometry() -> Dictionary:
    var dock: Control = UIManager.global_chat_dock
    return {"native": str(DisplayServer.window_get_size()), "root": str(get_tree().root.size), "content": str((_main.get_node("Viewport") as Control).get_global_rect()), "chat": str(dock.get_global_rect()), "replay": str((_replay.get("_arena_surface") as Control).get_global_rect()), "viewport": str((_replay.get("_arena_viewport") as SubViewport).size)}

func _mark(tag: String) -> void:
    var row: Dictionary = {"tag": tag, "monotonic_us": Time.get_ticks_usec(), "process_frame": Engine.get_process_frames(), "draw_frame": Engine.get_frames_drawn(), "native_size": str(DisplayServer.window_get_size())}
    if is_instance_valid(_controller):
        row["replay_time_ms"] = _controller.get("_playback_time_ms")
        row["tick"] = _controller.get("_current_tick")
    _marks.append(row)
    print("[FlickerAcceptance] " + tag)

func _capture(tag: String) -> void:
    await RenderingServer.frame_post_draw
    var image := get_viewport().get_texture().get_image()
    var path := _output.path_join(tag + ".png")
    var error := image.save_png(path)
    var row: Dictionary = {"tag": tag, "path": tag + ".png", "monotonic_us": Time.get_ticks_usec(), "draw_frame": Engine.get_frames_drawn(), "replay_time_ms": _controller.get("_playback_time_ms"), "tick": _controller.get("_current_tick"), "geometry": _geometry(), "png_error": error}
    var viewport: SubViewport = _replay.get("_arena_viewport")
    var camera := viewport.get_camera_3d()
    var arena: Node = _replay.get("_arena_3d")
    if arena != null:
        row["requested_camera_distance"] = arena.get("camera_distance")
        row["requested_camera_height"] = arena.get("camera_height")
        row["requested_camera_angle"] = arena.get("camera_angle")
        row["presentation_focus"] = arena.get("_last_presentation_focus")
        row["camera_focus_position"] = str(arena.get("_camera_focus_position"))
    if camera != null:
        row["camera_id"] = camera.get_instance_id()
        row["camera_global_transform"] = str(camera.global_transform)
        row["camera_local_transform"] = str(camera.transform)
    _frames.append(row)

func _check(passed: bool, detail: String) -> void:
    _checks.append({"passed": passed, "detail": detail})
    print("[FlickerAcceptance] CHECK " + str(passed) + " " + detail)

func _finish(code: int) -> void:
    var trace := get_tree().get_first_node_in_group("replay_temporal_trace")
    if trace != null:
        trace.flush()
        trace.save_recent_frames(_output.path_join("frame-samples.json"))
    var failures := _checks.filter(func(row: Dictionary) -> bool: return not row.passed).size()
    var file := FileAccess.open(_output.path_join("acceptance.json"), FileAccess.WRITE)
    file.store_string(JSON.stringify({"launch": "explicit controlled acceptance scene; API/component actions; engine viewport frame sequence, not OS video", "battle_uuid": EXPECTED_BATTLE, "profile_resolution": [int(_config.width), int(_config.height)], "rendering_method": RenderingServer.get_current_rendering_method(), "rendering_driver": RenderingServer.get_current_rendering_driver_name(), "checks": _checks, "failures": failures, "marks": _marks, "frames": _frames}, "\t"))
    print("[FlickerAcceptance] COMPLETE checks=%d failures=%d" % [_checks.size(), failures])
    get_tree().quit(code if code != 0 else (1 if failures > 0 else 0))
