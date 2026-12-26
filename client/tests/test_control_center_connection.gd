extends SceneTree
## Native Godot probe. Never registers accounts or creates gameplay data.
## Optional credentials are supplied only through the process environment.

var _report: Dictionary = {"engine": Engine.get_version_info().string, "login": "not_requested", "websocket": "not_requested", "second_device": "not_tested", "public_status_metric_definition": "online_players in public /server/status counts authenticated users until token expiry; live socket presence is in admin Control Center metrics"}
var _network: Node
var _state: Node
var _chat: Node


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var config: Node = root.get_node("ServerConfig")
	var probe_profile: String = OS.get_environment("ARENA_SCC_PROBE_CONFIG")
	if probe_profile != "":
		config.set("_user_config_path", probe_profile)
		config.call("load_config")
	_network = root.get_node("NetworkManager")
	_state = root.get_node("AppState")
	_chat = root.get_node("ChatManager")
	_report["http_url"] = config.call("base_url")
	_report["ws_url"] = config.call("ws_base_url")
	_report["config_source"] = config.call("snapshot").get("config_path", "")
	var status: Dictionary = await _network.call("check_server_status", true)
	_report["http_status"] = status.get("_status_code", 0)
	_report["api_reachable"] = status.get("ok", false) and status.get("status") == "online" and status.has("combat_v2")
	if not _report.api_reachable:
		_finish(1)
		return
	var login_name: String = OS.get_environment("ARENA_SCC_PROBE_LOGIN")
	var password: String = OS.get_environment("ARENA_SCC_PROBE_PASSWORD")
	if login_name == "" or password == "":
		_finish(0)
		return
	var login: Dictionary = await _network.call("post_json", "/auth/login", {"login": login_name, "password": password})
	_report["login"] = "passed" if login.get("ok", false) else "failed"
	if not login.get("ok", false):
		_finish(1)
		return
	_state.call("store_tokens", str(login.get("access_token", "")), str(login.get("refresh_token", "")))
	var me: Dictionary = await _network.call("get_json", "/auth/me")
	_report["profile"] = "passed" if me.get("ok", false) else "failed"
	if not me.get("ok", false):
		_finish(1)
		return
	_state.call("consume_authenticated_me_response", me)
	_chat.call("connect_channel", "general")
	var deadline: int = Time.get_ticks_msec() + 10000
	while not _chat.call("is_connected_to_chat") and Time.get_ticks_msec() < deadline:
		await create_timer(0.05).timeout
	_report["websocket"] = "passed" if _chat.call("is_connected_to_chat") else "failed"
	var connected: Dictionary = await _network.call("check_server_status", true)
	_report["online_players_connected"] = connected.get("online_players", null)
	_write_report()
	print("[ControlCenterConnection] %s" % JSON.stringify(_report))
	var hold_text: String = OS.get_environment("ARENA_SCC_PROBE_HOLD_SECONDS")
	var hold: float = clampf(float(hold_text), 0.0, 300.0) if hold_text.is_valid_float() else 0.0
	if hold > 0.0:
		await create_timer(hold).timeout
	_chat.call("disconnect_current")
	_report["websocket_close_requested"] = true
	_state.call("clear_tokens")
	await create_timer(0.4).timeout
	var after: Dictionary = await _network.call("check_server_status", true)
	_report["online_players_after_disconnect"] = after.get("online_players", null)
	_report["disconnect_check"] = "passed" if after.get("ok", false) else "server_unavailable"
	_finish(0 if _report.websocket == "passed" and after.get("ok", false) else 1)


func _write_report() -> void:
	var path: String = OS.get_environment("ARENA_SCC_PROBE_REPORT")
	if path == "":
		path = ProjectSettings.globalize_path("res://../artifacts/server-control-center/godot-live-connection.json")
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file:
		file.store_string(JSON.stringify(_report, "\t") + "\n")
		file.close()


func _finish(code: int) -> void:
	_report["exit_code"] = code
	_write_report()
	print("[ControlCenterConnection] %s" % JSON.stringify(_report))
	quit(code)
