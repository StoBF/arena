extends Node
## Runtime server endpoint configuration.
## Network settings are intentionally separate from ClientSettings display prefs.

const CONFIG_PATH := "res://config/dev.json"
const USER_CONFIG_PATH := "user://server_connection.json"
const DEFAULT_PROFILE := "local"
const DEFAULT_IP := "10.163.134.163"
const DEFAULT_HTTP_PORT := 8081
const DEFAULT_WS_PORT := 8081
const DEFAULT_USE_HTTPS := false
const DEFAULT_STATUS_ENDPOINT := "/server/status"

var _loaded: bool = false
var _config_loaded_from_file: bool = false
var _profile: String = DEFAULT_PROFILE
var _ip: String = DEFAULT_IP
var _http_port: int = DEFAULT_HTTP_PORT
var _ws_port: int = DEFAULT_WS_PORT
var _use_https: bool = DEFAULT_USE_HTTPS
var _status_endpoint: String = DEFAULT_STATUS_ENDPOINT
var _config_path: String = CONFIG_PATH
var _demo_override: bool = false
var _demo_config_error: String = ""
var _user_override: bool = false
var _override_error: String = ""
var _user_config_path: String = USER_CONFIG_PATH

signal connection_changed


func _ready() -> void:
	load_config()


func load_config() -> void:
	_reset_defaults()
	var demo_path := OS.get_environment("ARENA_DEMO_CONFIG").strip_edges()
	if demo_path != "":
		_demo_override = true
		_config_path = demo_path
	elif FileAccess.file_exists(_user_config_path):
		_user_override = true
		_config_path = _user_config_path
	if not FileAccess.file_exists(_config_path):
		if _demo_override:
			_reject_demo_config("Demo configuration file is missing.")
			return
		push_warning("[ServerConfig] Config file missing: %s. Using defaults." % CONFIG_PATH)
		_loaded = true
		_log_config()
		return

	var text: String = FileAccess.get_file_as_string(_config_path)
	var json: JSON = JSON.new()
	var err: int = json.parse(text)
	if err != OK:
		if _user_override:
			_reject_user_config("Збережена адреса сервера має пошкоджений JSON. Відкрийте налаштування мережі.")
			return
		if _demo_override:
			_reject_demo_config("Demo configuration is not valid JSON.")
			return
		push_warning("[ServerConfig] Failed to parse %s err=%d line=%d. Using defaults." % [
			CONFIG_PATH,
			err,
			json.get_error_line(),
		])
		_loaded = true
		_log_config()
		return

	if not (json.data is Dictionary):
		if _user_override:
			_reject_user_config("Збережена адреса сервера має бути JSON-об’єктом.")
			return
		if _demo_override:
			_reject_demo_config("Demo configuration must be an object.")
			return
		push_warning("[ServerConfig] %s root is not a JSON object. Using defaults." % CONFIG_PATH)
		_loaded = true
		_log_config()
		return

	var data: Dictionary = json.data as Dictionary
	if _user_override:
		var validation: Dictionary = _validate_user_config(data)
		if not validation.get("ok", false):
			_reject_user_config(str(validation.get("error", "Некоректна адреса сервера.")))
			return
	if _demo_override:
		# An explicit demo must never fall back to a saved personal/LAN server.
		# The launcher writes this separate file; res://config/dev.json is untouched.
		if str(data.get("profile", "")) != "custom" or str(data.get("ip", "")) != "127.0.0.1" or data.get("use_https", true) != false or data.has("profiles"):
			_reject_demo_config("Demo endpoint must explicitly use the loopback custom profile.")
			return
		if _sanitize_port_value(data.get("http_port"), 0) == 0 or _sanitize_port_value(data.get("ws_port"), 0) == 0:
			_reject_demo_config("Demo endpoint requires explicit valid HTTP and WebSocket ports.")
			return
	_profile = str(data.get("profile", DEFAULT_PROFILE)).strip_edges().to_lower()
	if not _profile in ["local", "lan", "custom"]:
		push_warning("[ServerConfig] Unknown profile '%s'; using local." % _profile)
		_profile = DEFAULT_PROFILE
	var profiles: Dictionary = data.get("profiles", {}) as Dictionary
	var profile_data: Dictionary = profiles.get(_profile, {}) as Dictionary
	if profile_data.is_empty():
		# Backward-compatible custom configuration for existing deployments.
		profile_data = data
	var selected_host: String = str(profile_data.get("ip", _ip)) if _user_override else str(profile_data.get("host", profile_data.get("ip", _ip)))
	var host_result: Dictionary = _normalize_host_value(selected_host, DEFAULT_IP)
	_ip = str(host_result.get("host", DEFAULT_IP))
	var extracted_port: int = int(host_result.get("port", 0))
	var fallback_http_port: int = extracted_port if extracted_port > 0 else DEFAULT_HTTP_PORT
	var fallback_ws_port: int = extracted_port if extracted_port > 0 else DEFAULT_WS_PORT
	_http_port = _sanitize_port_value(profile_data.get("http_port", null), fallback_http_port)
	_ws_port = _sanitize_port_value(profile_data.get("ws_port", null), fallback_ws_port)
	_use_https = _parse_bool(profile_data.get("use_https", _use_https), DEFAULT_USE_HTTPS)
	_status_endpoint = _sanitize_endpoint(str(data.get("status_endpoint", _status_endpoint)))
	_config_loaded_from_file = true
	_loaded = true
	if bool(host_result.get("changed", false)):
		var port_text: String = " extracted_port=%d" % extracted_port if extracted_port > 0 else ""
		push_warning("[ServerConfig] Normalized ip from '%s' to '%s'.%s Keep client/config/dev.json ip as host only." % [
			str(host_result.get("original", "")),
			_ip,
			port_text,
		])
	_log_config()


