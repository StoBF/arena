extends Node
## Scene navigation manager.
## Scenes are loaded by name and placed into the viewport.

const SCENE_MAP := {
	"Login": "res://scenes/auth/LoginScene.tscn",
	"Register": "res://scenes/auth/RegisterScene.tscn",
	"PlayerHub": "res://scenes/hub/PlayerHubScene.tscn",
	"Hero": "res://scenes/hero/HeroScene.tscn",
	"HeroDetail": "res://scenes/hero/HeroScene.tscn",
	"DeletedHeroes": "res://scenes/hero/DeletedHeroesScene.tscn",
	"Generate": "res://scenes/generation/HeroGenerationScene.tscn",
	"Auction": "res://scenes/auction/AuctionScene.tscn",
	"Arena": "res://scenes/arena/ArenaScene.tscn",
	"Warehouse": "res://scenes/warehouse/WarehouseScene.tscn",
	"CombatReplay": "res://scenes/debug/CombatReplayScene.tscn",
}

var _current_scene: Node = null
var _viewport: Node = null
var _current_scene_name: String = ""
var _history: Array[String] = []


func _ready() -> void:
	print("[UIManager] Ready")


func set_viewport(node: Node) -> void:
	_viewport = node
	print("[UIManager] Viewport set: %s" % str(node))


func navigate_to(scene_name: String) -> void:
	_navigate_to(scene_name, true)


func navigate_back(fallback_scene_name: String = "PlayerHub") -> void:
	var target_scene: String = fallback_scene_name
	while not _history.is_empty():
		var candidate: String = _history.pop_back()
		if candidate != "" and candidate != _current_scene_name:
			target_scene = candidate
			break
	print("[UIManager] Navigating back to: %s fallback=%s" % [target_scene, fallback_scene_name])
	_navigate_to(target_scene, false)


func _navigate_to(scene_name: String, record_history: bool) -> void:
	if _viewport == null:
		push_error("[UIManager] No viewport set - cannot navigate to %s" % scene_name)
		return

	var path: String = str(SCENE_MAP.get(scene_name, ""))
	if path == "":
		push_warning("[UIManager] Scene not yet implemented: %s" % scene_name)
		return

	print("[UIManager] Navigating to: %s path=%s" % [scene_name, path])
	if record_history and _current_scene_name != "" and _current_scene_name != scene_name:
		_history.append(_current_scene_name)

	if _current_scene != null:
		_current_scene.queue_free()
		_current_scene = null

	var scene_res: Resource = load(path)
	if scene_res == null:
		push_error("[UIManager] Failed to load scene: %s" % path)
		return
	var packed_scene: PackedScene = scene_res as PackedScene
	if packed_scene == null:
		push_error("[UIManager] Loaded resource is not a scene: %s" % path)
		return

	var instance: Node = packed_scene.instantiate()
	_viewport.add_child(instance)
	_current_scene = instance
	_current_scene_name = scene_name

	EventBus.scene_change_requested.emit(scene_name)
	print("[UIManager] Scene loaded: %s path=%s root=%s" % [scene_name, path, instance.name])
