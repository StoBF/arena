extends SceneTree

const ServerConfigScript := preload("res://autoload/ServerConfig.gd")


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var exit_code: int = 0
	var config: Node = ServerConfigScript.new()

	if not _test_host_normalization(config):
		exit_code = 1
	elif not _test_routes_are_paths_only():
		exit_code = 1
	elif not _test_runtime_url_resolution():
		exit_code = 1

	if exit_code == 0:
		print("[ServerConfigNetworkTest] All tests passed.")
	config.free()
	quit(exit_code)


func _test_host_normalization(config: Node) -> bool:
	var ip_only: Dictionary = _normalize(config, "10.128.189.163")
	if not _expect(str(ip_only.get("host", "")) == "10.128.189.163", "Expected plain IP to remain unchanged."):
		return false
	if not _expect(int(ip_only.get("port", 0)) == 0, "Expected plain IP to have no extracted port."):
		return false

	var with_port: Dictionary = _normalize(config, "10.128.189.163:8081")
	if not _expect(str(with_port.get("host", "")) == "10.128.189.163", "Expected accidental :port to be removed from host."):
		return false
	if not _expect(int(with_port.get("port", 0)) == 8081, "Expected accidental :port to be extracted."):
		return false

	var with_scheme: Dictionary = _normalize(config, "https://10.128.189.163:8081/server/status")
	if not _expect(str(with_scheme.get("host", "")) == "10.128.189.163", "Expected scheme/path to be removed from host."):
		return false
	if not _expect(int(with_scheme.get("port", 0)) == 8081, "Expected port to be extracted after scheme removal."):
		return false

	var with_ws_scheme: Dictionary = _normalize(config, "ws://10.128.189.163:8081/ws/general")
	if not _expect(str(with_ws_scheme.get("host", "")) == "10.128.189.163", "Expected ws scheme/path to be removed from host."):
		return false
	return true


func _test_routes_are_paths_only() -> bool:
	var route_text: String = FileAccess.get_file_as_string("res://core/ApiRoutes.gd")
	if not _expect(route_text.find("BASE_URL") < 0, "ApiRoutes must not define BASE_URL."):
		return false
	if not _expect(route_text.find("WS_BASE_URL") < 0, "ApiRoutes must not define WS_BASE_URL."):
		return false
	if not _expect(route_text.find("http://10.") < 0, "ApiRoutes must not contain hardcoded HTTP host URLs."):
		return false
	if not _expect(route_text.find("ws://10.") < 0, "ApiRoutes must not contain hardcoded WS host URLs."):
		return false
	return true


func _test_runtime_url_resolution() -> bool:
	# This test controls its endpoint rather than depending on the developer's
	# personal res://config/dev.json or contacting a historical LAN address.
	var previous_override := OS.get_environment("ARENA_DEMO_CONFIG")
	var temporary_path := "user://runtime-url-test.json"
	var file := FileAccess.open(temporary_path, FileAccess.WRITE)
	file.store_string(JSON.stringify({"profile": "custom", "ip": "127.0.0.1", "http_port": 8766, "ws_port": 8766, "use_https": false}))
	file.close()
	OS.set_environment("ARENA_DEMO_CONFIG", ProjectSettings.globalize_path(temporary_path))
	var server_config: Node = get_root().get_node_or_null("ServerConfig")
	if not _expect(server_config != null, "ServerConfig autoload is required."):
		return false
	server_config.call("load_config")
	if not _expect(str(server_config.call("base_url")) == "http://127.0.0.1:8766", "Unexpected ServerConfig.base_url()."):
		return false
	if not _expect(str(server_config.call("ws_base_url")) == "ws://127.0.0.1:8766", "Unexpected ServerConfig.ws_base_url()."):
		return false

	var network_manager: Node = get_root().get_node_or_null("NetworkManager")
	if not _expect(network_manager != null, "NetworkManager autoload is required."):
		return false
	var register_url: String = str(network_manager.call("_resolve_url", "/auth/register"))
	if not _expect(register_url == "http://127.0.0.1:8766/auth/register", "NetworkManager resolved incorrect register URL: %s" % register_url):
		return false
	OS.set_environment("ARENA_DEMO_CONFIG", previous_override)
	server_config.call("load_config")
	return true


func _normalize(config: Node, value: String) -> Dictionary:
	var result: Variant = config.call("_normalize_host_value", value, "fallback.local")
	if result is Dictionary:
		return result as Dictionary
	return {}


func _expect(condition: bool, message: String) -> bool:
	if condition:
		return true
	push_error("[ServerConfigNetworkTest] %s" % message)
	return false
