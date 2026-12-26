extends SceneTree

const Config := preload("res://autoload/ServerConfig.gd")
var checks: int = 0
var failures: int = 0


func _initialize() -> void:
	_run.call_deferred()


func _check(condition: bool, message: String) -> void:
	checks += 1
	if not condition:
		failures += 1
		push_error("[ServerConnectionSettings] " + message)


func _write(path: String, data: Variant) -> void:
	var file := FileAccess.open(path, FileAccess.WRITE)
	_check(file != null, "fixture is writable")
	if file:
		file.store_string(JSON.stringify(data))
		file.close()


func _run() -> void:
	var previous_demo: String = OS.get_environment("ARENA_DEMO_CONFIG")
	OS.set_environment("ARENA_DEMO_CONFIG", "")
	var path: String = ProjectSettings.globalize_path("res://../artifacts/server-control-center/test-connection-%d.json" % OS.get_process_id())
	var demo_path: String = path + ".demo"
	var original_dev_hash: String = FileAccess.get_sha256("res://config/dev.json")
	var config := Config.new()
	config.set("_user_config_path", path)
	for invalid: String in ["", "192.168.1.2:8081", "ftp://arena:8081", "http://user:secret@arena:8081", "http://arena:8081/auth/login", "http://arena:8081?token=secret", "http://0.0.0.0:8081", "http://255.255.255.255:8081", "http://999.1.1.1:8081", "http://224.1.1.1:8081", "http://arena:0", "http://arena:65536"]:
		_check(not config.parse_server_url(invalid).get("ok", false), "reject invalid URL " + invalid)
	var parsed: Dictionary = config.parse_server_url("https://arena.example:8443/")
	_check(parsed.get("ok", false) and parsed.get("http_port") == 8443 and parsed.get("ws_port") == 8443 and parsed.get("use_https"), "HTTPS origin maps to matching WSS")
	_check(config.parse_server_url("https://arena.example").get("http_port") == 443, "standard HTTPS port")
	var first: Dictionary = config.save_connection_url("http://192.168.1.42:8081")
	_check(first.get("ok", false), "first per-user settings saved")
	_check(config.base_url() == "http://192.168.1.42:8081" and config.ws_base_url() == "ws://192.168.1.42:8081", "HTTP and WS use one override")
	_check(config.snapshot().get("user_override", false) and config.snapshot().get("config_path") == path, "effective source visible")
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	data["unrelated_setting"] = {"preserved": true}
	data["host"] = "stale.invalid"
	_write(path, data)
	var second: Dictionary = config.save_connection_url("https://arena.example:8443")
	_check(second.get("ok", false), "atomic replacement of existing configuration works on Windows")
	_check(FileAccess.file_exists(str(second.get("backup_path", ""))), "replacement keeps backup")
	data = JSON.parse_string(FileAccess.get_file_as_string(path))
	_check(data.get("unrelated_setting", {}).get("preserved", false), "unrelated settings preserved")
	_check(not data.has("host") and config.base_url() == "https://arena.example:8443", "obsolete host alias cannot shadow selected IP")
	_check(config.ws_endpoint("/battle/room/ws/7") == "wss://arena.example:8443/battle/room/ws/7", "battle socket derives same target")
	_write(demo_path, {"profile": "custom", "ip": "127.0.0.1", "http_port": 8766, "ws_port": 8766, "use_https": false})
	OS.set_environment("ARENA_DEMO_CONFIG", demo_path)
	config.load_config()
	_check(config.base_url() == "http://127.0.0.1:8766", "explicit demo overrides personal address")
	_check(not config.save_connection_url("http://192.168.1.1:8081").get("ok", false), "demo cannot rewrite normal profile")
	_write(demo_path, {"profile": "custom", "ip": "192.168.1.1", "http_port": 8766, "ws_port": 8766, "use_https": false})
	config.load_config()
	_check(config.base_url() == "http://127.0.0.1:1", "invalid demo remains disabled")
	OS.set_environment("ARENA_DEMO_CONFIG", "")
	_write(path, ["invalid root"])
	config.load_config()
	_check(config.base_url() == "http://127.0.0.1:1" and not config.snapshot().get("override_error", "").is_empty(), "invalid personal override fails closed")
	var recovered: Dictionary = config.save_connection_url("http://127.0.0.1:8766")
	_check(recovered.get("ok", false), "settings can repair invalid personal JSON with backup")
	_check(FileAccess.get_sha256("res://config/dev.json") == original_dev_hash, "personal edits never rewrite project defaults")
	var network: Node = root.get_node("NetworkManager")
	var state: Node = root.get_node("AppState")
	state.call("store_tokens", "fixture-access", "fixture-refresh")
	var headers: PackedStringArray = network.call("_auth_headers", false, "http://unrelated.invalid:8081/server/status")
	_check(not str(headers).contains("fixture-access"), "cross-origin diagnostics receive no account token")
	var runtime: Node = root.get_node("ServerConfig")
	headers = network.call("_auth_headers", false, runtime.call("base_url") + "/auth/me")
	_check(str(headers).contains("fixture-access"), "same-origin API retains auth")
	runtime.emit_signal("connection_changed")
	_check(state.call("access_token") == "", "server change clears account credentials")
	var dialog_script: Script = load("res://scenes/auth/NetworkSettingsDialog.gd")
	_check(dialog_script != null and dialog_script.can_instantiate(), "network settings script compiles")
	if dialog_script != null and dialog_script.can_instantiate():
		var dialog: Window = dialog_script.new()
		root.add_child(dialog)
		_check(not dialog.visible, "network dialog stays closed until explicit click")
		_check(dialog.get("_address") is LineEdit and dialog.get("_save") is Button, "network dialog builds its controls")
		dialog.queue_free()
	var login_script: Script = load("res://scenes/auth/LoginScene.gd")
	_check(login_script != null and login_script.can_instantiate(), "login screen with settings entry compiles")
	for file_path: String in [path, demo_path, str(second.get("backup_path", "")), str(recovered.get("backup_path", ""))]:
		if file_path != "" and FileAccess.file_exists(file_path):
			DirAccess.remove_absolute(file_path)
	OS.set_environment("ARENA_DEMO_CONFIG", previous_demo)
	config.free()
	await process_frame
	print("[ServerConnectionSettings] checks=%d failures=%d" % [checks, failures])
	quit(1 if failures else 0)
