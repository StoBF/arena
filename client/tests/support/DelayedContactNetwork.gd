extends "res://autoload/NetworkManager.gd"
## Loaded after autoload initialization by the contact lifetime regression.
signal release_response
var completed := 0
var response := {"ok":true,"items":[{"id":1,"nickname":"Other"}]}
func _ready() -> void:
	pass
func get_json(_path: String, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	await release_response
	completed += 1
	return response.duplicate(true)
