extends PanelContainer
## One application-owned chat view. Pages never own its geometry or transport.
const DOCK_SIZE := Vector2(360, 240)
const DOCK_MARGIN := 12.0
const RESERVED_WIDTH := 384.0
const Words := preload("res://scripts/ui/components/ChatPresentationText.gd")
const Binding := preload("res://scripts/ui/components/ChatPanelBinding.gd")

var chat_manager: Node
var binding: Node
var messages: RichTextLabel
var input: LineEdit
var send: Button
var room_tab: Button
var _tabs: Array[Button] = []
var _unread: Button
var _room_provider: Node
var _last_room_id: int = 0
var _room_pending: Dictionary = {}
var _account: int = 0
var _language: String = ""

func _ready() -> void:
	name = "GlobalChatDock"
	add_to_group("global_chat_view")
	# Compact metrics also reach private-message controls created by the binding.
	theme = ThemeController.chat_theme
	custom_minimum_size = DOCK_SIZE
	set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_RIGHT)
	offset_left = -DOCK_MARGIN - DOCK_SIZE.x
	offset_top = -DOCK_MARGIN - DOCK_SIZE.y
	offset_right = -DOCK_MARGIN
	offset_bottom = -DOCK_MARGIN
	clip_contents = true
	var style := StyleBoxFlat.new()
	style.bg_color = Palette.PANEL_BG_DEEP
	style.border_color = Palette.CYAN_DIM
	style.set_border_width_all(1)
	style.border_width_top = 2
	style.corner_radius_top_right = 8
	style.corner_radius_bottom_left = 8
	style.set_content_margin_all(7)
	add_theme_stylebox_override("panel", style)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 4)
	add_child(box)
	var row := HBoxContainer.new()
	# The optional unread arrow uses taller fallback-font metrics than the tabs.
	# Reserve its height before it appears so reading never resizes the history.
	row.custom_minimum_size.y = 32
	row.add_theme_constant_override("separation", 2)
	box.add_child(row)
	var group := ButtonGroup.new()
	for channel in ["general", "trade", "private"]:
		var tab := Button.new()
		tab.toggle_mode = true
		tab.button_group = group
		tab.add_theme_font_size_override("font_size", 11)
		tab.custom_minimum_size.y = 28
		tab.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if channel == "private":
			tab.pressed.connect(func() -> void: binding.press_private_tab())
		else:
			tab.pressed.connect(func() -> void: binding.switch_channel(channel))
		row.add_child(tab)
		_tabs.append(tab)
	room_tab = Button.new()
	room_tab.toggle_mode = true
	room_tab.button_group = group
	room_tab.add_theme_font_size_override("font_size", 11)
	room_tab.custom_minimum_size.y = 28
	room_tab.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	room_tab.pressed.connect(_select_room)
	row.add_child(room_tab)
	_unread = Button.new()
	_unread.name = "NewMessages"
	_unread.add_theme_font_size_override("font_size", 11)
	_unread.custom_minimum_size.y = 28
	_unread.text = "↓"
	_unread.tooltip_text = Words.text("new_messages")
	_unread.visible = false
	_unread.pressed.connect(func() -> void: binding.scroll_to_latest())
	row.add_child(_unread)
	messages = RichTextLabel.new()
	messages.name = "GlobalChatMessages"
	messages.size_flags_vertical = Control.SIZE_EXPAND_FILL
	messages.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	messages.custom_minimum_size = Vector2(0, 40)
	messages.bbcode_enabled = false
	messages.scroll_following = true
	messages.add_theme_font_size_override("normal_font_size", 12)
	box.add_child(messages)
	var input_row := HBoxContainer.new()
	input_row.add_theme_constant_override("separation", 4)
	box.add_child(input_row)
	input = LineEdit.new()
	input.name = "GlobalChatInput"
	input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	input.custom_minimum_size.x = 0
	input.custom_minimum_size.y = 28
	input.add_theme_font_size_override("font_size", 12)
	input_row.add_child(input)
	var contacts := Button.new()
	contacts.name = "VisibleContacts"
	contacts.text = "@"
	contacts.tooltip_text = Words.text("visible_contacts")
	contacts.custom_minimum_size.y = 28
	contacts.pressed.connect(func() -> void: binding.open_visible_contacts(contacts))
	input_row.add_child(contacts)
	send = Button.new()
	send.name = "GlobalChatSend"
	send.add_theme_font_size_override("font_size", 12)
	send.custom_minimum_size.y = 28
	input_row.add_child(send)
	binding = Binding.new()
	binding.name = "GlobalChatBinding"
	binding.add_to_group("global_chat_binding")
	add_child(binding)
	binding.configure(chat_manager if is_instance_valid(chat_manager) else ChatManager, messages, input, send, _tabs)
	binding.channel_changed.connect(_on_channel_changed)
	binding.reading_unread_changed.connect(func(count: int) -> void:
		_unread.visible = count > 0
		_unread.text = "↓ " + ("99+" if count > 99 else str(count))
		_unread.tooltip_text = Words.text("new_messages") + " (%d)" % count
	)
	send.pressed.connect(_send_message)
	input.text_submitted.connect(func(_text: String) -> void: _send_message())
	AppState.session_changed.connect(_on_session_changed)
	_on_session_changed(AppState.user_id())
	_refresh_language()

