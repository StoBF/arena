extends SceneTree

class Page extends Node:
	var calls := 0
	var received: Dictionary = {}
	func receive(result: Dictionary, context: Dictionary) -> void:
		calls += 1
		received = {"result": result, "context": context}

var checks := 0
var failures: Array[String] = []

func check(value: bool, reason: String) -> void:
	checks += 1
	if not value:
		failures.append(reason)
		push_error(reason)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var network: Node = load("res://tests/support/DelayedPageNetwork.gd").new()
	root.add_child(network)
	var page := Page.new()
	root.add_child(page)
	network.get_json_for_node("/read", page, "receive", {"revision": 7})
	for frame in range(4):
		await process_frame
	check(page.calls == 1, "live page receives exactly one callback")
	check(page.received.result.value == 42 and page.received.context.revision == 7, "result and session context preserved")
	var removed := Page.new()
	root.add_child(removed)
	network.get_json_for_node("/read", removed, "receive")
	root.remove_child(removed)
	var gone := Page.new()
	root.add_child(gone)
	var reference: WeakRef = weakref(gone)
	network.get_json_for_node("/read", gone, "receive")
	gone.free()
	for frame in range(4):
		await process_frame
	check(removed.calls == 0, "detached page gets no callback")
	check(reference.get_ref() == null, "in-flight request does not retain freed page")
	check(int(network.get("completed")) == 3, "all requests finish despite page removal")
	removed.free()
	page.free()
	network.free()
	await process_frame
	print("[PageRequestLifetime] checks=%d failures=%s" % [checks, failures])
	quit(0 if failures.is_empty() else 1)
