extends Control
## Register scene — POST /auth/register.
## Backend: UserCreate — flat JSON body (see Server/app/schemas/user.py).

const _EMAIL_PATTERN := "^[^@]+@[^@]+\\.[^@]+$"
## Matches server: username min_length=3, max_length=32; same charset as nickname rule.
const _USERNAME_PATTERN := "^[a-zA-Z0-9_-]{3,32}$"

@onready var _email_field: LineEdit = %EmailField
@onready var _username_field: LineEdit = %UsernameField
@onready var _password_field: LineEdit = %PasswordField
@onready var _confirm_field: LineEdit = %ConfirmPasswordField
@onready var _error_label: Label = %ErrorLabel
@onready var _register_btn: Button = %RegisterButton
@onready var _back_btn: Button = %BackButton
@onready var _title: Label = %Title
@onready var _subtitle: Label = %Subtitle
@onready var _email_label: Label = %EmailLabel
@onready var _username_label: Label = %UsernameLabel
@onready var _password_label: Label = %PasswordLabel
@onready var _confirm_label: Label = %ConfirmLabel

var _email_regex: RegEx
var _username_regex: RegEx


func _ready() -> void:
	if not _validate_scene_nodes():
		return
	_email_regex = RegEx.new()
	if _email_regex.compile(_EMAIL_PATTERN) != OK:
		push_error("[RegisterScene] Failed to compile email regex.")
	_username_regex = RegEx.new()
	if _username_regex.compile(_USERNAME_PATTERN) != OK:
		push_error("[RegisterScene] Failed to compile username regex.")
	_apply_theme()
	_error_label.text = ""
	_confirm_field.text_submitted.connect(func(_t): _on_register_pressed())
	print("[RegisterScene] Ready")


func _validate_scene_nodes() -> bool:
	var ok := true
	for node_ref in [
		_email_field, _username_field, _password_field, _confirm_field,
		_error_label, _register_btn, _back_btn,
		_title, _subtitle, _email_label, _username_label, _password_label, _confirm_label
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

	_subtitle.add_theme_font_size_override("font_size", 11)
	_subtitle.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	for lbl: Label in [_email_label, _username_label, _password_label, _confirm_label]:
		lbl.add_theme_font_size_override("font_size", 9)
		lbl.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	_error_label.add_theme_font_size_override("font_size", 11)
	_error_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)

	_register_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_register_btn.add_theme_color_override("font_color", Palette.GOLD)
	_register_btn.add_theme_font_size_override("font_size", 14)

	_back_btn.add_theme_font_size_override("font_size", 11)
	_back_btn.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	var panel: PanelContainer = $CenterContainer/Panel
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG_LIGHT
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


func _email_valid(email: String) -> bool:
	return _email_regex != null and _email_regex.search(email) != null


func _username_valid(username: String) -> bool:
	return _username_regex != null and _username_regex.search(username) != null


func _log_register_blocked(reason: String) -> void:
	print("[RegisterScene] BLOCKED (validation): %s" % reason)


func _on_register_pressed() -> void:
	print("[RegisterScene] Register button pressed")

	var email := _email_field.text.strip_edges()
	var username := _username_field.text.strip_edges()
	var password := _password_field.text.strip_edges()
	var confirm := _confirm_field.text.strip_edges()

	if email == "" or username == "" or password == "":
		var r := "Email, username, and password are required."
		_log_register_blocked(r)
		_show_error(r)
		return

	if not _email_valid(email):
		_log_register_blocked("Invalid email format")
		_show_error("Invalid email")
		return

	if not _username_valid(username):
		_log_register_blocked("Invalid username format")
		_show_error("Username must be 3-32 chars: letters, digits, _ -")
		return

	if password.length() < 6:
		_log_register_blocked("Password too short")
		_show_error("Password must be at least 6 characters.")
		return

	if password != confirm:
		_log_register_blocked("Password mismatch")
		_show_error("Passwords do not match.")
		return

	## UserCreate requires nickname; no separate UI field — use same value as username (valid per server regex).
	var payload := {
		"email": email,
		"username": username,
		"nickname": username,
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


func _on_back_pressed() -> void:
	print("[RegisterScene] Navigate back to Login")
	UIManager.navigate_to("Login")


func _show_error(msg: String) -> void:
	_error_label.text = msg


func _set_loading(loading: bool) -> void:
	_register_btn.disabled = loading
	_register_btn.text = "REGISTERING..." if loading else "REGISTER"
	for field: LineEdit in [_email_field, _username_field, _password_field, _confirm_field]:
		field.editable = not loading
