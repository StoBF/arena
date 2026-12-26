extends SceneTree
const Shutdown := preload("res://scripts/ClientShutdown.gd")
class Network extends Node:
	var _active_requests := {}
	var _refresh_flight := {}
class DecodeCollector extends Node:
	var frames := 0
	func _process(_delta: float) -> void:
		frames += 1
		if frames >= 6:
			queue_free()

var checks := 0
var failures: Array[String] = []
func _initialize() -> void:
	_run.call_deferred()
func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)
func _complete_later(network: Network, request: HTTPRequest) -> void:
	for i in range(5):
		await process_frame
	network._active_requests.clear()
	# Bookkeeping empties before the queued HTTP node has actually gone away.
	await process_frame
	request.queue_free()
func _refresh_later(network: Network) -> void:
	for i in range(5):
		await process_frame
	network._refresh_flight.complete = true
func _run() -> void:
	var network := Network.new()
	root.add_child(network)
	var shell := Control.new()
	root.add_child(shell)
	var reads := Node.new()
	reads.set_process(true)
	shell.add_child(reads)
	var timer := Timer.new()
	shell.add_child(timer)
	timer.start(60)
	var request := HTTPRequest.new()
	reads.add_child(request)
	network._active_requests[1] = {"method":"POST"}
	Shutdown.stop_periodic_reads(self,shell)
	check(not reads.is_processing() and timer.is_stopped(), "new periodic reads stop while request owner stays alive")
	_complete_later(network,request)
	var result := await Shutdown.wait_for_requests(self,1000,network)
	check(result.ok and result.quiet_frames == 3, "nested scene-owned HTTP request drains for consecutive quiet frames")
	check(result.elapsed_ms > 0 and not is_instance_valid(request), "owner survives until deferred request node is really gone")
	network._refresh_flight = {"complete":false}
	_refresh_later(network)
	result = await Shutdown.wait_for_requests(self,1000,network)
	check(result.ok and bool(network._refresh_flight.complete), "refresh retry timer gaps remain in flight until refresh completes")
	var collector := DecodeCollector.new()
	root.add_child(collector)
	collector.add_to_group("presentation_decode_jobs")
	Shutdown.stop_periodic_reads(self,shell)
	result = await Shutdown.wait_for_requests(self,1000,network)
	check(result.ok and result.decode_jobs == 0 and not is_instance_valid(collector),"root-owned decode collector keeps pumping and drains before quiet exit")
	var held := Node.new()
	root.add_child(held)
	held.add_to_group("presentation_decode_jobs")
	result = await Shutdown.wait_for_requests(self,60,network)
	check(not result.ok and result.decode_jobs == 1,"pending decode job prevents false HTTP-only quiet success")
	check(is_instance_valid(held),"bounded decode timeout preserves the job owner")
	held.free()
	network._active_requests[2] = {"method":"POST"}
	result = await Shutdown.wait_for_requests(self,60,network)
	check(not result.ok and result.active_requests == 1, "unresolved operation reports bounded failure")
	check(network._active_requests.has(2), "timeout neither cancels nor replays a pending mutation")
	network._active_requests.clear()
	network.free()
	shell.free()
	print("[ClientShutdown] checks=%d failures=%s" % [checks,failures])
	quit(0 if failures.is_empty() else 1)
