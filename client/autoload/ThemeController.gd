extends Node
## Orbital Circuit theme. Native StyleBoxes are built once and shared by controls.

var grid_theme: Theme
var chat_theme: Theme


func _init() -> void:
	grid_theme = _build_theme()
	chat_theme = _build_chat_theme()


func _ready() -> void:
	print("[ThemeController] Command grid theme ready")


func _build_theme() -> Theme:
	var t := Theme.new()
	var font := SystemFont.new()
	font.font_names = PackedStringArray(["Bahnschrift", "Segoe UI", "Arial"])
	t.default_font = font
	t.default_font_size = 15
	t.set_color("font_color", "Label", Palette.TEXT_PRIMARY)
	t.set_color("font_color", "RichTextLabel", Palette.TEXT_PRIMARY)
	t.set_color("default_color", "RichTextLabel", Palette.TEXT_PRIMARY)
	t.set_font_size("normal_font_size", "RichTextLabel", 14)
	t.set_color("font_color", "ItemList", Palette.TEXT_PRIMARY)
	t.set_color("font_selected_color", "ItemList", Palette.TEXT_BRIGHT)
	t.set_color("guide_color", "Tree", Palette.BORDER_FAINT)
	t.set_color("font_color", "Tree", Palette.TEXT_PRIMARY)
	t.set_color("font_selected_color", "Tree", Palette.TEXT_BRIGHT)
	t.set_stylebox("panel", "PanelContainer", _panel_sb())

	_install_button(t, "Button")
	_install_button(t, "OptionButton")
	t.set_font_size("font_size", "OptionButton", 14)
	t.set_constant("h_separation", "OptionButton", 10)
	_install_input(t, "LineEdit")
	_install_input(t, "TextEdit")
	t.set_color("selection_color", "LineEdit", Color("245e78"))
	t.set_color("selection_color", "TextEdit", Color("245e78"))
	t.set_color("font_color", "CheckBox", Palette.TEXT_PRIMARY)
	t.set_color("font_hover_color", "CheckBox", Palette.CYAN)
	t.set_color("font_disabled_color", "CheckBox", Palette.TEXT_MUTED)

	for type_name: String in ["ItemList", "Tree"]:
		t.set_stylebox("panel", type_name, _input_normal())
		t.set_stylebox("selected", type_name, _btn_pressed())
		t.set_stylebox("selected_focus", type_name, _btn_pressed())
		t.set_stylebox("focus", type_name, _focus_sb())
	for type_name: String in ["TabBar", "TabContainer"]:
		t.set_stylebox("panel", type_name, _panel_sb())
		t.set_stylebox("tab_selected", type_name, _btn_pressed())
		t.set_stylebox("tab_unselected", type_name, _btn_normal())
		t.set_stylebox("tab_hovered", type_name, _btn_hover())
		t.set_stylebox("tab_disabled", type_name, _btn_disabled())
		t.set_stylebox("tab_focus", type_name, _focus_sb())
		t.set_color("font_selected_color", type_name, Palette.CYAN)
		t.set_color("font_unselected_color", type_name, Palette.TEXT_SECONDARY)
		t.set_color("font_hovered_color", type_name, Palette.TEXT_BRIGHT)
		t.set_color("font_disabled_color", type_name, Palette.TEXT_MUTED)
		t.set_font_size("font_size", type_name, 14)
		t.set_constant("h_separation", type_name, 14)

	t.set_stylebox("panel", "PopupMenu", _panel_sb())
	t.set_stylebox("hover", "PopupMenu", _btn_hover(true))
	t.set_color("font_color", "PopupMenu", Palette.TEXT_PRIMARY)
	t.set_color("font_hover_color", "PopupMenu", Palette.TEXT_BRIGHT)
	t.set_color("font_disabled_color", "PopupMenu", Palette.TEXT_MUTED)
	t.set_font_size("font_size", "PopupMenu", 15)
	t.set_constant("v_separation", "PopupMenu", 12)
	var tooltip := _panel_sb()
	tooltip.bg_color = Palette.PANEL_BG_DEEP
	tooltip.border_color = Palette.CYAN_DIM
	tooltip.set_content_margin_all(12)
	t.set_stylebox("panel", "TooltipPanel", tooltip)
	t.set_color("font_color", "TooltipLabel", Palette.TEXT_BRIGHT)
	t.set_font_size("font_size", "TooltipLabel", 13)

	var progress_bg := _input_normal(true)
	progress_bg.set_content_margin_all(0)
	var progress_fill := _flat(Palette.CYAN_DIM, Palette.CYAN)
	progress_fill.set_content_margin_all(0)
	t.set_stylebox("background", "ProgressBar", progress_bg)
	t.set_stylebox("fill", "ProgressBar", progress_fill)
	t.set_color("font_color", "ProgressBar", Palette.TEXT_BRIGHT)
	for type_name: String in ["HScrollBar", "VScrollBar"]:
		var track := _flat(Palette.INPUT_BG, Palette.BORDER_FAINT)
		track.set_content_margin_all(5)
		var grabber := _flat(Palette.BTN_EDGE, Palette.BTN_EDGE)
		grabber.set_content_margin_all(0)
		var highlight := _flat(Palette.CYAN_DIM, Palette.CYAN)
		highlight.set_content_margin_all(0)
		t.set_stylebox("scroll", type_name, track)
		t.set_stylebox("scroll_focus", type_name, _focus_sb())
		t.set_stylebox("grabber", type_name, grabber)
		t.set_stylebox("grabber_highlight", type_name, highlight)
		t.set_stylebox("grabber_pressed", type_name, highlight)
	var separator := StyleBoxFlat.new()
	separator.bg_color = Palette.BORDER_FAINT
	separator.content_margin_top = 1
	t.set_stylebox("separator", "HSeparator", separator)

	# Preserve the legacy names used by current screens; both names have complete
	# state sets so a hovered or toggled action never changes its meaning.
	_install_accent_button(t, "OrbitalPrimaryButton", Color("102d37"), Color("194552"), Color("21545f"), Palette.CYAN)
	_install_accent_button(t, "OrbitalReadyButton", Palette.CTA_BG, Color("4b3924"), Color("5c4629"), Palette.ORANGE)
	_install_accent_button(t, "NeonPrimaryButton", Palette.CTA_BG, Color("4b3924"), Color("5c4629"), Palette.ORANGE)
	_install_accent_button(t, "OrbitalDangerButton", Color("321f26"), Color("492931"), Color("5b3038"), Palette.RED)
	_install_accent_button(t, "NeonDangerButton", Color("321f26"), Color("492931"), Color("5b3038"), Palette.RED)
	t.set_type_variation("OrbitalSecondaryButton", "Button")
	_install_button(t, "OrbitalSecondaryButton")
	t.set_type_variation("OrbitalIconButton", "Button")
	_install_button(t, "OrbitalIconButton", true)
	for pair: Array in [["CompactButton", "Button"], ["CompactOptionButton", "OptionButton"]]:
		t.set_type_variation(pair[0], pair[1])
		_install_button(t, pair[0], true)
	t.set_type_variation("CompactLineEdit", "LineEdit")
	_install_input(t, "CompactLineEdit", true)
	return t


