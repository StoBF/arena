extends RefCounted
## Acceptance-only teardown. Never cancels or retries a gameplay request.

static func wait_for_requests(tree: SceneTree, timeout_ms: int = 35000, network: Node = null) -> Dictionary:
	# Stop accepting new periodic reads before observing quiescence. Otherwise
	# ChatManager can start another poll later in the frame where quit is queued.
	var chat := tree.root.get_node_or_null("ChatManager")
	if chat != null:
		chat.set_process(false)
	if network == null:
		network = tree.root.get_node("NetworkManager")
	var started := Time.get_ticks_msec()
	var quiet_frames := 0
	var active := 0
	var request_nodes := 0
	while Time.get_ticks_msec() - started < timeout_ms:
		active = network.get("_active_requests").size()
		request_nodes = 0
		for child: Node in network.get_children():
			if child is HTTPRequest:
				request_nodes += 1
		quiet_frames = quiet_frames + 1 if active == 0 and request_nodes == 0 else 0
		if quiet_frames >= 3:
			return {"ok": true, "elapsed_ms": Time.get_ticks_msec() - started, "active_requests": 0, "request_nodes": 0, "quiet_frames": quiet_frames}
		await tree.process_frame
	return {"ok": false, "elapsed_ms": Time.get_ticks_msec() - started, "active_requests": active, "request_nodes": request_nodes, "quiet_frames": quiet_frames}