func is_loaded_from_file() -> bool:
	if not _loaded:
		load_config()
	return _config_loaded_from_file


func base_url() -> String:
	if not _loaded:
		load_config()
	var scheme: String = "https" if _use_https else "http"
	return "%s://%s:%d" % [scheme, _ip, _http_port]


func ws_base_url() -> String:
	if not _loaded:
		load_config()
	var scheme: String = "wss" if _use_https else "ws"
	return "%s://%s:%d" % [scheme, _ip, _ws_port]


func http_endpoint(endpoint: String) -> String:
	return base_url() + _sanitize_endpoint(endpoint)


func ws_endpoint(endpoint: String) -> String:
	return ws_base_url() + _sanitize_endpoint(endpoint)


func status_endpoint() -> String:
	if not _loaded:
		load_config()
	return _status_endpoint


func status_url() -> String:
	return http_endpoint(status_endpoint())


func snapshot() -> Dictionary:
	if not _loaded:
		load_config()
	return {
		"profile": _profile,
		"config_path": _config_path,
		"demo_override": _demo_override,
		"demo_config_error": _demo_config_error,
		"user_override": _user_override,
		"override_error": _override_error,
		"user_config_path": ProjectSettings.globalize_path(_user_config_path),
		"loaded_from_file": _config_loaded_from_file,
		"ip": _ip,
		"http_port": _http_port,
		"ws_port": _ws_port,
		"use_https": _use_https,
		"base_url": base_url(),
		"ws_base_url": ws_base_url(),
		"status_endpoint": _status_endpoint,
	}


func _reset_defaults() -> void:
	_loaded = false
	_config_loaded_from_file = false
	_profile = DEFAULT_PROFILE
	_ip = DEFAULT_IP
	_http_port = DEFAULT_HTTP_PORT
	_ws_port = DEFAULT_WS_PORT
	_use_https = DEFAULT_USE_HTTPS
	_status_endpoint = DEFAULT_STATUS_ENDPOINT
	_config_path = CONFIG_PATH
	_demo_override = false
	_demo_config_error = ""
	_user_override = false
	_override_error = ""