func _build_chat_theme() -> Theme:
	# Every future chat child, including private-message fields, inherits compact
	# metrics. Page actions retain large targets without enlarging the fixed dock.
	var t := grid_theme.duplicate() as Theme
	t.default_font_size = 12
	_install_button(t, "Button", true)
	_install_button(t, "OptionButton", true)
	_install_input(t, "LineEdit", true)
	t.set_font_size("font_size", "Label", 12)
	t.set_font_size("font_size", "OptionButton", 12)
	return t


func _install_button(t: Theme, type_name: String, compact: bool = false) -> void:
	t.set_stylebox("normal", type_name, _btn_normal(compact))
	t.set_stylebox("hover", type_name, _btn_hover(compact))
	t.set_stylebox("pressed", type_name, _btn_pressed(compact))
	t.set_stylebox("hover_pressed", type_name, _btn_pressed(compact))
	t.set_stylebox("disabled", type_name, _btn_disabled(compact))
	t.set_stylebox("focus", type_name, _focus_sb())
	t.set_color("font_color", type_name, Palette.TEXT_PRIMARY)
	t.set_color("font_hover_color", type_name, Palette.CYAN)
	t.set_color("font_focus_color", type_name, Palette.TEXT_BRIGHT)
	t.set_color("font_pressed_color", type_name, Palette.TEXT_BRIGHT)
	t.set_color("font_hover_pressed_color", type_name, Palette.TEXT_BRIGHT)
	t.set_color("font_disabled_color", type_name, Palette.TEXT_MUTED)
	t.set_font_size("font_size", type_name, 12 if compact else 16)
	t.set_constant("h_separation", type_name, 8)