func _process(_delta: float) -> void:
	var language: String = preload("res://scripts/arena/ArenaText.gd").current_locale()
	if language != _language:
		_refresh_language()
	var provider_room: int = int(_room_provider.get("_selected_room_id")) if is_instance_valid(_room_provider) else 0
	room_tab.disabled = provider_room <= 0 and _last_room_id <= 0
	if binding._channel == "room":
		binding.set_room_available(binding._room_id > 0)
		binding.set_room_sending(_room_pending.has(binding._room_id))

func _refresh_language() -> void:
	_language = preload("res://scripts/arena/ArenaText.gd").current_locale()
	binding.refresh_language()
	room_tab.text = Words.text("room")
	_unread.tooltip_text = Words.text("new_messages")

func _on_session_changed(user_id: int) -> void:
	visible = user_id > 0 and AppState.is_logged_in()
	if user_id == _account:
		return
	_account = user_id
	_room_provider = null
	_last_room_id = 0
	_room_pending.clear()
	binding.clear_account()
	if user_id > 0:
		binding.switch_channel("general")

func release_page_focus() -> void:
	if input.has_focus():
		input.release_focus()
	if is_instance_valid(binding._recipient) and binding._recipient.has_focus():
		binding._recipient.release_focus()

func attach_room_provider(provider: Node) -> void:
	_room_provider = provider
	if binding._channel == "room":
		binding.set_room_available(true)

func detach_room_provider(provider: Node) -> void:
	if _room_provider == provider:
		_room_provider = null

func _select_room() -> void:
	var selected: int = int(_room_provider.get("_selected_room_id")) if is_instance_valid(_room_provider) else 0
	select_room(selected if selected > 0 else _last_room_id)

func select_room(room_id: int) -> void:
	if room_id <= 0:
		return
	_last_room_id = room_id
	var revision: int = binding.show_room(room_id)
	binding.set_room_available(true)
	binding.set_room_sending(_room_pending.has(room_id))
	if revision < 0:
		return
	var account: int = _account
	var history: Array = await binding._manager.load_history("room", room_id)
	if account == _account:
		binding.finish_history(revision, history)

func _on_channel_changed(channel: String) -> void:
	room_tab.set_pressed_no_signal(channel == "room")
	if is_instance_valid(_room_provider):
		_room_provider.call("_on_chat_channel_changed", channel)

func _send_message() -> void:
	var command: String = input.text.strip_edges()
	if binding._channel == "room" and binding._is_private_command(command):
		binding._resolve_whisper(command)
		return
	if binding._channel != "room":
		binding.send_message()
		return
	var room_id: int = binding._room_id
	var draft: String = input.text
	if room_id <= 0 or draft.strip_edges().is_empty() or binding._history_loading or _room_pending.has(room_id):
		return
	var account: int = _account
	var epoch: int = AppState.session_epoch()
	_room_pending[room_id] = true
	binding.set_room_sending(true)
	var response: Dictionary = await binding._manager.send_room_message(room_id, draft)
	if account != _account or epoch != AppState.session_epoch():
		return
	_room_pending.erase(room_id)
	binding.set_room_sending(_room_pending.has(binding._room_id))
	if not response.get("ok", false):
		if binding._channel == "room" and binding._room_id == room_id:
			binding._set_status(Words.text("send_failed"))
		return
	binding.confirm_room_send(room_id, draft)
	binding._on_connection_changed(binding._manager.is_connected_to_chat())
	binding.receive_message("room", ChatManager.room_chat_message(response))
