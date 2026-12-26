extends "res://autoload/NetworkManager.gd"
## Loaded after autoload initialization by the lifetime regression test.
var completed := 0

func _ready() -> void:
	pass

func get_json(_path: String, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	await get_tree().process_frame
	await get_tree().process_frame
	completed += 1
	return {"ok": true, "value": 42}
