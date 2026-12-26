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
	"Settings": "res://scenes/settings/SettingsScene.tscn",
	"Medical": "res://scenes/medical/MedicalScene.tscn",
	"CombatReplay": "res://scenes/debug/CombatReplayScene.tscn",
}

var application_shell: Control
var global_chat_dock: Control

var _current_scene: Node = null
var _viewport: Node = null
var _current_scene_name: String = ""
var _history: Array[String] = []
var _closing := false
var _close_label: Label
const Shutdown := preload("res://scripts/ClientShutdown.gd")


func _ready() -> void:
	# Window close and in-game Exit use the same owned-operation lifecycle.
	get_tree().auto_accept_quit = false
	get_tree().root.close_requested.connect(request_quit)
	print("[UIManager] Ready")


func request_quit() -> void:
	if _closing:
		return
	_closing = true
	Shutdown.stop_periodic_reads(get_tree(), application_shell)
	if not is_instance_valid(_close_label):
		var layer := CanvasLayer.new()
		layer.layer = 10000
		add_child(layer)
		var cover := ColorRect.new()
		cover.color = Color(0.01, 0.02, 0.03, 0.95)
		cover.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		layer.add_child(cover)
		var center := CenterContainer.new()
		center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		cover.add_child(center)
		_close_label = Label.new()
		_close_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		center.add_child(_close_label)
	_close_label.text = "Завершення гри…"
	_drain_and_quit.call_deferred()


func _drain_and_quit(timeout_ms: int = 35000) -> void:
	var result := await Shutdown.wait_for_requests(get_tree(), timeout_ms)
	print("[UIManager] Shutdown drain ", JSON.stringify(result))
	if not result.ok:
		_closing = false
		_close_label.text = "Не вдалося завершити мережеві операції.\nЗачекайте та повторіть закриття вікна.\nПодробиці: журнал клієнта, рядок Shutdown drain."
		return
	get_tree().quit()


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
	if _closing:
		return
	if _viewport == null:
		push_error("[UIManager] No viewport set - cannot navigate to %s" % scene_name)
		return

	var path: String = str(SCENE_MAP.get(scene_name, ""))
	if path == "":
		push_warning("[UIManager] Scene not yet implemented: %s" % scene_name)
		return

	print("[UIManager] Navigating to: %s path=%s" % [scene_name, path])
	var scene_res: Resource = load(path)
	if scene_res == null:
		push_error("[UIManager] Failed to load scene: %s" % path)
		return
	var packed_scene: PackedScene = scene_res as PackedScene
	if packed_scene == null:
		push_error("[UIManager] Loaded resource is not a scene: %s" % path)
		return

	if record_history and _current_scene_name != "" and _current_scene_name != scene_name:
		_history.append(_current_scene_name)
		if _history.size() > 50:
			_history.pop_front()

	# Finish old scene subscriptions before the new scene opens its connections.
	if _current_scene != null:
		if _current_scene.get_parent() != null:
			_current_scene.get_parent().remove_child(_current_scene)
		_current_scene.queue_free()
		_current_scene = null

	var instance: Node = packed_scene.instantiate()
	_viewport.add_child(instance)
	_install_orbital_backdrop(instance, scene_name)
	_current_scene = instance
	_current_scene_name = scene_name

	EventBus.scene_change_requested.emit(scene_name)
	print("[UIManager] Scene loaded: %s path=%s root=%s" % [scene_name, path, instance.name])


func _install_orbital_backdrop(instance: Node, scene_name: String) -> void:
	# Replay owns a real 3D canvas and deliberately receives no wallpaper.
	if scene_name == "CombatReplay" or not (instance is Control):
		return
	for child in instance.get_children():
		if child is ColorRect and child.name in ["BG", "Background", "WarehouseBackground", "SettingsBackground", "MedicalBackground"]:
			child.hide()
	var backdrop := preload("res://scripts/ui/components/OrbitalBackdrop.gd").new()
	backdrop.name = "OrbitalBackdrop"
	instance.add_child(backdrop)
	instance.move_child(backdrop, 0)
	backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	backdrop.set_route(scene_name)
