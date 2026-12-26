extends SceneTree
## Use a real previously authorized replay from an isolated acceptance account.
## This does not submit, publish or settle a battle.
const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var failures := 0

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, message: String) -> void:
	print("[ArenaPlayback] %s %s" % ["PASS" if ok else "FAIL", message])
	if not ok:
		failures += 1

func _run() -> void:
	var source := OS.get_environment("ARENA_REPLAY_JSON")
	if source.is_empty() or not FileAccess.file_exists(source):
		push_error("ARENA_REPLAY_JSON: expected a real authorized saved battle")
		quit(2)
		return
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(source))
	var launch := {"room_id":int(data.room_id), "battle_uuid":str(data.battle_uuid),
		"data_source":"backend.replay_endpoints", "arena_return_result":true,
		"arena_autoplay":true, "replay_inputs":data}
	var app := root.get_node("AppState")
	app.set_replay_launch_payload(launch)
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.size = Vector2i(1366,768)
	root.add_child(scene)
	for i in 12:
		await process_frame
		if not scene.has_node("ReplayLoadingCover"):break
	var c = scene._controller
	check(c._is_playing, "active Arena handoff starts playback")
	check(not scene.has_node("ReplayLoadingCover"), "frame gate completes")
	if c._events.is_empty():
		scene.inject_replay_inputs(data.manifest,data.events,data.checkpoints)
	if c._events.is_empty():
		push_error("No events")
		quit(2)
		return
	c.pause()
	check(c._replay_package.manifest.battle_uuid==data.battle_uuid and c._events.size()==data.events.size(),"authorized UUID and full stream")
	check(c._applier._combatants_by_id.size()==data.manifest.initial_state.participants.size(),"one visual per participant")
	var hit_index := -1
	var strike_index := -1
	for i in c._events.size():
		var e: Dictionary = c._events[i]
		if e.event_type=="ATTACK_START" and strike_index<0:strike_index=i
		if e.event_type=="DAMAGE" and e.payload.get("amount",0)>0:
			hit_index=i
			break
	check(hit_index>0 and strike_index>=0,"recorded contact")
	c.seek_to_event_index(hit_index)
	var hit: Dictionary = c._events[hit_index]
	var victim = c._applier._combatants_by_id[hit.target_ids[0]]
	check(victim.hp==int(hit.payload.get("remaining_hp", hit.payload.get("resulting_hp",-1))),"target HP after seek")
	var visual = victim.get_3d_visual()
	var camera = scene._arena_3d._camera
	print("[ArenaPlayback] battle=",data.battle_uuid," hit=",hit_index," tick=",c._current_tick," position=",visual.global_position," distance=",scene._arena_3d.camera_distance," camera=",camera.global_position)
	var center: Vector3 = visual.global_position
	check(camera.global_position.distance_to(center)<15.0,"contact shot after timeline seek")
	print("[ArenaPlayback] active pose=",visual._current_logical_action)
	var attacker: Node = c._applier._combatants_by_id[hit.actor_combatant_id].get_3d_visual()
	var animation: AnimationPlayer = Mapper.new().find_animation_player(attacker)
	var hero: Node = attacker._hero_visual
	check(attacker.has_node("TeamFootprint") and visual.has_node("TeamFootprint"), "both teams visibly marked")
	check(scene._tactic_cue.visible, "only an applied contact is explained")
	if hit.payload.get("attack_type") == "basic" and not bool(hit.payload.get("counter",false)):
		print("[ArenaPlayback] contact pose=",animation.current_animation," time=",animation.current_animation_position, " phase=",hero._punch_phase)
		check(hero._punch_phase >= 0.0 and is_equal_approx(animation.current_animation_position,hero._punch_phase*animation.current_animation_length),"wrist at measured contact phase on authoritative tick")
	var package: Dictionary = c._replay_package.duplicate()
	package["events"] = package.events.slice(0,package.events.size()-1)
	check(not scene._matches_arena_handoff(package), "truncated handoff not playable")
	package = c._replay_package.duplicate()
	package["manifest"] = package.manifest.duplicate()
	package.manifest.battle_uuid = "wrong"
	check(not scene._matches_arena_handoff(package), "cross-battle handoff not playable")
	check(scene._arena_return_timer.is_stopped(), "manual seek does not exit")
	if OS.get_environment("ARENA_MEASURE_CLIPS") == "1":
		_sample(visual)

	var snapshots: Array = c._applier.get_all_combatant_snapshots()
	c.seek_to_event_index(0)
	c.seek_to_event_index(hit_index)
	check(c._applier.get_all_combatant_snapshots()==snapshots,"seek restore and command order")
	for i in c._events.size():
		var candidate: Dictionary = c._events[i]
		if candidate.event_type != "ATTACK" or candidate.payload.get("attack_variant")!="hook" or candidate.payload.get("outcome")!="hit":
			continue
		c.seek_to_event_index(i)
		var striker: Node3D = c._applier._combatants_by_id[candidate.actor_combatant_id].get_3d_visual()
		var rig: Skeleton3D = striker.find_children("*","Skeleton3D",true,false)[0]
		var clip := Mapper.new().find_animation_player(striker)
		var hook_center := rig.to_global(rig.get_bone_global_pose(rig.find_bone("pelvis")).origin) - striker.global_position
		var head := rig.to_global(rig.get_bone_global_pose(rig.find_bone("head")).origin) - striker.global_position
		var wrist_l := rig.to_global(rig.get_bone_global_pose(rig.find_bone("hand_l")).origin)-striker.global_position
		var wrist_r := rig.to_global(rig.get_bone_global_pose(rig.find_bone("hand_r")).origin)-striker.global_position
		print("[ArenaPlayback] actual hook ",candidate.seq," t",candidate.tick ," pelvis=",hook_center," head=",head," wrists=",wrist_l," ",wrist_r, " clip=",clip.current_animation)
		check(clip.current_animation == "combat/basic_hook" and is_equal_approx(clip.current_animation_position,clip.current_animation_length * 38.0 / 60.0),"hook reaches recorded contact without replacing source motion")
		check(Vector2(hook_center.x,hook_center.z).length() < 0.18 and hook_center.y>0.65 and head.y>1.05,"hook stance centered above root, not prone")
		break
	check(scene._debug_panel._event_list.item_count == 0,"do not materialize hidden event list during playback")
	scene._debug_panel._set_advanced(true)
	check(scene._debug_panel._event_list.item_count == c._events.size(),"technical details on demand")
	for size in [Vector2i(1366,768),Vector2i(1920,1080)]:
		root.size=size
		await process_frame
		await process_frame
		for n in ["TeamAHealthPanel","TeamBHealthPanel"]:
			var panel: Control=scene._arena_surface.get_node(n)
			check(panel.get_rect().end.y<=scene._arena_surface.size.y+1, "%s roster fits %s" % [n,size])
	c.seek_to_event_index(c._events.size()-2)
	check(scene._arena_return_timer.is_stopped(),"manual end frame stays in player")
	c.play()
	c._process(2.0)
	check(not scene._arena_return_timer.is_stopped(),"only natural completion requests result")
	c.seek_to_event_index(0)
	check(scene._arena_return_timer.is_stopped(),"backward seek cancels pending return")
	scene.queue_free()
	await process_frame
	print("[ArenaPlayback] failures=",failures)
	quit(1 if failures>0 else 0)

