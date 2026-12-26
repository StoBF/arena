extends "res://tests/session_loss_client.gd"
## One real client, driven by Server/tests/private_chat_acceptance.py.
## Buttons are clicked with the mouse and messages are typed key by key.

func boot() -> void:
	super.boot()
	# Reading depends on the real keyboard focus, so this window may take it.
	root.unfocusable = false

func dock() -> Control:
	return ui.get("global_chat_dock")

func perform(command: Dictionary) -> Dictionary:
	match str(command.do):
		"minimize":
			root.mode = Window.MODE_MINIMIZED
			await create_timer(1.0).timeout
			return {"ok": root.mode == Window.MODE_MINIMIZED}
		"focus":
			if root.mode == Window.MODE_MINIMIZED:
				root.mode = Window.MODE_WINDOWED
			root.grab_focus()
			await until(func() -> bool: return root.has_focus(), 2000)
			return {"ok": root.has_focus()}
		"type":
			return await type_text(str(command.text), bool(command.get("enter", false)))
		"press":
			for button: Button in visible_buttons():
				if str(command.text) in button.text:
					return await click_control(button)
			return {"ok": false, "why": "no such button"}
		"author":
			return await click_author(str(command.name))
		"pick":
			return await pick(str(command.text))
	return await super.perform(command)

func visible_buttons() -> Array:
	return dock().find_children("*", "Button", true, false).filter(func(node: Button) -> bool: return node.is_visible_in_tree())

func type_text(text: String, enter: bool) -> Dictionary:
	var input: LineEdit = dock().input
	var clicked := await click_control(input)
	if not clicked.ok:
		return clicked
	for index in text.length():
		await key(KEY_NONE, text.unicode_at(index))
	if enter:
		await key(KEY_ENTER, 0)
	return {"ok": true, "text": input.text}

func key(code: Key, letter: int) -> void:
	for pressed in [true, false]:
		var event := InputEventKey.new()
		event.keycode = code
		event.physical_keycode = code
		event.unicode = letter if pressed else 0
		event.pressed = pressed
		root.push_input(event)
	await process_frame

## The name in the message list is the only thing a player can click there.
func click_author(author: String) -> Dictionary:
	var list: RichTextLabel = dock().messages
	var hovered: Array = [null]
	var enter := func(meta: Variant) -> void: hovered[0] = meta
	list.meta_hover_started.connect(enter)
	var spot := Vector2(-1, -1)
	for y in range(int(list.size.y) - 6, 4, -8):
		for x in range(6, 160, 8):
			await pointer(list.get_global_transform_with_canvas() * Vector2(x, y), false)
			if hovered[0] is Dictionary and str(hovered[0].get("name", "")) == author:
				spot = Vector2(x, y)
				break
		if spot.x >= 0:
			break
	list.meta_hover_started.disconnect(enter)
	return await mouse(list, spot) if spot.x >= 0 else {"ok": false, "why": "author is not visible"}

func popups() -> Array:
	var out: Array = []
	for popup: PopupMenu in dock().find_children("*", "PopupMenu", true, false):
		if popup.visible and popup.item_count > 0:
			out.append(popup)
	return out

func pick(text: String) -> Dictionary:
	for popup: PopupMenu in popups():
		for index in popup.item_count:
			if text in popup.get_item_text(index) and not popup.is_item_disabled(index):
				# A menu is a separate system window: the click itself cannot be injected.
				popup.hide()
				popup.id_pressed.emit(popup.get_item_id(index))
				await process_frame
				return {"ok": true}
	return {"ok": false, "why": "no such menu item"}

func snapshot() -> Dictionary:
	var out := super.snapshot()
	var panel := dock()
	var texts: Array = []
	var cut: Array = []
	for node in panel.find_children("*", "Control", true, false):
		if not node.is_visible_in_tree():
			continue
		if node is RichTextLabel:
			texts.append(node.get_parsed_text())
		elif node is Label or node is Button or node is LineEdit:
			var shown: String = node.text if node.text != "" or not node is LineEdit else node.placeholder_text
			texts.append(shown)
			if node is Button and node.get_theme_font("font").get_string_size(shown, HORIZONTAL_ALIGNMENT_LEFT, -1, node.get_theme_font_size("font_size")).x > node.size.x:
				cut.append(shown)
	var chat: Node = root.get_node("ChatManager")
	out["dock"] = texts
	out["cut"] = cut
	out["dock_visible"] = panel.is_visible_in_tree()
	out["chat"] = str(panel.messages.get_parsed_text()) if panel.messages.is_visible_in_tree() else ""
	out["draft"] = panel.input.text
	out["editable"] = panel.input.editable
	out["channel"] = panel.binding.get("_channel")
	out["peer"] = panel.binding.get("_recipient_id")
	out["loading"] = panel.binding.get("_history_loading")
	out["unread"] = chat.unread_count()
	out["pending"] = not chat.get("_send_pending").is_empty()
	out["menus"] = popups().map(func(popup: PopupMenu) -> Array: return range(popup.item_count).map(func(index: int) -> String: return popup.get_item_text(index)))
	out["focused"] = root.has_focus()
	return out