func parse_server_url(value: String) -> Dictionary:
	# One origin only: credentials, routes, queries and fragments are never saved.
	var expression := RegEx.new()
	expression.compile("^(https?)://([A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)(?::([0-9]{1,5}))?/?$")
	var match_result: RegExMatch = expression.search(value.strip_edges())
	if match_result == null:
		return {"ok": false, "error": "Введіть http://IP:порт або https://hostname:порт без шляху, пароля чи параметрів."}
	var host: String = match_result.get_string(2).to_lower()
	if host in ["0.0.0.0", "255.255.255.255"] or host.contains(".."):
		return {"ok": false, "error": "Вкажіть адресу сервера, а не адресу прив’язки чи широкомовну адресу."}
	var numeric_host: bool = host.replace(".", "").is_valid_int()
	if numeric_host and (not host.is_valid_ip_address() or int(host.get_slice(".", 0)) == 0 or int(host.get_slice(".", 0)) >= 224):
		return {"ok": false, "error": "Некоректна IPv4-адреса сервера."}
	var tls: bool = match_result.get_string(1) == "https"
	var port_text: String = match_result.get_string(3)
	var port: int = (443 if tls else 80) if port_text == "" else int(port_text)
	if port < 1 or port > 65535:
		return {"ok": false, "error": "Порт має бути від 1 до 65535."}
	return {"ok": true, "profile": "custom", "ip": host, "http_port": port, "ws_port": port, "use_https": tls, "status_endpoint": DEFAULT_STATUS_ENDPOINT}


func _validate_user_config(data: Dictionary) -> Dictionary:
	if data.has("profiles") or str(data.get("profile", "")) != "custom" or not data.get("use_https") is bool:
		return {"ok": false, "error": "Профіль з’єднання має містити custom, ip, http_port, ws_port та use_https."}
	var host: String = str(data.get("ip", ""))
	var http_port: int = _sanitize_port_value(data.get("http_port"), 0)
	var ws_port: int = _sanitize_port_value(data.get("ws_port"), 0)
	var parsed: Dictionary = parse_server_url("%s://%s:%d" % ["https" if data.get("use_https") else "http", host, http_port])
	if not parsed.get("ok", false) or ws_port == 0:
		return {"ok": false, "error": "Профіль з’єднання має некоректну адресу або порт."}
	return {"ok": true}


func save_connection_url(value: String) -> Dictionary:
	if not _loaded:
		load_config()
	if _demo_override:
		return {"ok": false, "error": "Адресою демо керує окремий запуск. Закрийте демо, щоб змінити звичайне з’єднання."}
	var parsed: Dictionary = parse_server_url(value)
	if not parsed.get("ok", false):
		return parsed
	var target: String = ProjectSettings.globalize_path(_user_config_path)
	var data: Dictionary = {}
	var backup: String = ""
	if FileAccess.file_exists(target):
		var existing: Variant = JSON.parse_string(FileAccess.get_file_as_string(target))
		if existing is Dictionary:
			data = existing.duplicate(true)
		backup = target + ".backup-" + str(int(Time.get_unix_time_from_system())) + "-" + str(Time.get_ticks_usec())
		if DirAccess.copy_absolute(target, backup) != OK:
			return {"ok": false, "error": "Не вдалося створити резервну копію налаштувань."}
	for key: String in parsed:
		if key != "ok":
			data[key] = parsed[key]
	# Runtime override is deliberately flat and cannot select an old profile.
	data.erase("profiles")
	data.erase("host")
	var temporary: String = target + ".tmp-" + str(OS.get_process_id())
	var file := FileAccess.open(temporary, FileAccess.WRITE)
	if file == null:
		return {"ok": false, "error": "Не вдалося записати налаштування: %s" % error_string(FileAccess.get_open_error())}
	file.store_string(JSON.stringify(data, "\t") + "\n")
	file.flush()
	var write_error: Error = file.get_error()
	file.close()
	if write_error != OK:
		DirAccess.remove_absolute(temporary)
		return {"ok": false, "error": "Помилка запису налаштувань: %s" % error_string(write_error)}
	var rename_error: Error = DirAccess.rename_absolute(temporary, target)
	if rename_error != OK:
		DirAccess.remove_absolute(temporary)
		return {"ok": false, "error": "Не вдалося атомарно зберегти адресу: %s" % error_string(rename_error)}
	load_config()
	if not _override_error.is_empty() or not _user_override:
		return {"ok": false, "error": "Збережений профіль не завантажився: " + _override_error}
	connection_changed.emit()
	return {"ok": true, "base_url": base_url(), "ws_base_url": ws_base_url(), "config_path": target, "backup_path": backup}


