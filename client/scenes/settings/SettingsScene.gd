extends Control
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Style := preload("res://scripts/ui/experience/ExperienceStyle.gd")

var _resolution_option: OptionButton
var _display_mode_option: OptionButton
var _status_label: Label
var _resolution_values: Array[Vector2i] = []
var _display_modes: Array[String] = []
var _result_sounds: CheckBox
var _reduced_motion: CheckBox
var _neutral_billboards: CheckBox
var _combat_sounds: CheckBox
var _combat_volume: HSlider
var _combat_volume_value: Label
var _settings_panel: PanelContainer


func _ready() -> void:
	theme = ThemeController.grid_theme
	_build_ui()
	resized.connect(_fit_settings_panel)
	_fit_settings_panel()
	_load_current_values()


func _build_ui() -> void:
	var bg: ColorRect = ColorRect.new()
	bg.name = "SettingsBackground"
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	bg.color = Palette.BG_BASE
	add_child(bg)

	var center: CenterContainer = CenterContainer.new()
	center.name = "SettingsCenter"
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(center)

	var panel: PanelContainer = PanelContainer.new()
	_settings_panel = panel
	panel.name = "SettingsPanel"
	panel.custom_minimum_size = Vector2(620.0, 400.0)
	panel.add_theme_stylebox_override("panel", Style.panel(Palette.CYAN_DIM))
	center.add_child(panel)

	var margin: MarginContainer = MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 18)
	margin.add_theme_constant_override("margin_top", 18)
	margin.add_theme_constant_override("margin_right", 18)
	margin.add_theme_constant_override("margin_bottom", 18)
	panel.add_child(margin)

	var scroll := ScrollContainer.new()
	scroll.name = "SettingsScroll"
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	margin.add_child(scroll)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "SettingsBox"
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", 12)
	scroll.add_child(box)
	box.add_child(Style.header("settings"))

	var title: Label = Label.new()
	title.text = Words.text("settings")
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	title.add_theme_font_size_override("font_size", 22)
	box.add_child(title)

	box.add_child(_field_label(Words.text("resolution")))
	_resolution_option = OptionButton.new()
	_resolution_option.name = "ResolutionOption"
	_resolution_option.custom_minimum_size.y = 44
	box.add_child(_resolution_option)

	box.add_child(_field_label(Words.text("display_mode")))
	_display_mode_option = OptionButton.new()
	_display_mode_option.name = "DisplayModeOption"
	_display_mode_option.custom_minimum_size.y = 44
	box.add_child(_display_mode_option)
	_reduced_motion = CheckBox.new()
	_reduced_motion.name = "ReducedMotionOption"
	_reduced_motion.text = Words.text("reduced_motion")
	_reduced_motion.tooltip_text = Words.text("motion_note")
	box.add_child(_reduced_motion)
	_neutral_billboards = CheckBox.new()
	_neutral_billboards.name = "NeutralBillboardsOption"
	_neutral_billboards.text = Words.text("neutral_billboards")
	box.add_child(_neutral_billboards)
	_result_sounds = CheckBox.new()
	_result_sounds.name = "BattleResultSoundsOption"
	_result_sounds.text = preload("res://scripts/arena/ArenaText.gd").text("battle_result_sounds")
	box.add_child(_result_sounds)
	_combat_sounds = CheckBox.new()
	_combat_sounds.name = "CombatSoundsOption"
	_combat_sounds.text = Words.text("combat_sounds")
	box.add_child(_combat_sounds)
	var audio_row := HBoxContainer.new()
	audio_row.add_theme_constant_override("separation", 10)
	box.add_child(audio_row)
	audio_row.add_child(_field_label(Words.text("combat_volume")))
	_combat_volume = HSlider.new()
	_combat_volume.name = "CombatVolumeOption"
	_combat_volume.min_value = 0
	_combat_volume.max_value = 100
	_combat_volume.step = 1
	_combat_volume.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_combat_volume.custom_minimum_size = Vector2(130, 32)
	_combat_volume.tooltip_text = Words.text("combat_volume")
	audio_row.add_child(_combat_volume)
	_combat_volume_value = Label.new()
	_combat_volume_value.custom_minimum_size.x = 48
	audio_row.add_child(_combat_volume_value)
	_combat_volume.value_changed.connect(func(value: float) -> void: _combat_volume_value.text = "%d%%" % int(value))
	box.add_child(Style.label(Words.text("motion_note"), 12))

	_status_label = Label.new()
	_status_label.name = "StatusLabel"
	_status_label.text = ""
	_status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_status_label)

	var button_row: HBoxContainer = HBoxContainer.new()
	button_row.alignment = BoxContainer.ALIGNMENT_END
	button_row.add_theme_constant_override("separation", 8)
	box.add_child(button_row)

	var apply_btn: Button = Button.new()
	apply_btn.name = "ApplySettingsButton"
	apply_btn.text = Words.text("apply")
	apply_btn.custom_minimum_size = Vector2(156.0, 48.0)
	apply_btn.theme_type_variation = "NeonPrimaryButton"
	apply_btn.pressed.connect(_on_apply_pressed)
	button_row.add_child(apply_btn)

	var back_btn: Button = Button.new()
	back_btn.text = Words.text("back")
	back_btn.custom_minimum_size = Vector2(120.0, 48.0)
	back_btn.pressed.connect(_on_back_pressed)
	button_row.add_child(back_btn)


