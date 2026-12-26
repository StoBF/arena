extends Control
## One static, input-transparent backdrop per routed scene. Textures are loaded
## on demand and released with the scene; CombatReplay never installs one.

const PATHS := {
	"Login": "auth", "Register": "auth", "PlayerHub": "hub",
	"Hero": "hero", "HeroDetail": "hero", "Generate": "hero",
	"DeletedHeroes": "hero", "Arena": "arena", "Raid": "raid",
	"Warehouse": "warehouse", "Forge": "forge", "Auction": "auction",
	"Medical": "medical",
}

var _base: ColorRect
var _picture: TextureRect
var _veil: ColorRect
var _route := ""


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	clip_contents = true
	_base = ColorRect.new()
	_base.color = Palette.BG_VOID
	_base.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_base)
	_base.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_picture = TextureRect.new()
	_picture.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_picture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	add_child(_picture)
	_picture.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_veil = ColorRect.new()
	_veil.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_veil)
	_veil.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	resized.connect(_update_veil)
	set_route(_route)


func set_route(route: String) -> void:
	_route = route
	if not is_node_ready():
		return
	var asset: String = str(PATHS.get(route, ""))
	var path := "res://assets/backgrounds/orbital/%s.jpg" % asset
	_picture.texture = load(path) as Texture2D if asset != "" and ResourceLoader.exists(path) else null
	_update_veil()


func _update_veil() -> void:
	if _veil == null:
		return
	# Dense views get a stronger veil; auth retains the wallpaper as the entrance.
	var strength := 0.28 if _route in ["Login", "Register"] else 0.50
	if _route == "DeletedHeroes":
		strength = 0.63
	if size.x < 1100.0:
		strength = minf(strength + 0.12, 0.78)
	_veil.color = Color(0.027, 0.047, 0.075, strength)