func _reject_user_config(reason: String) -> void:
	_override_error = reason
	_profile = "custom"
	_ip = "127.0.0.1"
	_http_port = 1
	_ws_port = 1
	_loaded = true
	push_warning("[ServerConfig] " + reason + " Connection disabled.")


func _reject_demo_config(reason: String) -> void:
	_demo_config_error = reason
	_profile = "custom"
	_ip = "127.0.0.1"
	_http_port = 1
	_ws_port = 1
	_loaded = true
	push_error("[ServerConfig] " + reason + " Demo connection disabled.")


func _normalize_host_value(value: String, fallback_host: String) -> Dictionary:
	var original: String = value.strip_edges()
	var normalized: String = original
	var changed: bool = false
	var extracted_port: int = 0

	if normalized == "":
		return {
			"original": original,
			"host": fallback_host,
			"port": extracted_port,
			"changed": true,
		}

	var lower: String = normalized.to_lower()
	for scheme: String in ["http://", "https://", "ws://", "wss://"]:
		if lower.begins_with(scheme):
			normalized = normalized.substr(scheme.length())
			changed = true
			break

	var cut_index: int = normalized.length()
	for delimiter: String in ["/", "?", "#"]:
		var index: int = normalized.find(delimiter)
		if index >= 0:
			cut_index = min(cut_index, index)
	if cut_index < normalized.length():
		normalized = normalized.substr(0, cut_index)
		changed = true

	normalized = normalized.strip_edges()
	var first_colon: int = normalized.find(":")
	var last_colon: int = normalized.rfind(":")
	if first_colon > 0 and first_colon == last_colon:
		var port_text: String = normalized.substr(last_colon + 1).strip_edges()
		if port_text.is_valid_int():
			extracted_port = int(port_text)
			normalized = normalized.substr(0, last_colon).strip_edges()
			changed = true

	if normalized == "":
		normalized = fallback_host
		changed = true

	if normalized != original:
		changed = true

	return {
		"original": original,
		"host": normalized,
		"port": _sanitize_port(extracted_port, 0),
		"changed": changed,
	}


func _sanitize_port_value(value: Variant, fallback: int) -> int:
	if value == null:
		return fallback
	if value is int:
		return _sanitize_port(int(value), fallback)
	if value is float:
		return _sanitize_port(int(value), fallback)
	var text: String = str(value).strip_edges()
	if text.is_valid_int():
		return _sanitize_port(int(text), fallback)
	return fallback


func _sanitize_port(value: int, fallback: int) -> int:
	if value <= 0 or value > 65535:
		return fallback
	return value


func _sanitize_endpoint(value: String) -> String:
	var normalized: String = value.strip_edges()
	if normalized == "":
		return DEFAULT_STATUS_ENDPOINT
	if not normalized.begins_with("/"):
		normalized = "/" + normalized
	return normalized


func _parse_bool(value: Variant, fallback: bool) -> bool:
	if value is bool:
		return value
	if value is int:
		return int(value) != 0
	var text: String = str(value).strip_edges().to_lower()
	if text in ["1", "true", "yes", "on"]:
		return true
	if text in ["0", "false", "no", "off"]:
		return false
	return fallback


func _log_config() -> void:
	var address_label: String = "loopback" if _ip in ["127.0.0.1", "localhost", "::1"] else "configured"
	print("[ServerConfig] profile=%s loaded_from_file=%s path=%s address=%s http_port=%d ws_port=%d tls=%s" % [
		_profile,
		str(_config_loaded_from_file),
		_config_path,
		address_label,
		_http_port,
		_ws_port,
		str(_use_https),
	])
