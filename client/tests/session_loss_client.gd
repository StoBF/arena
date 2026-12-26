extends "res://tests/manual_room_duel.gd"
## One real client, driven by Server/tests/session_loss_acceptance.py.
## Only the stored credentials are replaced here; every reaction is the game's own.
var states: Array = []

func boot() -> void:
	# A person working at this computer must not click into the running test.
	root.mouse_passthrough = true
	root.unfocusable = true
	await super.boot()

func arena_opened() -> void:
	network.session_recovery_changed.connect(func(state: String, _message: String) -> void: states.append(state))
	await super.arena_opened()

func perform(command: Dictionary) -> Dictionary:
	match str(command.do):
		"tokens":
			app.set("_access_token", str(command.access))
			app.set("_refresh_token", str(command.refresh))
			states.clear()
		"leave_page":
			ui.navigate_to("Login")
			return {"ok": true}
		"login":
			var account: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(str(command.account)))
			page().get("_login_field").text = str(account.email)
			page().get("_password_field").text = str(account.password)
			return await click_control(page().get("_login_btn"))
	return await super.perform(command)

func find_control(key: String) -> Control:
	var found := super.find_control(key)
	return found if found != null else shell.find_child(key, true, false) as Control

func snapshot() -> Dictionary:
	var out := super.snapshot()
	var chat: Node = root.get_node("ChatManager")
	out["states"] = states.duplicate()
	out["signed_in"] = app.is_logged_in()
	out["chat_connected"] = chat.is_connected_to_chat()
	out["room_socket"] = scene_is("Arena") and page().get("_room_ws") != null
	out["heroes"] = root.get_node("HeroManager").get("_heroes")
	var banner: Control = shell.get("_session_banner")
	out["banner"] = shell.get("_session_label").text if banner.is_visible_in_tree() else ""
	out["login_message"] = page().get("_error_label").text if scene_is("Login") else ""
	var texts := PackedStringArray()
	for node in shell.find_children("*", "", true, false):
		if node is Control and node.is_visible_in_tree():
			if node is ItemList:
				for index in node.item_count:
					texts.append(node.get_item_text(index))
			elif node is RichTextLabel:
				texts.append(node.get_parsed_text())
			elif node is Label or node is Button or node is LineEdit:
				texts.append(node.text)
	out["texts"] = texts
	var resume := find_control("ArenaResumeBtn")
	out["resume"] = resume != null and resume.is_visible_in_tree()
	return out
