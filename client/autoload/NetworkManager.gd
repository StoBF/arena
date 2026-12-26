extends Node
## HTTP client for contract-aligned server communication.
## Creates per-request HTTPRequest nodes to support concurrent calls.
## Injects Authorization header automatically when tokens are available.


func _ready() -> void:
	print("[NetworkManager] Ready")


func _auth_headers() -> PackedStringArray:
	var headers := PackedStringArray(["Content-Type: application/json"])
	var token := AppState.access_token()
	if token != "":
		headers.append("Authorization: Bearer %s" % token)
	return headers


func post_json(path: String, body: Dictionary) -> Dictionary:
	var http := HTTPRequest.new()
	http.timeout = 15.0
	add_child(http)

	var url := ApiRoutes.BASE_URL + path
	var json_body := JSON.stringify(body)
	print("[NetworkManager] POST %s" % path)

	var err := http.request(url, _auth_headers(), HTTPClient.METHOD_POST, json_body)
	if err != OK:
		http.queue_free()
		print("[NetworkManager] Request error: %d" % err)
		return {"ok": false, "error": "Request failed (err %d)" % err}

	var result: Array = await http.request_completed
	http.queue_free()
	return _parse_response(result)


func get_json(path: String) -> Dictionary:
	var http := HTTPRequest.new()
	http.timeout = 15.0
	add_child(http)

	var url := ApiRoutes.BASE_URL + path
	print("[NetworkManager] GET %s" % path)

	var err := http.request(url, _auth_headers(), HTTPClient.METHOD_GET)
	if err != OK:
		http.queue_free()
		print("[NetworkManager] Request error: %d" % err)
		return {"ok": false, "error": "Request failed (err %d)" % err}

	var result: Array = await http.request_completed
	http.queue_free()
	return _parse_response(result)


func delete_json(path: String) -> Dictionary:
	var http := HTTPRequest.new()
	http.timeout = 15.0
	add_child(http)

	var url := ApiRoutes.BASE_URL + path
	print("[NetworkManager] DELETE %s" % path)

	var err := http.request(url, _auth_headers(), HTTPClient.METHOD_DELETE)
	if err != OK:
		http.queue_free()
		print("[NetworkManager] Request error: %d" % err)
		return {"ok": false, "error": "Request failed (err %d)" % err}

	var result: Array = await http.request_completed
	http.queue_free()
	return _parse_response(result)


func _format_fastapi_detail(detail: Variant) -> String:
	## FastAPI: detail may be a string, or a list of validation error dicts (422).
	if detail == null:
		return ""
	if detail is String:
		return detail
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


func _parse_response(result: Array) -> Dictionary:
	var status_code: int = result[1]
	var body_bytes: PackedByteArray = result[3]
	var body_str: String = body_bytes.get_string_from_utf8()

	var parsed: Variant = null
	if body_str != "":
		var json := JSON.new()
		if json.parse(body_str) == OK:
			parsed = json.data

	var ok: bool = status_code >= 200 and status_code < 300
	print("[NetworkManager] Response status=%d ok=%s" % [status_code, str(ok)])

	if parsed is Dictionary:
		parsed["ok"] = ok
		parsed["_status_code"] = status_code
		if not ok and parsed.has("detail"):
			var detail: Variant = parsed["detail"]
			if status_code == 422 and detail is Array:
				var arr: Array = detail
				if arr.size() > 0 and arr[0] is Dictionary and (arr[0] as Dictionary).has("msg"):
					parsed["error"] = str((arr[0] as Dictionary)["msg"])
				else:
					parsed["error"] = _format_fastapi_detail(detail)
			else:
				parsed["error"] = _format_fastapi_detail(detail)
		return parsed

	if parsed is Array:
		return {
			"ok": ok,
			"_status_code": status_code,
			"items": parsed,
		}

	return {
		"ok": ok,
		"_status_code": status_code,
		"_raw": body_str,
		"error": body_str if not ok else "",
	}
