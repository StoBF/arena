extends SceneTree


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var network := get_root().get_node("NetworkManager")
	var headers := PackedStringArray([
		"aUtHoRiZaTiOn: Bearer access-secret",
		"PROXY-AUTHORIZATION: Basic proxy-secret",
		"Cookie: refresh_token=request-secret; session=other-secret",
		"sEt-CoOkIe: refresh_token=response-secret; HttpOnly; Path=/",
		"Set-Cookie: session=second-response-secret; Secure",
		"Content-Type: application/json",
		"Date: Sun, 01 Nov 2026 07:19:46 GMT",
		"X-Trace-Id: ordinary-value",
	])
	var original := headers.duplicate()
	var encoded: String = network.call("_format_headers_for_log", headers)
	var actual: Variant = JSON.parse_string(encoded)
	var expected := [
		"aUtHoRiZaTiOn: <redacted>",
		"PROXY-AUTHORIZATION: <redacted>",
		"Cookie: <redacted>",
		"sEt-CoOkIe: <redacted>",
		"Set-Cookie: <redacted>",
		"Content-Type: application/json",
		"Date: Sun, 01 Nov 2026 07:19:46 GMT",
		"X-Trace-Id: ordinary-value",
	]
	if actual != expected:
		push_error("[NetworkLogRedactionTest] Sensitive headers must be redacted case-insensitively; ordinary headers must survive.")
		quit(1)
		return
	if headers != original:
		push_error("[NetworkLogRedactionTest] Log formatting must preserve actual transport headers.")
		quit(1)
		return
	print("[NetworkLogRedactionTest] All tests passed.")
	quit(0)
