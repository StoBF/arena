extends RefCounted
## Finish already dispatched operations while their scene-owned awaiters live.
## Never cancel a request, replay a mutation, or change authorization at exit.

static func stop_periodic_reads(tree: SceneTree, shell: Node) -> void:
	var chat := tree.root.get_node_or_null("ChatManager")
	if chat != null:
		chat.set_process(false)
		chat.disconnect_current()
	var network := tree.root.get_node_or_null("NetworkManager")
	if network != null:
		network.set_process(false) # No new renewal attempt while closing.
	if not is_instance_valid(shell):
		return
	var nodes: Array[Node] = [shell]
	nodes.append_array(shell.find_children("*", "", true, false))
	for node: Node in nodes:
		# HTTPRequest owns a real child Timer for its deadline. Neither it nor
		# an awaited operation Timer is a periodic producer we may stop.
		if _request_owned(node) or (node is Timer and _timer_awaited(node)):
			continue
		node.set_process(false)
		node.set_physics_process(false)
		node.set_process_input(false)
		node.set_process_unhandled_input(false)
		node.set_process_unhandled_key_input(false)
		if node is Timer:
			node.stop()

static func _request_owned(node: Node) -> bool:
	var ancestor := node
	while ancestor != null:
		if ancestor is HTTPRequest:
			return true
		ancestor = ancestor.get_parent()
	return false

static func _timer_awaited(timer: Timer) -> bool:
	for connection: Dictionary in timer.timeout.get_connections():
		var callback: Callable = connection.callable
		var target: Object = callback.get_object()
		if target != null and target.get_class() == "GDScriptFunctionState":
			return true
	return false

static func wait_for_requests(tree: SceneTree, timeout_ms: int = 35000, network: Node = null) -> Dictionary:
	if network == null:
		network = tree.root.get_node("NetworkManager")
	var started := Time.get_ticks_msec()
	var quiet_frames := 0
	var active := 0
	var request_nodes := 0
	var decode_jobs := 0
	while Time.get_ticks_msec() - started < timeout_ms:
		active = network.get("_active_requests").size()
		# Refresh retries may be waiting on a timer between HTTP attempts.
		var refresh: Variant = network.get("_refresh_flight")
		if refresh is Dictionary and not refresh.is_empty() and not bool(refresh.get("complete", true)):
			active += 1
		request_nodes = tree.root.find_children("*", "HTTPRequest", true, false).size()
		# Root-owned collectors keep worker jobs alive after their optional view
		# disappears. They must finish before the engine tears down the pool.
		decode_jobs = tree.get_nodes_in_group("presentation_decode_jobs").size()
		quiet_frames = quiet_frames + 1 if active == 0 and request_nodes == 0 and decode_jobs == 0 else 0
		if quiet_frames >= 3:
			return {"ok":true,"elapsed_ms":Time.get_ticks_msec()-started,"active_requests":0,"request_nodes":0,"decode_jobs":0,"quiet_frames":quiet_frames}
		await tree.process_frame
	return {"ok":false,"elapsed_ms":Time.get_ticks_msec()-started,"active_requests":active,"request_nodes":request_nodes,"decode_jobs":decode_jobs,"quiet_frames":quiet_frames}
