extends SceneTree
## A contact poll may finish after the application shell has been destroyed.
## The transport must own its await, and the dead binding must not retain it.

var Binding: Script

class ContactManager extends Node:
	func inbox_items() -> Array: return []
	func unread_count() -> int: return 0
	func unwatch_inbox() -> void: pass
	func disconnect_current() -> void: pass
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)

var failures: Array[String] = []
var checks := 0

func _initialize() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)

func binding(manager: Node) -> Node:
	var value: Node = Binding.new()
	value._manager = manager
	value._requests_button = Button.new()
	value.add_child(value._requests_button)
	value._inbox_picker = OptionButton.new()
	value.add_child(value._inbox_picker)
	root.add_child(value)
	value.set_process(false)
	return value

func pending_states(network: Node) -> Array[WeakRef]:
	var result: Array[WeakRef] = []
	for connection: Dictionary in network.release_response.get_connections():
		var callback: Callable = connection.callable
		var state: Object = callback.get_object()
		if state != null and state.get_class() == "GDScriptFunctionState":
			result.append(weakref(state))
	return result

func _run() -> void:
	Binding = load("res://scripts/ui/components/ChatPanelBinding.gd")
	var network := root.get_node("NetworkManager")
	network.set_script(load("res://tests/support/DelayedContactNetwork.gd"))
	var manager := ContactManager.new()
	root.add_child(manager)
	var pending := binding(manager)
	var target: WeakRef = weakref(pending)
	pending._refresh_requests(root.get_node("AppState").session_epoch())
	check(pending._contact_loading, "read marks contact poll in flight")
	var states := pending_states(network)
	check(not states.is_empty(), "read is suspended in the real autoload transport")
	pending.free()
	check(target.get_ref() == null, "pending read never retains destroyed binding")
	network.release_response.emit()
	for i in range(3):
		await process_frame
	check(network.completed == 1, "transport finishes after binding destruction")
	var surviving := 0
	for state: WeakRef in states:
		if state.get_ref() != null:
			surviving += 1
	check(surviving == 0, "completed transport coroutine is reclaimed after binding destruction")
	var live := binding(manager)
	live._refresh_requests(root.get_node("AppState").session_epoch())
	network.release_response.emit()
	check(not live._contact_loading and live._requests.size() == 1, "live binding receives same typed response and clears in-flight flag")
	check(live._requests_button.text.contains("1"), "live binding refreshes request badge")
	network.response = {"ok":false,"_status_code":503,"error":"Unavailable"}
	live._refresh_requests(root.get_node("AppState").session_epoch())
	network.release_response.emit()
	check(not live._contact_loading and live._requests.size() == 1, "failed read clears in-flight state and preserves existing requests")
	network.response = {"ok":true,"items":[{"id":2,"nickname":"Stale account"}]}
	live._refresh_requests(root.get_node("AppState").session_epoch())
	root.get_node("AppState").clear_tokens()
	network.release_response.emit()
	check(live._requests.size() == 1 and live._requests[0].id == 1, "prior account response cannot update current binding")
	live.free()
	for i in range(3):
		var transient := binding(manager)
		transient._refresh_requests(root.get_node("AppState").session_epoch())
		var queued_states := pending_states(network)
		transient.queue_free()
		await process_frame
		network.release_response.emit()
		await process_frame
		check(queued_states.all(func(state: WeakRef) -> bool: return state.get_ref() == null), "rapid queued binding removal reclaims each completed read")
	check(network.completed == 7, "all seven delayed reads complete without cancellation or retry")
	manager.free()
	print("[ContactRequestLifetime] checks=%d failures=%s" % [checks,failures])
	quit(0 if failures.is_empty() else 1)