func _load_current_values() -> void:
	ClientSettings.load_settings()
	_resolution_values = ClientSettings.common_resolutions()
	_display_modes = ClientSettings.display_modes()

	_resolution_option.clear()
	for resolution: Vector2i in _resolution_values:
		_resolution_option.add_item(ClientSettings.resolution_label(resolution))

	_display_mode_option.clear()
	for mode: String in _display_modes:
		_display_mode_option.add_item(Words.text(mode))

	var snapshot: Dictionary = ClientSettings.get_settings_snapshot()
	_reduced_motion.button_pressed = bool(snapshot.get("reduced_motion", false))
	_neutral_billboards.button_pressed = bool(snapshot.get("neutral_billboards", false))
	_result_sounds.button_pressed = ClientSettings.result_sounds_enabled()
	_combat_sounds.button_pressed = ClientSettings.combat_sounds_enabled()
	_combat_volume.value = ClientSettings.combat_sounds_volume() * 100.0
	var resolution_variant: Variant = snapshot.get("resolution", ClientSettings.DEFAULT_RESOLUTION)
	var current_resolution: Vector2i = ClientSettings.DEFAULT_RESOLUTION
	if resolution_variant is Vector2i:
		current_resolution = resolution_variant
	else:
		current_resolution = Vector2i(
			int(snapshot.get("width", ClientSettings.DEFAULT_RESOLUTION.x)),
			int(snapshot.get("height", ClientSettings.DEFAULT_RESOLUTION.y)),
		)
	var current_mode: String = str(snapshot.get("display_mode", ClientSettings.DEFAULT_DISPLAY_MODE))
	_select_resolution(current_resolution)
	_select_display_mode(current_mode)
	_set_status("%s: %s, %s" % [Words.text("current"), ClientSettings.resolution_label(current_resolution), Words.text(current_mode)])


func _on_apply_pressed() -> void:
	var resolution_index: int = _resolution_option.selected
	var mode_index: int = _display_mode_option.selected
	if resolution_index < 0 or resolution_index >= _resolution_values.size():
		_set_status(Words.text("select_resolution"))
		return
	if mode_index < 0 or mode_index >= _display_modes.size():
		_set_status(Words.text("select_display_mode"))
		return
	var resolution: Vector2i = _resolution_values[resolution_index]
	var mode: String = _display_modes[mode_index]
	ClientSettings.set_display_settings(resolution, mode, true)
	ClientSettings.set_reduced_motion(_reduced_motion.button_pressed)
	ClientSettings.set_neutral_billboards(_neutral_billboards.button_pressed)
	ClientSettings.set_result_sounds_enabled(_result_sounds.button_pressed)
	ClientSettings.set_combat_sound_settings(_combat_sounds.button_pressed, _combat_volume.value / 100.0)
	_set_status("%s: %s, %s" % [Words.text("saved"), ClientSettings.resolution_label(resolution), Words.text(mode)])


func _on_back_pressed() -> void:
	UIManager.navigate_back("PlayerHub")


func _select_resolution(value: Vector2i) -> void:
	for i: int in range(_resolution_values.size()):
		if _resolution_values[i] == value:
			_resolution_option.select(i)
			return
	for i: int in range(_resolution_values.size()):
		if _resolution_values[i] == ClientSettings.DEFAULT_RESOLUTION:
			_resolution_option.select(i)
			return
	_resolution_option.select(0)


func _select_display_mode(value: String) -> void:
	for i: int in range(_display_modes.size()):
		if _display_modes[i] == value:
			_display_mode_option.select(i)
			return
	_display_mode_option.select(0)


func _field_label(text: String) -> Label:
	var label: Label = Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", 15)
	return label


func _set_status(text: String) -> void:
	if _status_label != null:
		_status_label.text = text


func _fit_settings_panel() -> void:
	if _settings_panel == null:
		return
	# Settings also lives inside the app's reserved chat/sidebar work area.
	# The inner content scrolls at small sizes instead of pushing Apply outside.
	_settings_panel.custom_minimum_size = Vector2(minf(620.0, maxf(320.0, size.x - 24.0)), minf(680.0, maxf(240.0, size.y - 24.0)))