func _sample(visual: Node) -> void:
	var player: AnimationPlayer = Mapper.new().find_animation_player(visual)
	var bones: Skeleton3D = visual.find_children("*","Skeleton3D",true,false)[0]
	var left := bones.find_bone("hand_l")
	var right := bones.find_bone("hand_r")
	var pelvis := bones.find_bone("pelvis")
	var facing := deg_to_rad(float(visual.get("facing_deg")))
	var forward := Vector3(cos(facing),0.0,sin(facing))
	print("[ArenaPlayback] skeleton=",left," ",right," ",pelvis," forward=",forward)
	if mini(left,mini(right,pelvis))<0:return
	for action in ["basic_jab","basic_cross","basic_hook","basic_heavy","basic_tired_light","counter_punch"]:
		var clip := "combat/"+str(action)
		player.play(clip)
		var length := player.current_animation_length
		var values := []
		for sample in 61:
			player.seek(length*float(sample)/60.0,true)
			var center := bones.to_global(bones.get_bone_global_pose(pelvis).origin)
			var reach := -100.0
			for bone in [left,right]:
				var hand := bones.to_global(bones.get_bone_global_pose(bone).origin)
				reach=maxf(reach,(hand-center).dot(forward))
			values.append(snappedf(reach,0.001))
		print("[ArenaPlayback] peak=",action," src_sec=",length," contact_phase=",float(values.find(values.max()))/60.," reach=",values.max()," min=",values.min())
