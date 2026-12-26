extends HTTPRequest
## Optional presentation read/report with no scene-owned suspended coroutine.
## The recipient is weak. Root-owned transport finishes its existing bounded
## request even after navigation, without blocking view removal on a worker.
## Configure and add to SceneTree.root before calling send.
var _recipient: WeakRef
var _method_name := ""
var _context: Dictionary = {}
var _json_response := false
var _delivered := false

func send(recipient: Node, method_name: String, context: Dictionary, url: String,
		headers: PackedStringArray, method: int = HTTPClient.METHOD_GET,
		body: String = "", json_response: bool = false) -> void:
	_recipient = weakref(recipient)
	_method_name = method_name
	_context = context.duplicate(true)
	_json_response = json_response
	request_completed.connect(_completed)
	if request(url,headers,method,body) != OK:
		_deliver.call_deferred({})

func _completed(result: int, code: int, headers: PackedStringArray, body: PackedByteArray) -> void:
	var response := {"result":result,"status":code,"headers":headers,"bytes":body}
	if _json_response:
		response = {}
		if result == HTTPRequest.RESULT_SUCCESS and code == 200:
			var parsed: Variant = JSON.parse_string(body.get_string_from_utf8())
			if parsed is Dictionary:
				response = parsed
				response["ok"] = true
	_deliver(response)

func _deliver(response: Dictionary) -> void:
	if _delivered:
		return
	_delivered = true
	queue_free()
	var recipient: Node = _recipient.get_ref() if _recipient != null else null
	if is_instance_valid(recipient) and recipient.is_inside_tree() and not recipient.is_queued_for_deletion():
		recipient.call(_method_name,response,_context)

func _exit_tree() -> void:
	_delivered = true
	queue_free()
