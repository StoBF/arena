extends Node
const Binding := preload("res://scripts/ui/components/ChatPanelBinding.gd")

class TestBinding extends "res://scripts/ui/components/ChatPanelBinding.gd":
	var replies: Array = []
	var posted: Array = []
	func _post_contact(payload: Dictionary) -> Dictionary:
		posted.append(payload.duplicate(true))
		return replies.pop_front()

class Transport extends Node:
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)
	signal send_state_changed(state: String)
	var _send_pending: Dictionary = {}
	var _send_retry_available: bool = false
	var last_send_receipt: Dictionary = {}
	var _live_ticket: String = ""
	var active: String = ""
	func supports_contact_requests() -> bool: return true
	func watch_inbox() -> void: pass
	func unwatch_inbox() -> void: pass
	func inbox_items() -> Array: return []
	func unread_count() -> int: return 0
	func connect_channel(value: String) -> void: active = value
	func disconnect_current() -> void: active = ""
	func is_connected_to_chat() -> bool: return true
	func load_history(_channel: String, _recipient: int) -> Array: return []
	func mark_private_read(_sender: int, _delivery: int) -> void: pass
	func send_message(text: String, recipient: int) -> bool:
		_send_pending = {"nonce": "fixture", "channel": active, "to": recipient, "text": text}
		return true

var failures: int = 0
var checks: int = 0
func check(value: bool, description: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[ContactBindingTest] " + description)

func _ready() -> void:
	_run.call_deferred()

func _run() -> void:
	AppState.set_user({"id": 1, "nickname": "Fixture"})
	var transport := Transport.new()
	add_child(transport)
	var panel := VBoxContainer.new()
	add_child(panel)
	var messages := RichTextLabel.new()
	panel.add_child(messages)
	var input := LineEdit.new()
	panel.add_child(input)
	var send := Button.new()
	panel.add_child(send)
	var tabs: Array = []
	for index in 3:
		var button := Button.new()
		panel.add_child(button)
		tabs.append(button)
	var binding := TestBinding.new()
	panel.add_child(binding)
	binding.configure(transport, messages, input, send, tabs)
	binding._contact_poll = 99999.0
	await binding.switch_channel("general")
	input.text = "sent draft"
	input.text_changed.emit(input.text)
	check(binding.send_message(), "public intent starts")
	await binding.switch_channel("trade")
	input.text = "other channel draft"
	input.text_changed.emit(input.text)
	transport.last_send_receipt = transport._send_pending.duplicate(true)
	transport._send_pending.clear()
	transport.send_state_changed.emit("stored")
	check(input.text == "other channel draft", "late receipt preserves visible other-channel draft")
	await binding.switch_channel("general")
	check(input.text == "", "late receipt clears matching originating draft")
	input.text = "same again"
	input.text_changed.emit(input.text)
	check(binding.send_message(), "second public intent starts")
	input.text_changed.emit(input.text)
	transport.last_send_receipt = transport._send_pending.duplicate(true)
	transport._send_pending.clear()
	transport.send_state_changed.emit("stored")
	check(input.text == "same again", "receipt preserves draft edited after send even if text matches")
	binding._on_author_clicked({"kind": "contact", "id": 7, "name": "Олена Тест"})
	check(binding._channel == "general" and binding._contact_menu.item_count == 2, "author action opens menu without changing channel")
	binding._on_contact_action(1)
	check(binding._channel == "private" and binding._recipient_id == 7 and binding._recipient.text.contains("Олена Тест"), "private composer keeps canonical id and display name")
	binding._close_private.pressed.emit()
	check(binding._channel == "general" and input.text == "same again", "closing private composer restores public draft")
	binding._contact_target = {"id": 7, "name": "Олена Тест"}
	binding._on_contact_action(2)
	check(binding._channel == "general" and input.text.contains("@Олена Тест"), "mention stays in public channel")
	check(binding._is_private_command("/w\t@Name") and binding._is_private_command("/w\n@Name") and binding._is_private_command("/w @") and not binding._is_private_command("/watch"), "private commands include whitespace without matching unrelated commands")
	input.text = "/w @"
	check(not binding.send_message() and transport._send_pending.is_empty(), "unresolved private command never becomes a public send")
	check(not binding._contact_response_definite(0) and not binding._contact_response_definite(408) and not binding._contact_response_definite(500) and not binding._contact_response_definite(502) and not binding._contact_response_definite(504), "uncertain request outcomes retain the original nonce")
	check(binding._contact_response_definite(403) and binding._contact_response_definite(422), "definite contact rejections allow a new intent")
	await binding.switch_channel("private", 7)
	input.text = "uncertain request"
	binding.replies = [{"ok": false, "_status_code": 500}, {"ok": true, "status": "pending"}]
	binding.send_message()
	var request_nonce: String = str(binding._contact_send.get("nonce", ""))
	binding.send_message()
	check(request_nonce != "" and binding.posted.size() == 2 and str(binding.posted[1].nonce) == request_nonce and binding._contact_send.is_empty(), "a retry after 500 reuses the identical first-contact nonce")
	remove_child(panel)
	panel.queue_free()
	transport.queue_free()
	AppState.clear_tokens()
	print("[ContactBindingTest] checks=%d failures=%d" % [checks, failures])
	get_tree().quit(0 if failures == 0 else 1)
