extends Node

class Binding extends "res://scripts/ui/components/ChatPanelBinding.gd":
	var response_delay := 0.05
	func _get_suggestion_response(_query: String) -> Dictionary:
		await get_tree().create_timer(response_delay).timeout
		return {"ok": true, "items": [{"id": 2, "nickname": "Alpha"}, {"id": 3, "nickname": "Alpine"}]}

class Transport extends Node:
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)
	var _send_pending: Dictionary = {}
	var _send_retry_available: bool = false
	var _live_ticket := "fixture"
	func supports_contact_requests() -> bool: return true
	func watch_inbox() -> void: pass
	func unwatch_inbox() -> void: pass
	func inbox_items() -> Array: return []
	func unread_count() -> int: return 0
	func connect_channel(_channel: String) -> void: pass
	func disconnect_current() -> void: pass
	func is_connected_to_chat() -> bool: return true
	func load_history(_channel: String, _recipient: int) -> Array: return []
	func mark_private_read(_sender: int, _delivery: int) -> void: pass

var failures := 0
var checks := 0
func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[ContactSuggestionsTest] " + label)

func _ready() -> void:
	_run.call_deferred()

func key(code: int) -> void:
	var event := InputEventKey.new()
	event.keycode = code
	event.pressed = true
	get_viewport().push_input(event)

func wait_real(milliseconds: int) -> void:
	var deadline := Time.get_ticks_msec() + milliseconds
	while Time.get_ticks_msec() < deadline:
		await get_tree().process_frame

func _run() -> void:
	AppState.set_user({"id": 1, "nickname": "Fixture"})
	var manager := Transport.new()
	add_child(manager)
	var panel := VBoxContainer.new()
	add_child(panel)
	var messages := RichTextLabel.new()
	panel.add_child(messages)
	var input := LineEdit.new()
	panel.add_child(input)
	var send := Button.new()
	panel.add_child(send)
	var tabs: Array = []
	for i in 3:
		var tab := Button.new()
		panel.add_child(tab)
		tabs.append(tab)
	var binding := Binding.new()
	add_child(binding)
	binding.configure(manager, messages, input, send, tabs)
	binding._contact_poll = 99999.0
	await binding.switch_channel("general")
	input.grab_focus()
	input.text = "/w @Al"
	input.text_changed.emit(input.text)
	await wait_real(700)
	check(binding._suggest_panel.visible and binding._suggest_list.get_child_count() == 2, "suggestions visible during typing")
	check(input.has_focus(), "composer retained focus")
	key(KEY_DOWN)
	await get_tree().process_frame
	check(binding._suggest_selected == 1 and input.has_focus(), "arrow selects while focus remains in composer")
	binding.send_message()
	await get_tree().process_frame
	check(binding._channel == "private" and binding._recipient_id == 3, "selected suggestion opens private composer")
	await binding.switch_channel("general")
	input.grab_focus()
	input.text = "/w @Alp"
	input.text_changed.emit(input.text)
	key(KEY_ESCAPE)
	await wait_real(600)
	check(not binding._suggest_panel.visible and binding._suggest_due == 0, "escape cancels debounce")
	input.text = "/w @Alph"
	input.text_changed.emit(input.text)
	# Force an already-dispatched asynchronous response, then dismiss it.
	binding._fetch_suggestions(input.text, AppState.session_epoch(), binding._revision, binding._suggest_generation)
	key(KEY_ESCAPE)
	await wait_real(250)
	check(not binding._suggest_panel.visible, "escape invalidates in-flight response")
	input.text = "/w @Al"
	input.text_changed.emit(input.text)
	await wait_real(700)
	binding._chosen_request = {"id": 9, "preview": "private fixture"}
	binding.clear_account()
	check(not binding._suggest_panel.visible and binding._chosen_request.is_empty(), "account switch clears private UI")
	print("[ContactSuggestionsTest] checks=%d failures=%d" % [checks, failures])
	get_tree().quit(1 if failures else 0)
