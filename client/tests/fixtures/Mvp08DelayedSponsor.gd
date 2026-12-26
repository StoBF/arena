extends "res://scripts/ui/experience/SponsorPlacement.gd"
## Controlled transport fixture; all refresh/context/render logic is production.
signal release_response
var waiting_json := false
var requests := 0


func _json_request(_path: String, _body: Dictionary, receiver_method: String, context: Dictionary = {}) -> void:
	requests += 1
	waiting_json = true
	var response := {"ok": true, "schema_version": 1, "billable": false,
		"context_key": "match:42", "measurement": "untrusted_nonbillable", "presentation_nonce": "fixture-delayed",
		"placements": [{"code": "prematch_card", "fallback": false, "campaign_id": 91, "creative_id": 92,
			"sponsor_name": "Fictional delayed fixture", "creative": {"format": "text", "text": "Late active response"}}]}
	release_response.connect(_deliver.bind(receiver_method,context,response),CONNECT_ONE_SHOT)

func _deliver(receiver_method: String, context: Dictionary, response: Dictionary) -> void:
	waiting_json = false
	call(receiver_method,response,context)
