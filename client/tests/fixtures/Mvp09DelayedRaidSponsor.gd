extends "res://scripts/ui/experience/SponsorPlacement.gd"
## Controlled JSON transport only; request, identity, cache, rendering and UI
## lifecycle remain the production implementations. Never calls a live API.
signal release_response
var response: Dictionary = {}
var requests: Array[Dictionary] = []
var hold := false
var waiting := false


func _json_request(path: String, body: Dictionary, receiver_method: String, context: Dictionary = {}) -> void:
	requests.append({"path": path, "body": body.duplicate(true)})
	var captured := response.duplicate(true)
	if hold:
		waiting = true
		release_response.connect(_deliver.bind(receiver_method,context,captured),CONNECT_ONE_SHOT)
	else:
		_deliver.call_deferred(receiver_method,context,captured)

func _deliver(receiver_method: String, context: Dictionary, captured: Dictionary) -> void:
	waiting = false
	call(receiver_method,captured,context)
