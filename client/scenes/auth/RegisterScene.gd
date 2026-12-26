extends Control

const _AuthText = preload("res://scenes/auth/AuthText.gd")
## Register scene — POST /auth/register.
## Backend: UserCreate — {email, nickname, password} (see Server/app/schemas/user.py).

const _EMAIL_PATTERN := "^[^@]+@[^@]+\\.[^@]+$"
## Matches server: nickname min_length=3, max_length=32, ASCII public-name policy.
const _NICKNAME_PATTERN := "^[a-zA-Z0-9][a-zA-Z0-9_-]{1,30}[a-zA-Z0-9]$"

@onready var _email_field: LineEdit = %EmailField
@onready var _nickname_field: LineEdit = %NicknameField
@onready var _password_field: LineEdit = %PasswordField
@onready var _confirm_field: LineEdit = %ConfirmPasswordField
@onready var _error_label: Label = %ErrorLabel
@onready var _register_btn: Button = %RegisterButton
@onready var _back_btn: Button = %BackButton
@onready var _title: Label = %Title
@onready var _subtitle: Label = %Subtitle
@onready var _email_label: Label = %EmailLabel
@onready var _nickname_label: Label = %NicknameLabel
@onready var _password_label: Label = %PasswordLabel
@onready var _confirm_label: Label = %ConfirmLabel

var _email_regex: RegEx
var _nickname_regex: RegEx


var _language_picker: OptionButton
var _last_error_message: String = ""

func _ready() -> void:
	if not _validate_scene_nodes():
		return
	_email_regex = RegEx.new()
	if _email_regex.compile(_EMAIL_PATTERN) != OK:
		push_error("[RegisterScene] Failed to compile email regex.")
	_nickname_regex = RegEx.new()
	if _nickname_regex.compile(_NICKNAME_PATTERN) != OK:
		push_error("[RegisterScene] Failed to compile nickname regex.")
	_apply_theme()
	resized.connect(_align_form)
	_align_form()
	_language_picker = _AuthText.add_language_picker($CenterContainer/Panel/MarginContainer/VBox, _on_locale_selected)
	_apply_language()
	_error_label.text = ""
	_confirm_field.text_submitted.connect(func(_t): _on_register_pressed())
	print("[RegisterScene] Ready")
	_check_server_status_deferred()


func _validate_scene_nodes() -> bool:
	var ok := true
	for node_ref in [
		_email_field, _nickname_field, _password_field, _confirm_field,
		_error_label, _register_btn, _back_btn,
		_title, _subtitle, _email_label, _nickname_label, _password_label, _confirm_label
	]:
		if node_ref == null:
			ok = false
	if not ok:
		push_error("[RegisterScene] Required scene nodes are missing. Check RegisterScene.tscn names/unique flags.")
	return ok


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_title.add_theme_font_size_override("font_size", 20)
	_title.add_theme_color_override("font_color", Palette.CYAN)

	_subtitle.add_theme_font_size_override("font_size", 12)
	_subtitle.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	for lbl: Label in [_email_label, _nickname_label, _password_label, _confirm_label]:
		lbl.add_theme_font_size_override("font_size", 12)
		lbl.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_error_label.add_theme_font_size_override("font_size", 11)
	_error_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)

	_register_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_register_btn.add_theme_color_override("font_color", Palette.GOLD)
	_register_btn.add_theme_font_size_override("font_size", 14)

	_back_btn.add_theme_font_size_override("font_size", 11)
	_back_btn.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	var panel: PanelContainer = $CenterContainer/Panel
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG
	sb.set_border_width_all(1)
	sb.border_width_left = 2
	sb.border_color = Palette.CYAN_DIM
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 6
	sb.corner_radius_bottom_left = 6
	sb.corner_radius_bottom_right = 0
	sb.shadow_color = Palette.GLOW_CYAN
	sb.shadow_size = 8
	panel.add_theme_stylebox_override("panel", sb)


func _align_form() -> void:
	_AuthText.align_form(self, $CenterContainer)


func _email_valid(email: String) -> bool:
	return _email_regex != null and _email_regex.search(email) != null


func _nickname_valid(nickname: String) -> bool:
	return _nickname_regex != null and _nickname_regex.search(nickname) != null


func _log_register_blocked(reason: String) -> void:
	print("[RegisterScene] BLOCKED (validation): %s" % reason)


