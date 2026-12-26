extends SceneTree
## Detached visual witness for a public replay export. No command, account,
## payout, animation override, camera override or synthetic event is issued.
## Run with --disable-render-loop. The ordinary player owns the 3D viewport.
const Text := preload("res://scripts/arena/ArenaText.gd")
const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var _output := ""
var _cpu_only := false
var _receipt := {"frames": [], "passed": false}
var _surface: SubViewport
var _page: Control

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	var source := OS.get_environment("ARENA_REPLAY_JSON")
	_output = OS.get_environment("ARENA_WITNESS_OUTPUT")
	_cpu_only = OS.get_environment("ARENA_WITNESS_VALIDATE") == "1"
	if _output.is_empty() or not _output.is_absolute_path() or FileAccess.file_exists(_output.path_join("witness.json")):
		push_error("A fresh ARENA_WITNESS_OUTPUT directory is required.")
		quit(2)
		return
	if DirAccess.make_dir_recursive_absolute(_output) != OK:
		quit(2)
		return
	if not source.is_absolute_path() or not FileAccess.file_exists(source):
		_finish("Missing public replay")
		return
	if DisplayServer.get_name() == "headless" and not _cpu_only:
		_finish("No renderer for PNG capture")
		return
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(source))
	if not parsed is Dictionary or not parsed.get("manifest") is Dictionary or not parsed.get("events") is Array:
		_finish("Expected full public recording")
		return
	var data: Dictionary = parsed
	var locale := OS.get_environment("ARENA_WITNESS_LOCALE")
	Text.locale = locale if locale in Text.LOCALES else "uk"
	var sizes := OS.get_environment("ARENA_WITNESS_SIZES").split(",",false)
	if sizes.is_empty():sizes = PackedStringArray(["1366x768", "1920x1080"])
	var ticks := OS.get_environment("ARENA_WITNESS_TICKS").split(",",false)
	if ticks.is_empty():
		_finish("Pass one or more exact event ticks")
		return
	_receipt.merge({"input":source.get_file(), "sha256":FileAccess.get_sha256(source),
		"battle_uuid":data.battle_uuid, "room_id":int(data.room_id), "mode":data.manifest.mode,
		"display":DisplayServer.get_name(),"locale":Text.locale,
		"renderer":"none" if _cpu_only else RenderingServer.get_video_adapter_name(),
		"scope":"headless checks only" if _cpu_only else "mounted recorded playback · offscreen GPU · scripted timeline seek"})
	_surface = SubViewport.new()
	_surface.size = Vector2i(1366,768)
	_surface.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(_surface)
	root.get_node("AppState").set_replay_launch_payload({
		"room_id":int(data.room_id), "battle_uuid":data.battle_uuid,
		"arena_autoplay":false, "arena_return_result":true,
		"data_source":"offline.policy.comparison", "replay_inputs":data})
	_page = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	_surface.add_child(_page)
	for i in 12:
		await _draw()
		if not _page.has_node("ReplayLoadingCover"):break
	var ctl: Node = _page.get("_controller")
	if not is_instance_valid(ctl) or not ctl._replay_package.get("ok",false) or _page.has_node("ReplayLoadingCover"):
		_finish("Player did not accept replay")
		return
	if ctl._events.size()!=data.events.size() or ctl._replay_package.manifest.battle_uuid!=data.battle_uuid:
		_finish("Mismatched playback identity")
		return
	_receipt["event_count"]=ctl._events.size()
	var expected_people: int = data.manifest.initial_state.participants.size()
	for size_name: String in sizes:
		var pair := size_name.split("x")
		if pair.size()!=2 or size_name not in ["1366x768","1920x1080"]:
			_finish("Unsupported requested capture size")
			return
		_surface.size = Vector2i(int(pair[0]),int(pair[1]))
		for i in 3:await _draw()
		for value: String in ticks:
			var tick:=int(value)
			var end: int=-1
			var rows := []
			for i in ctl._events.size():
				var e: Dictionary = ctl._events[i]
				if int(e.tick)>tick:break
				if int(e.tick)==tick:
					end=i
					rows.append({"seq":int(e.seq),"kind":e.event_type,"actor":e.actor_combatant_id,"targets":e.target_ids,
						"tactic":e.payload.get("arena_tactic"),"amount":e.payload.get("amount"),"outcome":e.payload.get("outcome")})
			if end<0:
				_finish("No event at requested tick %d" % tick)
				return
			ctl.seek_to_event_index(end)
			for i in 4:await _draw()
			if ctl._current_tick!=tick or ctl._last_event_index!=end or ctl._is_playing:
				_finish("Seek did not reproduce requested tick")
				return
			var output := "t%d-%s.png" % [tick,size_name]
			var actors := []
			var arena: Node = _page.get("_arena_3d")
			var camera: Camera3D = arena._camera
			for identity: String in ctl._applier._combatants_by_id:
				var person: Node=ctl._applier._combatants_by_id[identity]
				var view: Node3D=person.get_3d_visual()
				if not is_instance_valid(view):continue
				var player:=Mapper.new().find_animation_player(view)
				var clip:=str(player.current_animation) if player != null else ""
				var badge: Label = _page.get("_arena_badges").get(identity)
				var meter := badge.get_node_or_null("Health/Fill") as ColorRect if is_instance_valid(badge) else null
				var world_bar: bool = view.get_node("HpFill").visible or view.get_node("HpBack").visible
				if expected_people > 2 and (world_bar or meter == null or meter.is_visible_in_tree() != badge.is_visible_in_tree()):
					_finish("Crowd health label detached from actor badge")
					return
				actors.append({"id":identity,"team":person.team_id,"hp":person.hp,"stamina":person.stamina,
					"badge":badge.text if is_instance_valid(badge) and badge.visible else "", "world_bar":world_bar, "badge_bar":meter != null and meter.is_visible_in_tree(),
					"x_cm":person.position_cm.x,"z_cm":person.position_cm.y,"facing":person.facing_deg,"pose":view._current_logical_action,
					"animation":clip,"clip_time":player.current_animation_position if not clip.is_empty() else null,
					"point":str(camera.unproject_position(view.global_position+Vector3.UP)), "visible":view.is_visible_in_tree()})
			if actors.size()!=expected_people:
				_finish("Visual roster mismatch")
				return
			var cue: Control=_page.get("_tactic_cue")
			var frame: Dictionary={"tick":tick,"seq":int(ctl._events[end].seq),"size":size_name,"events":rows,
				"actors":actors,"camera":str(camera.global_position),"viewport":str(_page.get("_arena_surface").size),
				"cue":_page.get("_tactic_detail").text if cue.visible else "",
				"cue_actor":_page.get("_cue_actor"),"cue_reason":_page.get("_cue_reason"),"png":null}
			if not _cpu_only:
				var image:=_surface.get_texture().get_image()
				var path:=_output.path_join(output)
				if image==null or image.get_size()!=_surface.size or FileAccess.file_exists(path) or image.save_png(path)!=OK:
					_finish("Frame could not be saved")
					return
				frame["png"]=output
				frame["png_sha256"]=FileAccess.get_sha256(path)
			_receipt.frames.append(frame)
			print("[ArenaWitness] battle=",data.battle_uuid," tick=",tick," actors=",actors.size()," size=",size_name," reason=",frame.cue_reason)
	_finish("")

func _draw() -> void:
	await process_frame
	if not _cpu_only:
		RenderingServer.force_draw(false,0.0)

func _finish(reason: String) -> void:
	_receipt.passed=reason.is_empty()
	_receipt["error"]=reason
	var file:=FileAccess.open(_output.path_join("witness.json"),FileAccess.WRITE)
	if file==null:
		quit(2)
		return
	file.store_string(JSON.stringify(_receipt,"  "))
	file.close()
	if is_instance_valid(_surface):_surface.queue_free()
	await process_frame
	await process_frame
	print("[ArenaWitness] passed=",reason.is_empty()," error=",reason)
	quit(0 if reason.is_empty() else 1)
