extends RefCounted
## Shared command-grid styling. Layout and navigation remain owned by their scenes.
const Text := preload("res://scripts/ui/experience/ExperienceText.gd")
const BG := Palette.BG_BASE
const PANEL := Palette.PANEL_BG
const CYAN := Palette.CYAN
const GOLD := Palette.ORANGE
const MUTED := Palette.TEXT_SECONDARY

static func panel(accent: Color = Palette.BORDER_DIM) -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = PANEL
	style.border_color = accent
	style.set_border_width_all(1)
	style.border_width_left = 2
	style.corner_radius_top_left = 2
	style.corner_radius_top_right = 9
	style.corner_radius_bottom_left = 9
	style.corner_radius_bottom_right = 2
	style.set_content_margin_all(10)
	return style

static func label(value: String, font_size: int = 14, color: Color = MUTED) -> Label:
	var result := Label.new()
	result.text = value
	result.add_theme_font_size_override("font_size", font_size)
	result.add_theme_color_override("font_color", color)
	result.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	return result

static func button(value: String, callback: Callable, primary: bool = false) -> Button:
	var result := Button.new()
	result.text = value
	result.custom_minimum_size.y = 44
	result.add_theme_font_size_override("font_size", 15)
	result.pressed.connect(callback)
	if primary:
		result.theme_type_variation = "NeonPrimaryButton"
	return result

static func install(scene: Control, title_key: String) -> void:
	scene.theme = ThemeController.grid_theme
	var background := scene.get_node_or_null("BG") as ColorRect
	if background != null:
		background.color = BG
	var layout := scene.get_node_or_null("MainLayout") as VBoxContainer
	if layout == null:
		return
	layout.add_theme_constant_override("separation", 8)
	layout.offset_left = 10
	layout.offset_right = -10
	layout.offset_top = 8
	layout.offset_bottom = -8
	var header := header(title_key)
	layout.add_child(header)
	layout.move_child(header, 0)
	for node: Node in scene.find_children("*", "PanelContainer", true, false):
		(node as PanelContainer).add_theme_stylebox_override("panel", panel())
	var captions := {"SettingsBtn": "settings", "AuctionBtn": "market", "GenerateBtn": "generation", "ArenaBtn": "arena", "HeroBtn": "heroes", "WarehouseBtn": "warehouse", "LogoutBtn": "logout", "BackBtn": "back", "ExitBtn": "exit"}
	for name: String in captions:
		var control := scene.find_child(name, true, false) as Button
		if control != null:
			control.text = Text.text(captions[name])
			control.add_theme_font_size_override("font_size", 14)
			control.custom_minimum_size.y = 44
			control.tooltip_text = control.text
			control.clip_text = true
			var font: Font = control.get_theme_font("font")
			var horizontal_padding := 20.0
			for state: String in ["normal", "hover", "pressed", "disabled"]:
				horizontal_padding = maxf(horizontal_padding, control.get_theme_stylebox(state).get_minimum_size().x)
			control.custom_minimum_size.x = ceilf(font.get_string_size(control.text, HORIZONTAL_ALIGNMENT_LEFT, -1, 14).x) + horizontal_padding
	var grid := scene.find_child("GridContainer", true, false) as GridContainer
	if grid != null:
		var responsive := func() -> void:
			grid.columns = 5 if scene.size.x >= 1200 else 3
		responsive.call()
		scene.resized.connect(responsive)
	var top_row := scene.find_child("TopBarContent", true, false) as HBoxContainer
	if top_row != null:
		top_row.add_theme_constant_override("separation", 4)
		# Local navigation wraps at narrow widths without changing any existing paths.
		var center := top_row.get_node_or_null("CenterContainer") as CenterContainer
		if center != null:
			center.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if grid != null:
			grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL

static func header(title_key: String) -> PanelContainer:
	var header := PanelContainer.new()
	header.name = "ExperienceHeader"
	header.add_theme_stylebox_override("panel", panel(CYAN))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 14)
	header.add_child(row)
	var brand := label("ARENA // HERO MANAGER", 19, Palette.TEXT_BRIGHT)
	brand.autowrap_mode = TextServer.AUTOWRAP_OFF
	row.add_child(brand)
	var title := label(Text.text(title_key).to_upper(), 13, CYAN)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(title)
	var locale := OptionButton.new()
	locale.name = "ExperienceLanguage"
	for value: String in ["English", "Українська", "Polski"]:
		locale.add_item(value)
	locale.select(maxi(0, ["en", "uk", "pl"].find(Text.Language.current_locale())))
	locale.item_selected.connect(func(index: int) -> void:
		Text.Language.set_locale(["en", "uk", "pl"][index])
		if UIManager._current_scene_name != "":
			UIManager.navigate_to(UIManager._current_scene_name)
	)
	row.add_child(locale)
	return header
