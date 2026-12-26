extends SceneTree
const Drain := preload("res://tests/support/ClientExitDrain.gd")

class FakeNetwork extends Node:
	var _active_requests: Dictionary = {}

var failures: Array[String] = []
var checks := 0

func _initialize() -> void:
	call_deferred("_run")

func check(value: bool, reason: String) -> void:
	checks += 1
	if not value:
		failures.append(reason)
		push_error(reason)

func _complete_later(network: FakeNetwork, request: HTTPRequest) -> void:
	for frame in range(4):
		await process_frame
	network._active_requests.clear()
	# The completion dictionary empties before the deferred request node dies.
	for frame in range(2):
		await process_frame
	request.queue_free()

func _run() -> void:
	var network := FakeNetwork.new()
	root.add_child(network)
	network._active_requests[1] = true
	var request := HTTPRequest.new()
	network.add_child(request)
	_complete_later(network, request)
	var result := await Drain.wait_for_requests(self, 1000, network)
	check(result.ok, "pending completion drains")
	check(result.active_requests == 0 and result.request_nodes == 0, "both bookkeeping and deferred node are clear")
	check(result.quiet_frames == 3, "requires consecutive quiet frames")
	check(network.get_child_count() == 0, "deferred node really freed before success")
	network._active_requests[2] = true
	result = await Drain.wait_for_requests(self, 60, network)
	check(not result.ok and result.active_requests == 1, "held request reports timeout")
	check(result.elapsed_ms >= 60 and result.elapsed_ms < 300, "timeout is bounded")
	check(network._active_requests.has(2), "timeout never cancels or discards request")
	network._active_requests.clear()
	result = await Drain.wait_for_requests(self, 1000, network)
	check(result.ok, "already idle exits cleanly")
	network.free()
	await process_frame
	print("[ClientExitDrain] checks=%d failures=%s" % [checks, failures])
	quit(0 if failures.is_empty() else 1)
