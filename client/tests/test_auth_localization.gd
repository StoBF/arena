extends SceneTree
## Offline component QA only. Suppress automatic status probes; invalid inputs
## must not allocate any network request or change the authenticated identity.
var _text: GDScript

var checks: Array[Dictionary] = []
var failed := false

func _initialize() -> void:
	_run.call_deferred()

func _check(value: bool, label: String) -> void:
	checks.append({"passed": value, "label": label})
	if not value:
		failed = true
		push_error(label)

func _snapshot() -> Dictionary:
	var app: Node = root.get_node("AppState")
	var network: Node = root.get_node("NetworkManager")
	return {"next_request_id": network._next_request_id,
		"active_requests": network._active_requests.duplicate(true),
		"user": app.user_data().duplicate(true), "hero": app.active_hero_id(),
		"access": app.access_token(), "refresh": app.refresh_token()}

func _fit(scene: Control, label: String) -> void:
	var viewport := Rect2(Vector2.ZERO, Vector2(root.size))
	var panel: PanelContainer = scene.get_node("CenterContainer/Panel")
	_check(viewport.grow(1).encloses(panel.get_global_rect()), label + " panel fits viewport")
	if root.size.x >= 900:
		_check(panel.get_global_rect().end.x <= root.size.x * 0.56 + 1, label + " form stays in left artwork safe zone")
	for child: Node in scene.get_node("CenterContainer/Panel/MarginContainer/VBox").get_children():
		if child is Control and child.visible:
			_check(panel.get_global_rect().grow(1).encloses(child.get_global_rect()), label + " form control fits: " + child.name)
	for node: Node in scene.find_children("*", "BaseButton", true, false):
		var button := node as BaseButton
		_check(viewport.grow(1).encloses(button.get_global_rect()), label + " button fits viewport: " + button.name)
		if button is Button:
			var font: Font = button.get_theme_font("font")
			var font_size := button.get_theme_font_size("font_size")
			_check(font.get_string_size(button.text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x <= button.size.x - 8, label + " button text fits: " + button.name)

func _run() -> void:
	await process_frame
	_text = load("res://scenes/auth/AuthText.gd")
	var local_scripts: Dictionary = {}
	for kind: String in ["Login", "Register"]:
		var local := GDScript.new()
		local.source_code = 'extends "res://scenes/auth/%sScene.gd"\nfunc _check_server_status_deferred() -> void:\n\tpass\n' % kind
		_check(local.reload() == OK, kind + " offline component script compiles after autoload registration")
		local_scripts[kind] = local
	var before := _snapshot()
	var original_locale: String = _text.ArenaText.current_locale()
	for locale: String in _text.LOCALES:
		_text.ArenaText.set_locale(locale)
		_check(_text.message(' {"code":"EMAIL_ALREADY_EXISTS"}').begins_with(" "), locale + " unknown diagnostic whitespace retained")
		_check(_text.message('{"code":"EMAIL_ALREADY_EXISTS","message":"Email is already registered"}') == _text.message("Email is already registered"), locale + " duplicate email display translated")
		_check(_text.message('{"code":"NICKNAME_ALREADY_EXISTS","message":"Nickname is already taken"}') == _text.message("Nickname is already taken"), locale + " duplicate nickname display translated")
		_check(_text.message("Server unreachable: No HTTP response from server (RESULT_TIMEOUT).") == _text.text("unreachable") % (_text.text("no_response") % "RESULT_TIMEOUT"), locale + " unreachable status translated and diagnostic code retained")
		_check(_text.message("Request failed before send (ERR_CANT_CONNECT)") == _text.text("before_send") % "ERR_CANT_CONNECT", locale + " send failure translated and diagnostic code retained")
		for dimensions: Vector2i in [Vector2i(1024, 768), Vector2i(1280, 720), Vector2i(1366, 768), Vector2i(1920, 1080)]:
			root.size = dimensions
			root.content_scale_size = dimensions
			for kind: String in ["Login", "Register"]:
				var scene: Control = load("res://scenes/auth/%sScene.tscn" % kind).instantiate()
				scene.set_script(local_scripts[kind])
				root.add_child(scene)
				await process_frame
				await process_frame
				var label := "%s %s %s" % [kind, locale, dimensions]
				_fit(scene, label)
				var picker: OptionButton = scene._language_picker
				_check(picker.item_count == 3 and picker.selected == _text.LOCALES.find(locale), label + " locale picker matches")
				_check(scene._title.text == _text.text("title" if kind == "Login" else "register_title"), label + " localized heading")
				if kind == "Login":
					_check(scene._network_button.text == _text.text("network_settings"), label + " network settings label translated")
					scene._login_field.grab_focus()
					_check(scene._login_field.has_focus(), label + " login field keyboard focus")
					_check(scene._password_field.text_submitted.get_connections().size() > 0, label + " Enter submits login")
					scene._on_login_pressed()
					_check(scene._error_label.text == _text.message("Please enter email or nickname and password."), label + " empty login validation translated")
				else:
					_check(scene._confirm_field.text_submitted.get_connections().size() > 0, label + " Enter submits registration")
					var cases := [
						["", "", "", "", "Email, nickname, and password are required."],
						["invalid", "Player1", "123456", "123456", "Invalid email"],
						["player@example.com", "x", "123456", "123456", "Nickname must be 3-32 chars: letters, digits, _ -"],
						["player@example.com", "Player1", "12345", "12345", "Password must be at least 6 characters."],
						["player@example.com", "Player1", "123456", "654321", "Passwords do not match."],
					]
					for item: Array in cases:
						scene._email_field.text = item[0]
						scene._nickname_field.text = item[1]
						scene._password_field.text = item[2]
						scene._confirm_field.text = item[3]
						scene._on_register_pressed()
						_check(scene._error_label.text == _text.message(item[4]), label + " negative validation translated: " + item[4])
					_check(not scene._nickname_valid("ЖивийГравець"), label + " ASCII nickname rule retained")
				scene._show_error("Email is already registered")
				scene._on_locale_selected((_text.LOCALES.find(locale) + 1) % 3)
				_check(scene._error_label.text == _text.message("Email is already registered"), label + " existing error follows picker")
				scene._on_locale_selected(_text.LOCALES.find(locale))
				scene._set_loading(true)
				var button: Button = scene._login_btn if kind == "Login" else scene._register_btn
				_check(button.disabled and button.text == _text.text("authenticating" if kind == "Login" else "registering"), label + " loading state translated")
				scene._set_loading(false)
				_check(not button.disabled, label + " normal loading transition retained")
				await process_frame
				_fit(scene, label + " with validation")
				_check(_snapshot() == before, label + " no network allocation or session/business mutation")
				scene.queue_free()
				await process_frame
	_check(_text.message("Unrecognized server diagnostic 42") == "Unrecognized server diagnostic 42", "unknown diagnostic preserved")
	_text.ArenaText.set_locale(original_locale)
	var output := OS.get_environment("AUTH_LOCALIZATION_PROOF")
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		file.store_string(JSON.stringify({"passed": not failed, "checks": checks,
			"combinations": 12, "forms": 24, "business_state_unchanged": _snapshot() == before,
			"network_status_probes_suppressed": true, "database_used": false}, "  ") + "\n")
		file.close()
	print("[AuthLocalization] checks=%d failed=%s" % [checks.size(), failed])
	quit(1 if failed else 0)
