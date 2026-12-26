extends Node
## Local transport state + real dock binding; no socket, API or database calls.
const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")

class LocalChat extends "res://autoload/ChatManager.gd":
	func _ready() -> void:
		set_process(false)
	func _open_socket() -> void:
		_connected = true
	func load_history(_channel: String, _recipient_id: int = 0) -> Array:
		return []
	func watch_inbox() -> void:
		pass
	func unwatch_inbox() -> void:
		pass

var failures: Array[String] = []
var checks := 0

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[ChatPendingChannels] " + label)

func _ready() -> void:
	_run.call_deferred()

func _run() -> void:
	AppState.clear_tokens()
	AppState.set_user({"id": 71, "nickname": "Local fixture"})
	var manager := LocalChat.new()
	add_child(manager)
	var dock := Dock.new()
	dock.chat_manager = manager
	add_child(dock)
	dock.set_process(false)
	await dock.binding.switch_channel("general")
	var first := {"nonce": "original-general-nonce", "text": "unconfirmed general", "to": 0, "channel": "general"}
	manager._send_pending = first.duplicate(true)
	await dock.binding.switch_channel("trade")
	dock.input.text = "new trade draft"
	dock.binding._update_send_state()
	check(manager._send_pending.is_empty(), "another channel has no inherited pending command")
	check(not dock.send.disabled, "trade Send remains usable while a general acknowledgement is unconfirmed")
	var second := {"nonce": "original-trade-nonce", "text": "unconfirmed trade", "to": 0, "channel": "trade"}
	manager._send_pending = second.duplicate(true)
	manager._send_retry_available = true
	await dock.binding.switch_channel("private", 72)
	check(manager._send_pending.is_empty(), "private conversation does not inherit a public command")
	check(manager._parked_sends.size() == 2, "two inactive channels retain their separate unresolved intents")
	check(manager.supports_contact_requests(), "private contact request flow remains available")
	var private_intent := {"nonce": "original-private-nonce", "text": "unconfirmed private", "to": 72, "channel": "private"}
	manager._send_pending = private_intent.duplicate(true)
	await dock.binding.switch_channel("general")
	check(manager._send_pending == first, "returning to general restores the original intent and nonce")
	check(manager._parked_sends.size() == 2, "only three fixed channel intents can be retained including the active one")
	manager._handle_incoming(JSON.stringify({"type": "stored", "nonce": second.nonce}))
	check(manager._send_pending == first, "a different channel nonce never settles the active intent")
	manager._handle_incoming(JSON.stringify({"type": "stored", "nonce": first.nonce}))
	check(manager._send_pending.is_empty() and manager.last_send_receipt == first, "matching acknowledgement settles the original command")
	await dock.binding.switch_channel("trade")
	check(manager._send_pending == second and manager._send_retry_available, "trade restores its own intent and retry state")
	manager._handle_incoming(JSON.stringify({"type": "stored", "nonce": second.nonce}))
	await dock.binding.switch_channel("private", 72)
	check(manager._send_pending == private_intent and int(manager._send_pending.to) == 72, "private pending keeps its original recipient and nonce")
	manager._on_session_changed(0)
	check(manager._send_pending.is_empty() and manager._parked_sends.is_empty(), "logout clears active and parked commands")
	AppState.set_user({"id": 73, "nickname": "Other local fixture"})
	await dock.binding.switch_channel("trade")
	check(manager._send_pending.is_empty(), "a later account view cannot recover the previous account's pending send")
	dock.queue_free()
	manager.queue_free()
	AppState.clear_tokens()
	await get_tree().process_frame
	print("[ChatPendingChannels] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