func _install_accent_button(t: Theme, type_name: String, background: Color, hover: Color, pressed: Color, accent: Color) -> void:
	t.set_type_variation(type_name, "Button")
	_install_button(t, type_name)
	t.set_stylebox("normal", type_name, _button_style(background, accent))
	var hovered := _button_style(hover, accent)
	hovered.shadow_color = Color(accent.r, accent.g, accent.b, 0.18)
	hovered.shadow_size = 3
	t.set_stylebox("hover", type_name, hovered)
	var down := _button_style(pressed, accent)
	t.set_stylebox("pressed", type_name, down)
	t.set_stylebox("hover_pressed", type_name, down)
	t.set_color("font_color", type_name, accent)
	t.set_color("font_hover_color", type_name, Palette.TEXT_BRIGHT)
	t.set_color("font_pressed_color", type_name, Palette.TEXT_BRIGHT)
	t.set_color("font_hover_pressed_color", type_name, Palette.TEXT_BRIGHT)


func _install_input(t: Theme, type_name: String, compact: bool = false) -> void:
	t.set_stylebox("normal", type_name, _input_normal(compact))
	t.set_stylebox("focus", type_name, _input_focus(compact))
	t.set_stylebox("read_only", type_name, _input_normal(compact))
	t.set_color("font_color", type_name, Palette.TEXT_PRIMARY)
	t.set_color("font_placeholder_color", type_name, Palette.TEXT_MUTED)
	t.set_color("font_uneditable_color", type_name, Palette.TEXT_SECONDARY)
	t.set_color("caret_color", type_name, Palette.CYAN)
	t.set_font_size("font_size", type_name, 12 if compact else 15)


func _flat(background: Color, border: Color) -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = background
	style.border_color = border
	style.set_border_width_all(1)
	style.corner_radius_top_left = 2
	style.corner_radius_top_right = 8
	style.corner_radius_bottom_left = 8
	style.corner_radius_bottom_right = 2
	return style


func _panel_sb() -> StyleBoxFlat:
	var style := _flat(Palette.PANEL_BG, Palette.BORDER_DIM)
	style.border_width_top = 2
	# Keep panel metrics stable: layout owns spacing, the theme owns appearance.
	style.set_content_margin_all(6)
	return style


func _button_style(background: Color, border: Color, compact: bool = false) -> StyleBoxFlat:
	var style := _flat(background, border)
	style.border_width_bottom = 2
	style.content_margin_left = 8.0 if compact else 18.0
	style.content_margin_right = 8.0 if compact else 18.0
	style.content_margin_top = 8.0 if compact else 14.0
	style.content_margin_bottom = 8.0 if compact else 14.0
	return style


func _btn_normal(compact: bool = false) -> StyleBoxFlat:
	return _button_style(Palette.BTN_BG, Palette.BTN_EDGE, compact)


func _btn_hover(compact: bool = false) -> StyleBoxFlat:
	var style := _button_style(Palette.BTN_BG_HOVER, Palette.CYAN, compact)
	style.shadow_color = Palette.GLOW_CYAN
	style.shadow_size = 3
	return style


func _btn_pressed(compact: bool = false) -> StyleBoxFlat:
	return _button_style(Palette.BTN_BG_PRESSED, Palette.CYAN, compact)


func _btn_disabled(compact: bool = false) -> StyleBoxFlat:
	return _button_style(Palette.BTN_BG_OFF, Palette.BORDER_FAINT, compact)


func _focus_sb() -> StyleBoxFlat:
	var style := _flat(Color.TRANSPARENT, Palette.CYAN)
	style.draw_center = false
	style.set_border_width_all(2)
	style.set_expand_margin_all(2)
	return style


func _input_normal(compact: bool = false) -> StyleBoxFlat:
	var style := _flat(Palette.INPUT_BG, Palette.INPUT_BORDER)
	style.content_margin_left = 10
	style.content_margin_right = 10
	style.content_margin_top = 8.0 if compact else 10.0
	style.content_margin_bottom = 8.0 if compact else 10.0
	return style


func _input_focus(compact: bool = false) -> StyleBoxFlat:
	var style := _input_normal(compact)
	style.border_color = Palette.CYAN
	return style


## Warm energy action; existing callers use this same shared primary treatment.
func cta_btn_sb() -> StyleBoxFlat:
	var style := _button_style(Palette.CTA_BG, Palette.ORANGE)
	style.shadow_color = Palette.GLOW_GOLD
	style.shadow_size = 3
	return style
