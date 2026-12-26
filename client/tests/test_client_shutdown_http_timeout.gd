extends SceneTree
const Shutdown := preload("res://scripts/ClientShutdown.gd")
class Network extends Node:
	var _active_requests := {1:true,2:true}
	var _refresh_flight := {}
var checks := 0
var failures: Array[String] = []
var _http_result := -1
var _operation_done := false
var _held_peer: StreamPeerTCP
func _initialize() -> void:
	_run.call_deferred()
func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)
func _finish_http(request: HTTPRequest, network: Network) -> void:
	var response: Array = await request.request_completed
	_http_result = int(response[0])
	network._active_requests.erase(1)
	request.queue_free()
func _finish_operation(timer: Timer, network: Network) -> void:
	await timer.timeout
	_operation_done = true
	network._active_requests.erase(2)
func _run() -> void:
	var network := Network.new()
	root.add_child(network)
	var shell := Control.new()
	root.add_child(shell)
	var nested := Node.new()
	shell.add_child(nested)
	var request := HTTPRequest.new()
	request.timeout = 0.15
	request.use_threads = false
	nested.add_child(request)
	var operation := Timer.new()
	operation.one_shot = true
	nested.add_child(operation)
	operation.start(0.10)
	_finish_operation(operation,network)
	var server := TCPServer.new()
	check(server.listen(0,"127.0.0.1") == OK,"disposable loopback blackhole listens")
	_finish_http(request,network)
	check(request.request("http://127.0.0.1:%d/blackhole" % server.get_local_port()) == OK,"real nested HTTPRequest starts")
	var deadline_timer: Timer
	for node: Node in request.get_children():
		if node is Timer:
			deadline_timer = node
	check(deadline_timer != null and not deadline_timer.is_stopped(),"Godot request timeout is a live child Timer")
	Shutdown.stop_periodic_reads(self,shell)
	check(not deadline_timer.is_stopped(),"shutdown preserves the existing HTTP timeout Timer")
	check(not operation.is_stopped(),"shutdown preserves an awaited one-shot UI operation Timer")
	for i in range(3):
		await process_frame
		if server.is_connection_available():
			_held_peer = server.take_connection()
	var result := await Shutdown.wait_for_requests(self,600,network)
	check(result.ok,"blackholed request times out and owned awaiters drain normally")
	if not result.ok:
		# Restore the deadlines only to finish this negative reproduction cleanly.
		# Never cancel/force-delete an awaited request to hide its lifecycle.
		if is_instance_valid(request):
			deadline_timer.start(0.05)
		if not _operation_done:
			operation.start(0.05)
		await Shutdown.wait_for_requests(self,500,network)
	check(_http_result == HTTPRequest.RESULT_TIMEOUT,"native RESULT_TIMEOUT reaches the suspended caller")
	check(_operation_done,"pending one-shot UI operation finishes")
	_held_peer = null
	server.stop()
	shell.free()
	network.free()
	await process_frame
	print("[ClientShutdownHTTPTimeout] checks=%d failures=%s" % [checks,failures])
	quit(0 if failures.is_empty() else 1)
