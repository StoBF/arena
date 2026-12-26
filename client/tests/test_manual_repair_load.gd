extends Node
func _ready() -> void:
	call_deferred("_run")
func _run() -> void:
	var failures: int = 0
	for path in ["res://scenes/Main.tscn", "res://scenes/warehouse/WarehouseScene.tscn", "res://scenes/hero/HeroScene.tscn", "res://scenes/hero/DeletedHeroesScene.tscn", "res://scenes/hero/HeroSellDialog.tscn", "res://scenes/arena/ArenaScene.tscn"]:
		var scene: PackedScene = load(path)
		if scene == null or not scene.can_instantiate():
			failures += 1
			push_error("Cannot load: " + path)
	print("[ManualRepairLoad] failures=%d" % failures)
	get_tree().quit(0 if failures == 0 else 1)
