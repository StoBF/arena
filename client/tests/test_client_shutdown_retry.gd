extends SceneTree
func _initialize() -> void:
	_run.call_deferred()
func _run() -> void:
	var ui: Node = load("res://tests/support/ShortClientShutdownUI.gd").new()
	root.add_child(ui)
	var shell := Control.new()
	root.add_child(shell)
	ui.application_shell = shell
	var request := HTTPRequest.new()
	shell.add_child(request)
	ui.request_quit()
	assert(ui._closing,"first close starts one drain")
	var deadline := Time.get_ticks_msec()+1000
	while ui._closing and Time.get_ticks_msec() < deadline:
		await process_frame
	assert(not ui._closing,"timeout resets closing flag without quitting")
	assert(is_instance_valid(ui._close_label) and ui._close_label.text.contains("повторіть"),"timeout retains actionable Ukrainian overlay")
	assert(is_instance_valid(request),"timeout preserves pending request owner")
	request.queue_free()
	await process_frame
	ui.request_quit()
	assert(ui._closing,"second close accepts retry after timeout")
	print("[ClientShutdownRetry] checks=5 failures=[]; retry must now drain and quit")
