extends Node
## HTTP client for contract-aligned server communication.
## Creates per-request HTTPRequest nodes to support concurrent calls.
## Injects Authorization header automatically when tokens are available.

const REQUEST_TIMEOUT_SECONDS := 30.0
const STATUS_CHECK_COOLDOWN_MSEC := 10000
const REFRESH_PAUSE_MSEC := 5000
const REFRESH_PAUSE_LIMIT_MSEC := 30000
const OFFLINE_PAUSE_MSEC := 1000
const OFFLINE_PAUSE_LIMIT_MSEC := 15000

signal session_recovery_changed(state: String, message: String)
signal recovery_finished()
signal connection_restored()
var _refresh_flight: Dictionary = {}
var _auth_state: String = "authenticated"
var _auth_message: String = ""
var _refresh_retry_after: int = 0 # 0: no further attempt is planned
var _refresh_failures: int = 0
var _offline_until: int = 0
var _offline_failures: int = 0

var _next_request_id: int = 1
var _active_requests: Dictionary = {}
var _status_check_in_flight: bool = false
var _last_status_check_msec: int = 0
var _last_status_result: Dictionary = {}


func _ready() -> void:
	ServerConfig.connection_changed.connect(_on_server_connection_changed)
	AppState.tokens_changed.connect(_on_tokens_changed)
	print("[NetworkManager] Ready base_url=%s server_config_loaded=%s" % [
		_resolved_base_url(),
		str(ServerConfig.is_loaded_from_file()),
	])


func _on_server_connection_changed() -> void:
	# Credentials and cached health belong to the old server origin.
	AppState.clear_tokens()
	_last_status_result.clear()
	_last_status_check_msec = 0