func _on_register_pressed() -> void:
	print("[RegisterScene] Register button pressed")

	var email := _email_field.text.strip_edges()
	var nickname := _nickname_field.text.strip_edges()
	var password := _password_field.text.strip_edges()
	var confirm := _confirm_field.text.strip_edges()

	if email == "" or nickname == "" or password == "":
		var r := "Email, nickname, and password are required."
		_log_register_blocked(r)
		_show_error(r)
		return

	if not _email_valid(email):
		_log_register_blocked("Invalid email format")
		_show_error("Invalid email")
		return

	if not _nickname_valid(nickname):
		_log_register_blocked("Invalid nickname format")
		_show_error("Nickname must be 3-32 chars: letters, digits, _ -")
		return

	if password.length() < 6:
		_log_register_blocked("Password too short")
		_show_error("Password must be at least 6 characters.")
		return

	if password != confirm:
		_log_register_blocked("Password mismatch")
		_show_error("Passwords do not match.")
		return

	var payload := {
		"email": email,
		"nickname": nickname,
		"password": password,
	}
	var reg_log := payload.duplicate()
	reg_log["password"] = "<redacted>"
	print("[RegisterScene] REGISTER REQUEST PAYLOAD:", reg_log)

	_set_loading(true)
	_error_label.text = ""

	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_REGISTER, payload)

	_set_loading(false)

	if result.get("ok", false):
		print("[RegisterScene] Registration success — navigating to Login")
		EventBus.register_succeeded.emit(result)
		UIManager.navigate_to("Login")
	else:
		var err_msg: String = str(result.get("error", "Registration failed."))
		print("[RegisterScene] Registration failure: %s" % err_msg)
		_show_error(err_msg)
		EventBus.register_failed.emit(err_msg)


func _check_server_status_deferred() -> void:
	call_deferred("_check_server_status")


func _check_server_status() -> void:
	print("[RegisterScene] Server status check url=%s dev_json_loaded=%s" % [
		ServerConfig.status_url(),
		str(ServerConfig.is_loaded_from_file()),
	])
	var result: Dictionary = await NetworkManager.check_server_status()
	if result.get("_skipped", false):
		print("[RegisterScene] Server status check skipped: %s" % str(result.get("error", "already in flight")))
		return
	if result.get("ok", false):
		print("[RegisterScene] Server status reachable url=%s" % str(result.get("_url", ServerConfig.status_url())))
	else:
		var err_msg: String = str(result.get("error", "Server unreachable."))
		print("[RegisterScene] Server status unreachable url=%s error=%s" % [
			str(result.get("_url", ServerConfig.status_url())),
			err_msg,
		])
		if _error_label.text.strip_edges() == "":
			_show_error("Server unreachable: %s" % err_msg)


func _on_back_pressed() -> void:
	print("[RegisterScene] Navigate back to Login")
	UIManager.navigate_to("Login")


func _show_error(msg: String) -> void:
	_last_error_message = msg
	_error_label.text = _AuthText.message(msg)


func _set_loading(loading: bool) -> void:
	_register_btn.disabled = loading
	_register_btn.text = _AuthText.text("registering" if loading else "register")
	for field: LineEdit in [_email_field, _nickname_field, _password_field, _confirm_field]:
		field.editable = not loading


func _apply_language() -> void:
	_title.text = _AuthText.text("register_title")
	_subtitle.text = _AuthText.text("register_subtitle")
	_email_label.text = _AuthText.text("email_label")
	_nickname_label.text = _AuthText.text("nickname_label")
	_password_label.text = _AuthText.text("password_label")
	_confirm_label.text = _AuthText.text("confirm_label")
	_email_field.placeholder_text = _AuthText.text("email_placeholder")
	_nickname_field.placeholder_text = _AuthText.text("nickname_placeholder")
	_password_field.placeholder_text = _AuthText.text("new_password_placeholder")
	_confirm_field.placeholder_text = _AuthText.text("confirm_placeholder")
	_register_btn.text = _AuthText.text("registering" if _register_btn.disabled else "register")
	_back_btn.text = _AuthText.text("back")
	_language_picker.get_parent().get_node("LanguageLabel").text = _AuthText.text("language")
	if not _error_label.text.is_empty():
		_error_label.text = _AuthText.message(_last_error_message)


func _on_locale_selected(index: int) -> void:
	_AuthText.ArenaText.set_locale(_AuthText.LOCALES[index])
	_apply_language()
