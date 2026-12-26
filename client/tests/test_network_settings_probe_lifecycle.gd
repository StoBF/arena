extends SceneTree
## Real loopback HTTP probes exercise the dialog-owned operation lifetime.
const Shutdown := preload("res://scripts/ClientShutdown.gd")

class ProbeServer extends Node:
	var listener := TCPServer.new()
	var peers: Array[Dictionary] = []
	var received: Array[Dictionary] = []
	var release_count := 0
	func start() -> Error:
		return listener.listen(0, "127.0.0.1")
	func origin() -> String:
		return "http://127.0.0.1:%d" % listener.get_local_port()
	func _process(_delta: float) -> void:
		while listener.is_connection_available():
			peers.append({"peer":listener.take_connection(), "bytes":PackedByteArray(), "number":0, "sent":false, "close_at":0})
		for row: Dictionary in peers:
			var peer: StreamPeerTCP = row.peer
			peer.poll()
			if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
				continue
			var count := peer.get_available_bytes()
			if count > 0:
				var data: Array = peer.get_data(count)
				if int(data[0]) == OK:
					row.bytes.append_array(data[1])
			var text: String = row.bytes.get_string_from_utf8()
			if int(row.number) == 0 and text.contains("\r\n\r\n"):
				row.number = received.size() + 1
				received.append({"request_line":text.get_slice("\r\n",0), "authorization_present":text.to_lower().contains("authorization:"), "cookie_present":text.to_lower().contains("cookie:")})
			if int(row.number) > 0 and int(row.number) <= release_count and not bool(row.sent):
				var body := '{"status":"online","combat_v2":{}}'
				var response := "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % [body.to_utf8_buffer().size(), body]
				peer.put_data(response.to_utf8_buffer())
				row.sent = true
				row.close_at = Time.get_ticks_msec() + 20
			if bool(row.sent) and Time.get_ticks_msec() >= int(row.close_at):
				peer.disconnect_from_host()
	func close() -> void:
		for row: Dictionary in peers:
			row.peer.disconnect_from_host()
		listener.stop()

var checks := 0
var failures: Array[String] = []
var drains: Array[Dictionary] = []
var _drain_pending := false
var _drain_result: Dictionary = {}

func _initialize() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[NetworkSettingsProbeLifecycle] " + label)

func _requests() -> Array[Node]:
	return root.find_children("*", "HTTPRequest", true, false)

func _until(condition: Callable, label: String, timeout_ms := 1500) -> bool:
	var started := Time.get_ticks_msec()
	while not bool(condition.call()) and Time.get_ticks_msec() - started < timeout_ms:
		await process_frame
	var passed := bool(condition.call())
	check(passed, label)
	return passed

func _drain() -> void:
	_drain_pending = true
	_drain_result = await Shutdown.wait_for_requests(self, 1500)
	_drain_pending = false
	drains.append(_drain_result)

func _run() -> void:
	var Dialog: Script = load("res://scenes/auth/NetworkSettingsDialog.gd")
	var server := ProbeServer.new()
	root.add_child(server)
	check(server.start() == OK, "real isolated loopback HTTP listener starts")
	var dialog: Window = Dialog.new()
	root.add_child(dialog)
	await process_frame
	check(_requests().is_empty() and dialog.get("_request") == null, "new hidden dialog owns no idle HTTPRequest")
	var idle: Dictionary = await Shutdown.wait_for_requests(self, 150)
	drains.append(idle)
	check(idle.ok and idle.quiet_frames == 3, "short Login-style idle close can drain without removing dialog")
	dialog.open_settings()
	dialog.hide()
	dialog.open_settings()
	dialog.hide()
	check(_requests().is_empty(), "reopening without probing creates no request")
	root.get_node("AppState").store_tokens("probe-fixture-access-never-forward", "probe-fixture-refresh-never-forward")
	dialog.open_settings()
	dialog.get("_address").text = server.origin()
	dialog._check_entered_address()
	check(bool(dialog.get("_busy")) and dialog.get("_check").disabled and dialog.get("_save").disabled and not dialog.get("_address").editable, "probe retains original busy controls")
	await _until(func(): return server.received.size() == 1, "real HTTP request reaches held endpoint")
	var request: HTTPRequest = dialog.get("_request")
	check(is_instance_valid(request) and request.timeout == 6.0 and _requests().size() == 1, "one real six-second operation is owned by dialog")
	dialog._check_entered_address()
	check(dialog.get("_request") == request and _requests().size() == 1, "duplicate check while busy cannot dispatch another operation")
	dialog.close_requested.emit()
	check(not dialog.visible and is_instance_valid(request), "dialog close hides but preserves the dispatched probe owner")
	Shutdown.stop_periodic_reads(self, dialog)
	_drain()
	for i in range(5):
		await process_frame
	check(_drain_pending and is_instance_valid(request), "genuine in-flight probe survives hide and shutdown drain")
	server.release_count = 1
	await _until(func(): return not _drain_pending, "held response completes through normal shutdown drain")
	check(_drain_result.get("ok",false) and int(_drain_result.get("request_nodes",-1)) == 0, "completion frees node before drain becomes quiet")
	check(not bool(dialog.get("_busy")) and dialog.get("_request") == null and _requests().is_empty(), "completed probe restores idle dialog with no request")
	check(not dialog.get("_check").disabled and not dialog.get("_save").disabled and dialog.get("_address").editable, "completion restores normal buttons/address editing")
	dialog.open_settings()
	dialog.get("_address").text = server.origin()
	dialog._check_entered_address()
	await _until(func(): return server.received.size() == 2, "reopened dialog dispatches a second real probe")
	server.release_count = 2
	await _until(func(): return not bool(dialog.get("_busy")) and _requests().is_empty(), "repeated completion leaves no idle request")
	for row: Dictionary in server.received:
		check(row.request_line == "GET /server/status HTTP/1.1" and not row.authorization_present and not row.cookie_present, "public probe forwards no account credentials")
	dialog.hide()
	dialog.queue_free()
	await process_frame
	# A detached real dialog makes native request() return ERR_UNCONFIGURED
	# immediately. This exercises the dispatch-error branch without a fake HTTP
	# method, response signal, or production test seam.
	var detached: Window = Dialog.new()
	detached._ready()
	detached.get("_address").text = server.origin()
	detached._check_entered_address()
	check(not bool(detached.get("_busy")) and detached.get("_request") == null, "immediate native dispatch failure clears owner reference and busy state")
	check(not detached.get("_check").disabled and detached.get("_address").editable, "immediate dispatch failure restores controls")
	detached.free()
	await process_frame
	check(_requests().is_empty() and server.received.size() == 2, "immediate failure dispatches nothing and leaves no request")
	root.get_node("AppState").clear_tokens()
	server.close()
	server.free()
	await process_frame
	var output := OS.get_environment("ARENA_PROBE_LIFECYCLE_OUTPUT")
	if not output.is_empty():
		var file := FileAccess.open(output.path_join("result.json"),FileAccess.WRITE)
		file.store_string(JSON.stringify({"passed":failures.is_empty(),"checks":checks,"failures":failures,"drains":drains,"real_http_requests":2,"native_pointer":false,"scripted_fixture":true,"immediate_error_fixture":"detached actual Window/HTTPRequest native ERR_UNCONFIGURED; expected engine error line", "credentials_forwarded":false},"  "))
		file.close()
	print("[NetworkSettingsProbeLifecycle] checks=%d failures=%s" % [checks,failures])
	quit(0 if failures.is_empty() else 1)
