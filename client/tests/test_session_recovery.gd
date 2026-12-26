extends Node

class FakeNetwork extends "res://autoload/NetworkManager.gd":
	var calls: int = 0
	var refreshes: int = 0
	var refresh_status: int = 200
	var refresh_delay: float = 0.02
	var protected_delay: float = 0.01
	var mutation_calls: int = 0
	var transport_error: bool = false
	var seen: Array[String] = []
	func _ready() -> void:
		pass
	func _dispatch_json(method_name: String, path: String, _body: Dictionary = {}, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		var token: String = AppState.access_token()
		if path == ApiRoutes.AUTH_REFRESH:
			refreshes += 1
			await get_tree().create_timer(refresh_delay).timeout
			return {"ok": refresh_status == 200, "_status_code": refresh_status, "access_token": "renewed", "refresh_token": "rotated"}
		calls += 1
		seen.append(token)
		if method_name != "GET":
			mutation_calls += 1
		await get_tree().create_timer(protected_delay).timeout
		if transport_error:
			return {"ok": false, "_status_code": 0, "error": "transport"}
		return {"ok": token == "renewed", "_status_code": 200 if token == "renewed" else 401, "value": token}

var failures: Array[String] = []
var results: Array[Dictionary] = []

func _ready() -> void:
	call_deferred("_run")

func check(value: bool, message: String) -> void:
	if not value:
		failures.append(message)

func probe(network: Node) -> void:
	results.append(await network.get_json("/heroes/"))

func _run() -> void:
	AppState.store_tokens("expired", "credential")
	var network := FakeNetwork.new()
	get_tree().root.add_child(network)
	for index in range(5):
		probe(network)
	while results.size() < 5:
		await get_tree().process_frame
	check(network.refreshes == 1, "concurrent 401 must share one refresh")
	check(network.calls == 10, "five reads replay exactly once")
	for result in results:
		check(bool(result.get("ok", false)), "replayed read succeeds")
	check(network.seen.slice(5) == ["renewed", "renewed", "renewed", "renewed", "renewed"], "all retries use current token")
	network.queue_free()
	AppState.store_tokens("expired", "credential")
	network = FakeNetwork.new()
	get_tree().root.add_child(network)
	var mutation: Dictionary = await network.post_json("/auctions/lots", {"operation_key": "same-logical-operation"})
	check(not mutation.ok and network.mutation_calls == 1, "mutation is never blindly replayed")
	check(network.refreshes == 1 and bool(mutation.get("_auth_recovered", false)), "mutation reports restored session for reconciliation")
	network.queue_free()
	AppState.store_tokens("expired", "credential")
	network = FakeNetwork.new()
	network.transport_error = true
	get_tree().root.add_child(network)
	await network.post_json("/craft/start", {"operation_key": "uncertain"})
	check(network.calls == 1 and network.refreshes == 0, "transport uncertainty never repeats mutation")
	network.queue_free()
	AppState.store_tokens("expired", "credential")
	network = FakeNetwork.new()
	network.refresh_status = 401
	get_tree().root.add_child(network)
	await network.get_json("/heroes/")
	var dispatched: int = network.calls
	await network.get_json("/heroes/")
	check(not AppState.is_logged_in() and network.calls == dispatched, "rejected refresh stops protected dispatch")

	network.queue_free()
	AppState.store_tokens("expired", "credential")
	network = FakeNetwork.new()
	network.refresh_delay = 0.08
	get_tree().root.add_child(network)
	results.clear()
	probe(network)
	await get_tree().create_timer(0.04).timeout
	AppState.clear_tokens()
	AppState.store_tokens("new-account", "new-credential")
	while results.is_empty():
		await get_tree().process_frame
	check(AppState.access_token() == "new-account", "old refresh cannot overwrite a new login")
	check(bool(results[0].get("_stale_session", false)), "old account response is discarded")
	network.queue_free()
	AppState.store_tokens("expired", "credential")
	network = FakeNetwork.new()
	network.refresh_status = 503
	get_tree().root.add_child(network)
	await network.get_json("/heroes/")
	var before: int = network.calls
	await network.get_json("/heroes/")
	check(network.refreshes == 3, "transient refresh failure has three bounded attempts")
	check(AppState.refresh_token() == "credential", "transient failure preserves refresh credential")
	check(network.calls == before, "recovery cooldown prevents protected request storm")
	network.queue_free()
	AppState.clear_tokens()
	await get_tree().process_frame
	for failure in failures:
		push_error(failure)
	print("[SessionRecoveryTest] failures=%d" % failures.size())
	get_tree().quit(0 if failures.is_empty() else 1)