func post_json(path: String, body: Dictionary, extra_headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await _request_json("POST", path, body, extra_headers)


func get_json(path: String, extra_headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await _request_json("GET", path, {}, extra_headers)


func put_json(path: String, body: Dictionary, extra_headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await _request_json("PUT", path, body, extra_headers)


func get_json_for_node(path: String, recipient: Node, method_name: String, context: Dictionary = {}) -> void:
	# This autoload owns the await, rather than a page that navigation can free.
	# A weak recipient keeps late responses from retaining or calling old pages.
	var target: WeakRef = weakref(recipient)
	var result := await get_json(path)
	var current := target.get_ref() as Node
	if is_instance_valid(current) and current.is_inside_tree() and not current.is_queued_for_deletion():
		current.call(method_name, result, context)


func _on_tokens_changed() -> void:
	_refresh_retry_after = 0
	_refresh_failures = 0
	if AppState.access_token() != "":
		_set_auth_state("authenticated", "")


func _process(_delta: float) -> void:
	# A renewal that failed for lack of a connection continues by itself.
	if _refresh_retry_after > 0 and _auth_state == "recovering" and Time.get_ticks_msec() >= _refresh_retry_after:
		refresh_auth_tokens()


func protected_session_available() -> bool:
	return AppState.access_token() != "" and _auth_state == "authenticated"


## Periodic reads ask this; the player's own actions never wait for it.
func polling_allowed() -> bool:
	return protected_session_available() and not connection_pause()


func connection_pause() -> bool:
	return Time.get_ticks_msec() < _offline_until


func _note_connection(result: Dictionary) -> void:
	if int(result.get("_status_code", 0)) not in [0, 502, 504]:
		var was_offline := _offline_failures > 0
		_offline_failures = 0
		_offline_until = 0
		if was_offline:
			connection_restored.emit()
	elif Time.get_ticks_msec() >= _offline_until:
		# Requests that fail during the same pause count as one failure.
		_offline_until = Time.get_ticks_msec() + mini(OFFLINE_PAUSE_LIMIT_MSEC, OFFLINE_PAUSE_MSEC << mini(_offline_failures, 5))
		_offline_failures += 1


func _set_auth_state(state: String, message: String) -> void:
	if state == _auth_state and message == _auth_message:
		return # Every caller of a lost login ends here; announce it once.
	_auth_message = message
	_auth_state = state
	session_recovery_changed.emit(state, message)


func _session_error(message: String, stale: bool = false) -> Dictionary:
	return {"ok": false, "error": message, "_status_code": 0,
		"_stale_session": stale, "_auth_state": _auth_state}


func refresh_auth_tokens() -> Dictionary:
	var epoch: int = AppState.session_epoch()
	if not _refresh_flight.is_empty() and int(_refresh_flight.epoch) == epoch and not bool(_refresh_flight.complete):
		var joined: Dictionary = _refresh_flight
		while not bool(joined.complete):
			await recovery_finished
		return joined.result
	if Time.get_ticks_msec() < _refresh_retry_after:
		return _session_error("Session recovery is temporarily unavailable. Retry shortly.")
	var credential: String = AppState.refresh_token()
	if credential == "":
		# A late signal of an ended login must not disturb a login in progress.
		if AppState.access_token() != "":
			AppState.clear_tokens()
		_set_auth_state("sign_in_required", "Sign in again to continue. Your committed rooms are retained.")
		return _session_error("Sign in again to continue.")
	var flight: Dictionary = {"epoch": epoch, "complete": false, "result": {}}
	_refresh_flight = flight
	_set_auth_state("recovering", "Restoring session?")
	var result: Dictionary = {}
	for attempt: int in range(3):
		if epoch != AppState.session_epoch() or credential != AppState.refresh_token():
			result = _session_error("Session changed. Ignore the previous response.", true)
			break
		# Native Godot explicitly uses the supported JSON credential contract.
		# Refresh bypasses authorization interception and is never recursive.
		result = await _dispatch_json("POST", ApiRoutes.AUTH_REFRESH, {"refresh_token": credential})
		if epoch != AppState.session_epoch() or credential != AppState.refresh_token():
			result = _session_error("Session changed. Ignore the previous response.", true)
			break
		var status: int = int(result.get("_status_code", 0))
		if bool(result.get("ok", false)) and str(result.get("access_token", "")) != "":
			AppState.store_tokens(str(result.access_token), str(result.get("refresh_token", credential)), true)
			_set_auth_state("authenticated", "")
			break
		if status in [400, 401]:
			AppState.clear_tokens()
			_set_auth_state("sign_in_required", "Sign in again to continue. Your committed rooms are retained.")
			break
		if attempt < 2:
			await get_tree().create_timer(0.5 * pow(3.0, attempt)).timeout
	if epoch == AppState.session_epoch() and _auth_state == "recovering":
		_refresh_retry_after = Time.get_ticks_msec() + mini(REFRESH_PAUSE_LIMIT_MSEC, REFRESH_PAUSE_MSEC << mini(_refresh_failures, 5))
		_refresh_failures += 1
		_set_auth_state("recovering", "Unable to restore session. Check the connection and retry.")
	flight.result = result
	flight.complete = true
	recovery_finished.emit()
	return result


func delete_json(path: String, extra_headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await _request_json("DELETE", path, {}, extra_headers)


func check_server_status(force: bool = false) -> Dictionary:
	var now_msec: int = Time.get_ticks_msec()
	if _status_check_in_flight and not force:
		print("[NetworkManager] STATUS_CHECK skipped reason=in_flight url=%s" % ServerConfig.status_url())
		return {
			"ok": false,
			"_skipped": true,
			"error": "Server status check already in flight.",
			"_url": ServerConfig.status_url(),
		}
	if not force and not _last_status_result.is_empty() and now_msec - _last_status_check_msec < STATUS_CHECK_COOLDOWN_MSEC:
		var cached: Dictionary = _last_status_result.duplicate(true)
		cached["_cached"] = true
		print("[NetworkManager] STATUS_CHECK cached url=%s ok=%s age_ms=%d" % [
			str(cached.get("_url", ServerConfig.status_url())),
			str(cached.get("ok", false)),
			now_msec - _last_status_check_msec,
		])
		return cached

	_status_check_in_flight = true
	var endpoint: String = ServerConfig.status_endpoint()
	var requested_url: String = ServerConfig.status_url()
	var result: Dictionary = await get_json(endpoint)
	if requested_url == ServerConfig.status_url():
		_last_status_result = result.duplicate(true)
	_last_status_check_msec = Time.get_ticks_msec()
	_status_check_in_flight = false
	return result


func run_connectivity_diagnostics() -> Array[Dictionary]:
	var urls: Array[String] = _diagnostic_status_urls()
	var results: Array[Dictionary] = []
	print("[NetworkManager] CONNECTIVITY_DIAGNOSTICS start candidates=%s" % str(urls))
	for url: String in urls:
		print("[NetworkManager] CONNECTIVITY_DIAGNOSTICS probing url=%s" % url)
		var result: Dictionary = await _request_json("GET", url)
		results.append({
			"url": url,
			"ok": bool(result.get("ok", false)),
			"status": int(result.get("_status_code", 0)),
			"result": int(result.get("_request_result", -1)),
			"result_name": str(result.get("_request_result_name", "")),
			"error": str(result.get("error", "")),
		})
	print("[NetworkManager] CONNECTIVITY_DIAGNOSTICS complete results=%s" % JSON.stringify(results))
	return results


func _is_protected_url(path: String) -> bool:
	var url: String = _resolve_url(_normalize_endpoint(path))
	if not _same_server_origin(url):
		return false
	var endpoint: String = url.trim_prefix(ServerConfig.base_url()).split("?")[0].trim_suffix("/")
	return endpoint not in ["/auth/login", "/auth/register", "/auth/refresh", "/auth/google-login", "/server/status", "/health", "/health/ready", "/health/live", "/openapi.json"]


func _request_json(method_name: String, path: String, body: Dictionary = {}, extra_headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	var epoch: int = AppState.session_epoch()
	var protected: bool = _is_protected_url(path)
	if protected and AppState.access_token() == "":
		_set_auth_state("sign_in_required", "Sign in again to continue. Your committed rooms are retained.")
		return _session_error("Sign in again to continue.")
	if protected and _auth_state == "recovering":
		var recovered: Dictionary = await refresh_auth_tokens()
		if not bool(recovered.get("ok", false)):
			return recovered
	if epoch != AppState.session_epoch():
		return _session_error("Session changed. Ignore the previous response.", true)
	var dispatched_token: String = AppState.access_token()
	var result: Dictionary = await _dispatch_json(method_name, path, body, extra_headers)
	if epoch != AppState.session_epoch():
		return _session_error("Session changed. Ignore the previous response.", true)
	if protected:
		_note_connection(result)
	if not protected or int(result.get("_status_code", 0)) != 401:
		return result
	if dispatched_token == AppState.access_token():
		var recovery: Dictionary = await refresh_auth_tokens()
		if not bool(recovery.get("ok", false)):
			return recovery
	if epoch != AppState.session_epoch():
		return _session_error("Session changed. Ignore the previous response.", true)
	# Only reads are replayed automatically. Mutations reconcile through their
	# existing operation receipts; uncertain delivery is never blindly repeated.
	if method_name != "GET":
		result["error"] = "Session restored. Check this operation's status before retrying."
		result["_auth_recovered"] = true
		return result
	result = await _dispatch_json(method_name, path, body, extra_headers)
	if epoch != AppState.session_epoch():
		return _session_error("Session changed. Ignore the previous response.", true)
	if int(result.get("_status_code", 0)) == 401:
		AppState.clear_tokens()
		_set_auth_state("sign_in_required", "Sign in again to continue. Your committed rooms are retained.")
	return result


func _dispatch_json(
	method_name: String,
	path: String,
	body: Dictionary = {},
	extra_headers: PackedStringArray = PackedStringArray(),
) -> Dictionary:
	var request_id: int = _allocate_request_id()
	var http: HTTPRequest = HTTPRequest.new()
	http.name = "HTTPRequest_%d" % request_id
	http.timeout = REQUEST_TIMEOUT_SECONDS
	# Godot polls HTTPClient without blocking the scene tree. A separate node
	# per request retains concurrency. Threaded requests stalled native Windows
	# UI delivery in the measured graphical journey; request timeout is unchanged.
	http.use_threads = false
	add_child(http)

	var endpoint: String = _normalize_endpoint(path)
	var url: String = _resolve_url(endpoint)
	var origin_at_start: String = ServerConfig.base_url()
	var json_body: String = ""
	var method: int = _method_constant(method_name)
	if method in [HTTPClient.METHOD_POST, HTTPClient.METHOD_PUT]:
		json_body = JSON.stringify(body)
	var headers: PackedStringArray = _auth_headers(json_body != "", url)
	for header: String in extra_headers:
		if not header.to_lower().begins_with("authorization:"):
			headers.append(header)

	_active_requests[request_id] = {
		"method": method_name,
		"endpoint": endpoint,
		"url": url,
		"started_msec": Time.get_ticks_msec(),
	}
	_log_request(request_id, method_name, endpoint, url, headers, json_body, http)

	var request_error: int = http.request(url, headers, method, json_body)
	if request_error != OK:
		_log_request_start_error(request_id, method_name, endpoint, url, request_error, http)
		_active_requests.erase(request_id)
		http.queue_free()
		return {
			"ok": false,
			"error": "Request failed before send (%s)" % _error_name(request_error),
			"_request_error": request_error,
			"_request_error_name": _error_name(request_error),
			"_request_id": request_id,
			"_status_code": 0,
			"_url": url,
		}

	var result: Array = await http.request_completed
	var parsed: Dictionary = _parse_response(result, request_id, method_name, endpoint, url, http)
	if origin_at_start != ServerConfig.base_url():
		# An in-flight response must not authenticate the user on a newly chosen server.
		parsed = {"ok": false, "error": "Адресу сервера змінено. Повторіть запит.", "_url": url, "_status_code": 0}
	_active_requests.erase(request_id)
	http.queue_free()
	return parsed


func _auth_headers(has_body: bool, url: String = "") -> PackedStringArray:
	var headers: PackedStringArray = PackedStringArray(["Accept: application/json"])
	if has_body:
		headers.append("Content-Type: application/json")
	var token: String = AppState.access_token()
	if token != "" and (url == "" or _same_server_origin(url)):
		headers.append("Authorization: Bearer %s" % token)
	return headers


func _same_server_origin(url: String) -> bool:
	var origin: String = ServerConfig.base_url()
	return url == origin or url.begins_with(origin + "/")


func _resolved_base_url() -> String:
	return ServerConfig.base_url()


func _resolve_url(endpoint: String) -> String:
	if endpoint.begins_with("http://") or endpoint.begins_with("https://"):
		return endpoint
	return ServerConfig.http_endpoint(endpoint)


func _normalize_endpoint(path: String) -> String:
	var endpoint: String = path.strip_edges()
	if endpoint == "":
		return "/"
	if endpoint.begins_with("http://") or endpoint.begins_with("https://"):
		return endpoint
	if not endpoint.begins_with("/"):
		return "/" + endpoint
	return endpoint


func _method_constant(method_name: String) -> int:
	match method_name.to_upper():
		"POST":
			return HTTPClient.METHOD_POST
		"PUT":
			return HTTPClient.METHOD_PUT
		"DELETE":
			return HTTPClient.METHOD_DELETE
		_:
			return HTTPClient.METHOD_GET


func _format_fastapi_detail(detail: Variant) -> String:
	## FastAPI: detail may be a string, or a list of validation error dicts (422).
	if detail == null:
		return ""
	if detail is String:
		return detail
	if detail is Dictionary:
		return str(detail.get("message", detail.get("code", JSON.stringify(detail))))
	if detail is Array:
		var parts: PackedStringArray = PackedStringArray()
		for item: Variant in detail:
			if item is Dictionary:
				var d: Dictionary = item
				if d.has("msg"):
					parts.append(str(d["msg"]))
				else:
					parts.append(JSON.stringify(d))
			else:
				parts.append(str(item))
		return ", ".join(parts)
	return str(detail)


func _parse_response(
	result: Array,
	request_id: int,
	method_name: String,
	endpoint: String,
	url: String,
	http: HTTPRequest,
) -> Dictionary:
	var request_result: int = int(result[0]) if result.size() > 0 else -1
	var status_code: int = int(result[1]) if result.size() > 1 else 0
	var response_headers: PackedStringArray = result[2] if result.size() > 2 and result[2] is PackedStringArray else PackedStringArray()
	var body_bytes: PackedByteArray = result[3] if result.size() > 3 and result[3] is PackedByteArray else PackedByteArray()
	var body_str: String = body_bytes.get_string_from_utf8()
	var body_for_log: String = _redact_json_text(body_str) if OS.is_debug_build() and bool(ProjectSettings.get_setting("arena/debug/network_bodies", false)) else "<omitted>"

	var parsed: Variant = null
	if body_str != "":
		var json: JSON = JSON.new()
		if json.parse(body_str) == OK:
			parsed = json.data

	var ok: bool = request_result == HTTPRequest.RESULT_SUCCESS and status_code >= 200 and status_code < 300
	var duration_ms: int = 0
	if _active_requests.has(request_id):
		var active: Dictionary = _active_requests[request_id] as Dictionary
		duration_ms = Time.get_ticks_msec() - int(active.get("started_msec", Time.get_ticks_msec()))
	print("[NetworkManager] RESPONSE #%d method=%s endpoint=%s url=%s status=%d ok=%s result=%d result_name=%s duration_ms=%d headers=%s body=%s" % [
		request_id,
		method_name,
		_redact_url(endpoint),
		_redact_url(url),
		status_code,
		str(ok),
		request_result,
		_http_result_name(request_result),
		duration_ms,
		_format_headers_for_log(response_headers),
		body_for_log,
	])
	if status_code == 0 or request_result != HTTPRequest.RESULT_SUCCESS:
		_log_status_zero_diagnostics(request_id, method_name, endpoint, url, request_result, http)

	if parsed is Dictionary:
		var parsed_dict: Dictionary = (parsed as Dictionary).duplicate(true)
		parsed_dict["ok"] = ok
		parsed_dict["_status_code"] = status_code
		parsed_dict["_request_result"] = request_result
		parsed_dict["_request_result_name"] = _http_result_name(request_result)
		parsed_dict["_request_id"] = request_id
		parsed_dict["_url"] = url
		if not ok and parsed_dict.has("detail"):
			var detail: Variant = parsed_dict["detail"]
			if status_code == 422 and detail is Array:
				var arr: Array = detail
				if arr.size() > 0 and arr[0] is Dictionary and (arr[0] as Dictionary).has("msg"):
					parsed_dict["error"] = str((arr[0] as Dictionary)["msg"])
				else:
					parsed_dict["error"] = _format_fastapi_detail(detail)
			else:
				parsed_dict["error"] = _format_fastapi_detail(detail)
		if not ok and not parsed_dict.has("error"):
			parsed_dict["error"] = _fallback_error(status_code, request_result, body_str)
		return parsed_dict

	if parsed is Array:
		return {
			"ok": ok,
			"_status_code": status_code,
			"_request_result": request_result,
			"_request_result_name": _http_result_name(request_result),
			"_request_id": request_id,
			"_url": url,
			"items": parsed,
			"error": "" if ok else _fallback_error(status_code, request_result, body_str),
		}

	return {
		"ok": ok,
		"_status_code": status_code,
		"_request_result": request_result,
		"_request_result_name": _http_result_name(request_result),
		"_request_id": request_id,
		"_url": url,
		"_raw": body_str,
		"error": "" if ok else _fallback_error(status_code, request_result, body_str),
	}


func _fallback_error(status_code: int, request_result: int, body_str: String) -> String:
	if body_str.strip_edges() != "":
		return body_str
	if status_code == 0:
		return "No HTTP response from server (%s)." % _http_result_name(request_result)
	return "HTTP %d" % status_code


func _log_request(
	request_id: int,
	method_name: String,
	endpoint: String,
	url: String,
	headers: PackedStringArray,
	json_body: String,
	http: HTTPRequest,
) -> void:
	print("[NetworkManager] REQUEST #%d method=%s endpoint=%s url=%s base_url=%s timeout=%.1f use_threads=%s headers=%s body=%s node_exists=%s inside_tree=%s active_requests=%s" % [
		request_id,
		method_name,
		_redact_url(endpoint),
		_redact_url(url),
		_resolved_base_url(),
		http.timeout,
		str(http.use_threads),
		_format_headers_for_log(headers),
		_redact_json_text(json_body) if OS.is_debug_build() and bool(ProjectSettings.get_setting("arena/debug/network_bodies", false)) else "<omitted>",
		str(http != null),
		str(http != null and http.is_inside_tree()),
		str(_active_requests.keys()),
	])


func _log_request_start_error(
	request_id: int,
	method_name: String,
	endpoint: String,
	url: String,
	err: int,
	http: HTTPRequest,
) -> void:
	print("[NetworkManager] REQUEST_START_ERROR #%d method=%s endpoint=%s url=%s base_url=%s err=%d err_name=%s node_exists=%s inside_tree=%s" % [
		request_id,
		method_name,
		_redact_url(endpoint),
		_redact_url(url),
		_resolved_base_url(),
		err,
		_error_name(err),
		str(http != null),
		str(http != null and http.is_inside_tree()),
	])


func _log_status_zero_diagnostics(
	request_id: int,
	method_name: String,
	endpoint: String,
	url: String,
	request_result: int,
	http: HTTPRequest,
) -> void:
	var config_snapshot: Dictionary = ServerConfig.snapshot() if has_node("/root/ServerConfig") else {}
	var active_entry: Dictionary = _active_requests.get(request_id, {}) as Dictionary
	var elapsed_ms: int = 0
	if not active_entry.is_empty():
		elapsed_ms = Time.get_ticks_msec() - int(active_entry.get("started_msec", Time.get_ticks_msec()))
	print("[NetworkManager] STATUS_ZERO_DIAGNOSTICS #%d method=%s endpoint=%s url=%s base_url=%s result=%d result_name=%s timeout=%.1f elapsed_ms=%d node_exists=%s inside_tree=%s use_threads=%s active_request_count=%d active_request_ids=%s server_config=%s" % [
		request_id,
		method_name,
		_redact_url(endpoint),
		_redact_url(url),
		_resolved_base_url(),
		request_result,
		_http_result_name(request_result),
		http.timeout if http != null else REQUEST_TIMEOUT_SECONDS,
		elapsed_ms,
		str(http != null),
		str(http != null and http.is_inside_tree()),
		str(http != null and http.use_threads),
		_active_requests.size(),
		str(_active_requests.keys()),
		JSON.stringify(config_snapshot),
	])


func _redact_url(value: String) -> String:
	var pattern := RegEx.new()
	pattern.compile("(?i)([?&](?:token|session)=)[^&]*")
	return pattern.sub(value, "$1<redacted>", true)


func _format_headers_for_log(headers: PackedStringArray) -> String:
	var safe: Array[String] = []
	for header: String in headers:
		var separator_index: int = header.find(":")
		if separator_index <= 0:
			safe.append(header)
			continue
		var key: String = header.substr(0, separator_index).strip_edges()
		var value: String = header.substr(separator_index + 1).strip_edges()
		if key.to_lower() in ["authorization", "proxy-authorization", "cookie", "set-cookie"]:
			value = "<redacted>"
		safe.append("%s: %s" % [key, value])
	return JSON.stringify(safe)


func _redact_json_text(text: String) -> String:
	if text.strip_edges() == "":
		return ""
	var json: JSON = JSON.new()
	if json.parse(text) != OK:
		return text
	var redacted: Variant = _redact_value(json.data)
	return JSON.stringify(redacted)


func _redact_value(value: Variant) -> Variant:
	if value is Dictionary:
		var result: Dictionary = {}
		var dict_value: Dictionary = value as Dictionary
		for key_variant: Variant in dict_value.keys():
			var key: String = str(key_variant)
			var lower_key: String = key.to_lower()
			if lower_key.find("password") >= 0 or lower_key.find("token") >= 0 or lower_key in ["authorization", "session"]:
				result[key] = "<redacted>"
			else:
				result[key] = _redact_value(dict_value[key_variant])
		return result
	if value is Array:
		var arr_result: Array = []
		for item: Variant in value as Array:
			arr_result.append(_redact_value(item))
		return arr_result
	return value


func _http_result_name(result_code: int) -> String:
	match result_code:
		HTTPRequest.RESULT_SUCCESS:
			return "RESULT_SUCCESS"
		HTTPRequest.RESULT_CHUNKED_BODY_SIZE_MISMATCH:
			return "RESULT_CHUNKED_BODY_SIZE_MISMATCH"
		HTTPRequest.RESULT_CANT_CONNECT:
			return "RESULT_CANT_CONNECT"
		HTTPRequest.RESULT_CANT_RESOLVE:
			return "RESULT_CANT_RESOLVE"
		HTTPRequest.RESULT_CONNECTION_ERROR:
			return "RESULT_CONNECTION_ERROR"
		HTTPRequest.RESULT_TLS_HANDSHAKE_ERROR:
			return "RESULT_TLS_HANDSHAKE_ERROR"
		HTTPRequest.RESULT_NO_RESPONSE:
			return "RESULT_NO_RESPONSE"
		HTTPRequest.RESULT_BODY_SIZE_LIMIT_EXCEEDED:
			return "RESULT_BODY_SIZE_LIMIT_EXCEEDED"
		HTTPRequest.RESULT_BODY_DECOMPRESS_FAILED:
			return "RESULT_BODY_DECOMPRESS_FAILED"
		HTTPRequest.RESULT_REQUEST_FAILED:
			return "RESULT_REQUEST_FAILED"
		HTTPRequest.RESULT_DOWNLOAD_FILE_CANT_OPEN:
			return "RESULT_DOWNLOAD_FILE_CANT_OPEN"
		HTTPRequest.RESULT_DOWNLOAD_FILE_WRITE_ERROR:
			return "RESULT_DOWNLOAD_FILE_WRITE_ERROR"
		HTTPRequest.RESULT_REDIRECT_LIMIT_REACHED:
			return "RESULT_REDIRECT_LIMIT_REACHED"
		HTTPRequest.RESULT_TIMEOUT:
			return "RESULT_TIMEOUT"
		_:
			return "RESULT_UNKNOWN_%d" % result_code


func _error_name(err: int) -> String:
	match err:
		OK:
			return "OK"
		ERR_UNAVAILABLE:
			return "ERR_UNAVAILABLE"
		ERR_UNCONFIGURED:
			return "ERR_UNCONFIGURED"
		ERR_UNAUTHORIZED:
			return "ERR_UNAUTHORIZED"
		ERR_PARAMETER_RANGE_ERROR:
			return "ERR_PARAMETER_RANGE_ERROR"
		ERR_INVALID_PARAMETER:
			return "ERR_INVALID_PARAMETER"
		ERR_INVALID_DATA:
			return "ERR_INVALID_DATA"
		ERR_FILE_CANT_OPEN:
			return "ERR_FILE_CANT_OPEN"
		ERR_CANT_CONNECT:
			return "ERR_CANT_CONNECT"
		ERR_CANT_RESOLVE:
			return "ERR_CANT_RESOLVE"
		ERR_CONNECTION_ERROR:
			return "ERR_CONNECTION_ERROR"
		ERR_BUSY:
			return "ERR_BUSY"
		_:
			return "ERR_UNKNOWN_%d" % err


func _allocate_request_id() -> int:
	var request_id: int = _next_request_id
	_next_request_id += 1
	return request_id


func _diagnostic_status_urls() -> Array[String]:
	var urls: Array[String] = []
	_append_unique_url(urls, ServerConfig.status_url())
	var snapshot: Dictionary = ServerConfig.snapshot() if has_node("/root/ServerConfig") else {}
	var port: int = int(snapshot.get("http_port", 8081))
	var status_endpoint: String = str(snapshot.get("status_endpoint", "/server/status"))
	if not status_endpoint.begins_with("/"):
		status_endpoint = "/" + status_endpoint
	_append_unique_url(urls, "http://localhost:%d%s" % [port, status_endpoint])
	_append_unique_url(urls, "http://127.0.0.1:%d%s" % [port, status_endpoint])
	return urls


func _append_unique_url(urls: Array[String], url: String) -> void:
	var normalized: String = url.strip_edges()
	if normalized == "":
		return
	if not urls.has(normalized):
		urls.append(normalized)
