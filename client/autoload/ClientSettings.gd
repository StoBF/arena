extends Node
## Client-side display settings.
## Stored in user:// so resolution/window mode survive client restarts.

signal settings_changed(settings: Dictionary)

const CONFIG_PATH := "user://client_settings.cfg"
const ReplayTrace := preload("res://scripts/debug/ReplayTemporalTrace.gd")
const SECTION_DISPLAY := "display"
const DEFAULT_RESOLUTION := Vector2i(1920, 1080)
const DEFAULT_DISPLAY_MODE := "windowed"
const COMMON_RESOLUTION_STRINGS := [
	"1024x768",
	"1280x720",
	"1366x768",
	"1600x900",
	"1920x1080",
	"2560x1440",
	"3840x2160",
]
const DISPLAY_MODES := ["windowed", "borderless", "fullscreen"]

var _config: ConfigFile = ConfigFile.new()
var _resolution: Vector2i = DEFAULT_RESOLUTION
var _display_mode: String = DEFAULT_DISPLAY_MODE
var _loaded: bool = false
var _reduced_motion: bool = false
var _neutral_billboards: bool = false


func _ready() -> void:
	load_settings()


func load_settings() -> void:
	var err: int = _config.load(CONFIG_PATH)
	if err != OK:
		_resolution = DEFAULT_RESOLUTION
		_display_mode = DEFAULT_DISPLAY_MODE
		_reduced_motion = false
		_neutral_billboards = false
		_loaded = true
		_save()
		return

	var width: int = int(_config.get_value(SECTION_DISPLAY, "width", DEFAULT_RESOLUTION.x))
	var height: int = int(_config.get_value(SECTION_DISPLAY, "height", DEFAULT_RESOLUTION.y))
	_resolution = _sanitize_resolution(Vector2i(width, height))
	_display_mode = _sanitize_display_mode(str(_config.get_value(SECTION_DISPLAY, "mode", DEFAULT_DISPLAY_MODE)))
	_reduced_motion = bool(_config.get_value("presentation", "reduced_motion", false))
	_neutral_billboards = bool(_config.get_value("presentation", "neutral_billboards", false))
	_loaded = true


func apply_display_settings() -> void:
	if not _loaded:
		load_settings()

	var mode: String = _sanitize_display_mode(_display_mode)
	ReplayTrace.writer(get_tree().root, "mode", DisplayServer.WINDOW_MODE_FULLSCREEN if mode == "fullscreen" else DisplayServer.WINDOW_MODE_WINDOWED, "ClientSettings.apply_display_settings:window_mode")
	if mode != "fullscreen":
		ReplayTrace.writer(get_tree().root, "size", _resolution, "ClientSettings.apply_display_settings:native_window_size")
	match mode:
		"fullscreen":
			DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_BORDERLESS, false)
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
		"borderless":
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
			DisplayServer.window_set_size(_resolution)
			DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_BORDERLESS, true)
			_center_window(_resolution)
		_:
			DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_BORDERLESS, false)
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
			DisplayServer.window_set_size(_resolution)
			_center_window(_resolution)
	print("[ClientSettings] Display applied resolution=%dx%d mode=%s" % [_resolution.x, _resolution.y, mode])


func set_display_settings(resolution: Vector2i, display_mode: String, apply_now: bool = true) -> void:
	_resolution = _sanitize_resolution(resolution)
	_display_mode = _sanitize_display_mode(display_mode)
	_save()
	if apply_now:
		apply_display_settings()
	settings_changed.emit(get_settings_snapshot())


func get_settings_snapshot() -> Dictionary:
	return {
		"resolution": _resolution,
		"width": _resolution.x,
		"height": _resolution.y,
		"display_mode": _display_mode,
		"reduced_motion": _reduced_motion,
		"neutral_billboards": _neutral_billboards,
		"combat_sounds": combat_sounds_enabled(),
		"combat_volume": combat_sounds_volume(),
	}


func reduced_motion_enabled() -> bool:
	if not _loaded:
		load_settings()
	return _reduced_motion


func set_reduced_motion(enabled: bool) -> void:
	_reduced_motion = enabled
	_save()
	settings_changed.emit(get_settings_snapshot())


func neutral_billboards_enabled() -> bool:
	if not _loaded:
		load_settings()
	return _neutral_billboards


func set_neutral_billboards(enabled: bool) -> void:
	_neutral_billboards = enabled
	_save()
	settings_changed.emit(get_settings_snapshot())


func common_resolutions() -> Array[Vector2i]:
	var values: Array[Vector2i] = []
	for entry: String in COMMON_RESOLUTION_STRINGS:
		values.append(_parse_resolution(entry, DEFAULT_RESOLUTION))
	return values


func display_modes() -> Array[String]:
	var values: Array[String] = []
	for mode: String in DISPLAY_MODES:
		values.append(mode)
	return values


func resolution_label(resolution: Vector2i) -> String:
	return "%dx%d" % [resolution.x, resolution.y]


func _save() -> void:
	_config.set_value(SECTION_DISPLAY, "width", _resolution.x)
	_config.set_value(SECTION_DISPLAY, "height", _resolution.y)
	_config.set_value(SECTION_DISPLAY, "mode", _display_mode)
	_config.set_value("presentation", "reduced_motion", _reduced_motion)
	_config.set_value("presentation", "neutral_billboards", _neutral_billboards)
	var err: int = _config.save(CONFIG_PATH)
	if err != OK:
		push_warning("[ClientSettings] Failed to save %s err=%d" % [CONFIG_PATH, err])


func _sanitize_resolution(value: Vector2i) -> Vector2i:
	var width: int = max(640, int(value.x))
	var height: int = max(360, int(value.y))
	return Vector2i(width, height)


func _sanitize_display_mode(value: String) -> String:
	var normalized: String = value.strip_edges().to_lower()
	if DISPLAY_MODES.has(normalized):
		return normalized
	return DEFAULT_DISPLAY_MODE


func _parse_resolution(text: String, fallback: Vector2i) -> Vector2i:
	var parts: PackedStringArray = text.to_lower().split("x")
	if parts.size() != 2:
		return fallback
	return _sanitize_resolution(Vector2i(int(parts[0]), int(parts[1])))


func _center_window(size: Vector2i) -> void:
	var screen_size: Vector2i = DisplayServer.screen_get_size()
	var x: int = max(0, int((screen_size.x - size.x) / 2))
	var y: int = max(0, int((screen_size.y - size.y) / 2))
	DisplayServer.window_set_position(Vector2i(x, y))


func result_sounds_enabled() -> bool:
	return bool(_config.get_value("audio", "result_sounds", true))


func set_result_sounds_enabled(enabled: bool) -> void:
	_config.set_value("audio", "result_sounds", enabled)
	_save()
	settings_changed.emit(get_settings_snapshot())


func combat_sounds_enabled() -> bool:
	return bool(_config.get_value("audio", "combat_sounds", true))


func combat_sounds_volume() -> float:
	return clampf(float(_config.get_value("audio", "combat_volume", 0.65)), 0.0, 1.0)


func set_combat_sound_settings(enabled: bool, volume: float) -> void:
	_config.set_value("audio", "combat_sounds", enabled)
	_config.set_value("audio", "combat_volume", clampf(volume, 0.0, 1.0))
	_save()
	settings_changed.emit(get_settings_snapshot())
