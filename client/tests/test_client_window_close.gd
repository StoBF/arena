extends SceneTree
## Programmatic production WM_CLOSE dispatch, never a mouse/OS-input claim.
var _request: HTTPRequest
func _initialize() -> void:
	_run.call_deferred()
func _run() -> void:
	var ui := root.get_node("UIManager")
	var shell := Control.new()
	root.add_child(shell)
	ui.application_shell = shell
	_request = HTTPRequest.new()
	shell.add_child(_request)
	root.get_node("AppState").clear_tokens()
	print("[ClientWindowClose] post-logout pending request owner=",_request.get_path())
	root.propagate_notification(Node.NOTIFICATION_WM_CLOSE_REQUEST)
	root.close_requested.emit()
	root.close_requested.emit()
	ui.navigate_to("PlayerHub")
	assert(ui._current_scene_name == "", "late login navigation cannot create new polling pages during close")
	for i in range(5):
		await process_frame
	assert(is_instance_valid(shell) and ui._closing,"WM_CLOSE preserves owners while pending read finishes")
	_request.queue_free()
	print("[ClientWindowClose] delayed request completed; shared close route may now quit")
