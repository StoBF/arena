extends Node
## Builds the dark cybernetic theme resource.

var grid_theme: Theme


func _init() -> void:
	grid_theme = _build_theme()


func _ready() -> void:
	print("[ThemeController] Theme ready")


func _build_theme() -> Theme:
	var t := Theme.new()
	t.default_font_size = 13

	t.set_stylebox("panel", "PanelContainer", _panel_sb())
	t.set_stylebox("normal",   "Button", _btn_normal())
	t.set_stylebox("hover",    "Button", _btn_hover())
	t.set_stylebox("pressed",  "Button", _btn_pressed())
	t.set_stylebox("disabled", "Button", _btn_disabled())
	t.set_color("font_color",          "Button", Palette.TEXT_PRIMARY)
	t.set_color("font_hover_color",    "Button", Palette.CYAN)
	t.set_color("font_pressed_color",  "Button", Color.WHITE)
	t.set_color("font_disabled_color", "Button", Palette.TEXT_MUTED)
	t.set_color("font_color", "Label", Palette.TEXT_PRIMARY)

	t.set_stylebox("normal", "LineEdit", _input_normal())
	t.set_stylebox("focus",  "LineEdit", _input_focus())
	t.set_color("font_color",             "LineEdit", Palette.TEXT_PRIMARY)
	t.set_color("font_placeholder_color", "LineEdit", Palette.TEXT_MUTED)
	t.set_color("caret_color",            "LineEdit", Palette.CYAN)

	return t


func _panel_sb() -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG
	sb.set_border_width_all(1)
	sb.border_color = Palette.BORDER_NONE
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 5
	sb.corner_radius_bottom_left = 5
	sb.corner_radius_bottom_right = 0
	sb.set_content_margin_all(6.0)
	return sb


func _btn_normal() -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.BTN_BG
	sb.set_border_width_all(1)
	sb.border_color = Palette.BTN_EDGE
	sb.border_width_bottom = 2
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 4
	sb.corner_radius_bottom_left = 4
	sb.corner_radius_bottom_right = 0
	sb.content_margin_left = 14.0
	sb.content_margin_right = 14.0
	sb.content_margin_top = 6.0
	sb.content_margin_bottom = 6.0
	return sb


func _btn_hover() -> StyleBoxFlat:
	var sb := _btn_normal()
	sb.bg_color = Palette.BTN_BG_HOVER
	sb.border_color = Palette.BTN_EDGE_HOVER
	sb.shadow_color = Palette.GLOW_CYAN
	sb.shadow_size = 4
	return sb


func _btn_pressed() -> StyleBoxFlat:
	var sb := _btn_normal()
	sb.bg_color = Palette.BTN_BG_PRESSED
	sb.border_color = Palette.CYAN_DIM
	sb.border_width_bottom = 1
	sb.border_width_top = 2
	sb.shadow_color = Palette.GLOW_CYAN
	sb.shadow_size = 6
	return sb


func _btn_disabled() -> StyleBoxFlat:
	var sb := _btn_normal()
	sb.bg_color = Palette.BTN_BG_OFF
	sb.border_color = Palette.BORDER_NONE
	sb.border_width_bottom = 1
	return sb


func _input_normal() -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.INPUT_BG
	sb.set_border_width_all(1)
	sb.border_color = Palette.INPUT_BORDER
	sb.border_width_top = 2
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 3
	sb.corner_radius_bottom_left = 3
	sb.corner_radius_bottom_right = 0
	sb.content_margin_left = 10.0
	sb.content_margin_right = 10.0
	sb.content_margin_top = 6.0
	sb.content_margin_bottom = 6.0
	return sb


func _input_focus() -> StyleBoxFlat:
	var sb := _input_normal()
	sb.border_color = Palette.INPUT_FOCUS
	sb.shadow_color = Palette.GLOW_CYAN
	sb.shadow_size = 4
	return sb


## CTA button — gold-framed premium action.
func cta_btn_sb() -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.CTA_BG
	sb.set_border_width_all(1)
	sb.border_width_bottom = 2
	sb.border_color = Palette.CTA_BORDER
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 4
	sb.corner_radius_bottom_left = 4
	sb.corner_radius_bottom_right = 0
	sb.content_margin_left = 14.0
	sb.content_margin_right = 14.0
	sb.content_margin_top = 6.0
	sb.content_margin_bottom = 6.0
	sb.shadow_color = Palette.GLOW_GOLD
	sb.shadow_size = 5
	return sb
