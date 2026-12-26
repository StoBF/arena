extends SceneTree
const Release=preload("res://FootOffsetReleasePolicy.gd")
var checks:=0
var failures:=0
var corrected:=0
var viewer: Node
var saved: Dictionary={}

func _initialize() -> void: run.call_deferred()
func check(ok: bool,label: String) -> void:
	checks+=1
	if not ok: failures+=1;push_error("FAIL "+label)
func capture() -> Dictionary:
	var result: Dictionary={}
	for actor in viewer.drivers:
		var s: Dictionary=viewer.drivers[actor].get_snapshot()
		result[actor]={"pose":s.pose.duplicate(),"world":viewer.combatants[actor].global_transform,"contact":s.foot_contacts.duplicate(true),"return":s.return_states.duplicate(true),"id":s.instance_id,"gait":s.gait.duplicate(true),"clip_time":s.clip_time}
	return result
func equal(a: Dictionary,b: Dictionary) -> bool:
	if a.keys()!=b.keys(): return false
	for actor in a:
		for key in ["world","contact","return","id","gait","clip_time"]:
			if a[actor][key]!=b[actor][key]: return false
		for index in 66:
			var x: Transform3D=a[actor].pose[index];var y: Transform3D=b[actor].pose[index]
			if x.origin.distance_to(y.origin)>0.00001: return false
			for column in 3:
				if x.basis[column].distance_to(y.basis[column])>0.00001: return false
	return true
func anatomy() -> void:
	for actor in viewer.drivers:
		var driver=viewer.drivers[actor]
		var s: Dictionary=driver.get_snapshot()
		check(s.return_error.is_empty() and not s.foot_contact_rejected,"valid return descriptor "+actor)
		for index in 66:
			var x: Transform3D=s.pose[index];var y: Transform3D=s.a17_visible_pose[index]
			var name: String=driver._skeleton.get_bone_name(index)
			check(x.origin==y.origin and x.basis.get_scale().distance_to(y.basis.get_scale())<0.00001,"local origin/scale "+name)
			if not name in ["thigh_l","calf_l","foot_l","thigh_r","calf_r","foot_r"]: check(x==y,"unrelated local bone "+name)
		for foot in s.foot_contacts:
			var f: Dictionary=s.foot_contacts[foot]
			if f.get("applied",false):
				corrected+=1
				check(f.hip_deviation_degrees<=35 and f.knee_deviation_degrees<=50 and f.ankle_deviation_degrees<=60,"unchanged joint bounds")
				check(absf(f.upper_length_after_m-f.upper_length_before_m)<0.00003 and absf(f.lower_length_after_m-f.lower_length_before_m)<0.00003,"no stretch")
				check(f.knee_interior_after_degrees<=178.001 and not f.unreachable,"no hyperextension/unreachable application")
				check((f.support_world-f.baseline_support_world).length()<=Release.MAX_OFFSET_M+0.00002,"achieved displacement bounded")
			if not s.gait_pose_is_selected: check(s.pose==s.a17_visible_pose,"prohibited action safe original pose")

func run() -> void:
	viewer=load("res://main.tscn").instantiate();root.add_child(viewer)
	await process_frame
	viewer.set_process(false);viewer.set_playing(false)
	check(viewer.get_visual_snapshot().validated,"genuine unchanged recording")
	if not viewer.get_visual_snapshot().validated:
		print("RETURN_SCENE_ABORT invalidinitialload")
		quit(1);return
	check(viewer.get_visual_snapshot().contact_mode=="baseline","candidate opt-in")
	check(viewer.set_contact_mode("budget"),"candidate mode")
	var times: Array=[]
	var episodes:=0
	for actor in viewer.drivers:
		var plan: Dictionary=viewer.drivers[actor].get_release_plan()
		check(not plan.binding.is_empty(),"rig/contact/policy plan binding")
		for foot in ["left","right"]:
			for row in plan.plans[foot]:
				episodes+=1
				for time in [row.start_ms,(row.start_ms+row.release_ms)*.5,row.release_ms,(row.release_ms+row.end_ms)*.5,row.end_ms,row.end_ms+.01]: times.append(time)
				check(row.gain>=0.0 and row.gain<=1.0,"common admission gain")
				check(row.target_return_peak_m_s<=2.000001 and row.target_acquire_peak_m_s<=4.000001,"analytical target derivative budget")
				check(Release.evaluate(row,row.end_ms).target_offset==Vector3.ZERO,"zero exact deadline")
	check(episodes==23,"all23 unchanged episodes")
	times.append_array([1099.0,1100.0,1101.0,1899.0,1900.0,2300.0,3600.0,4700.0,6000.0,6700.0,6900.0,6999.0,7000.0,7001.0,8100.0])
	for index in times.size():
		var time: float=times[index]
		viewer.seek_tick(time*.01)
		saved[index]=capture()
		if index%9==0: anatomy()
		var checkpoint: Dictionary=viewer.timeline.create_checkpoint()
		check(checkpoint.checkpoint_version=="hp_link_presentation_checkpoint_v5","new semantics explicitv5")
		var json: Variant=JSON.parse_string(JSON.stringify(checkpoint,"",true,true))
		viewer.seek_tick(80.0)
		var restored: Dictionary=viewer.timeline.restore_checkpoint(json)
		check(restored.ok,"JSON restore acquisition/stance/return/end: "+str(restored.error))
		viewer.call("_sync")
		check(equal(saved[index],capture()),"actual66 bones/offset after restore")
	# Fixed shuffled permutation, includes both forward and backward seeks.
	for index in times.size():
		var at: int=(index*37)%times.size()
		viewer.seek_tick(float(times[at])*.01)
		check(equal(saved[at],capture()),"history-independent shuffled seek")
		for driver in viewer.drivers.values(): driver._anchors.clear()
		viewer.call("_sync")
		check(equal(saved[at],capture()),"cold/evicted anchor cache actualpose")
	viewer.seek_tick(0.8)
	var before:=capture()
	var cp: Dictionary=viewer.timeline.create_checkpoint()
	var old=load("res://FootContactTimeline.gd").new();old.load_recording(viewer._recording);old.seek_tick(0.8)
	check(not viewer.timeline.restore_checkpoint(old.create_checkpoint()).ok,"v4 not reinterpreted")
	for field in ["gain","deadline_ms","segment","target_x"]:
		var bad: Dictionary=cp.duplicate(true)
		bad.return_state.a0.left[field]="forged"
		check(not viewer.timeline.restore_checkpoint(bad).ok,"forged return prefix "+field)
	check(equal(before,capture()),"invalid restore atomic")
	var state: Dictionary=viewer.timeline.get_snapshot()
	var action: Dictionary=state.actions.a0.duplicate(true)
	action.foot_release.plan_binding="bad"
	check(viewer.drivers.a0.sync(action,state.time_ms,state.motion.a0.position_cm,state.motion.a0.facing_deg),"invalid return falls back to valid currentA17")
	var rejected: Dictionary=viewer.drivers.a0.get_snapshot()
	check(not rejected.return_error.is_empty() and rejected.pose==rejected.a17_visible_pose,"no stale corrected bones from bad return")
	viewer.call("_sync")
	check(equal(before,capture()),"valid resync recovers")
	for enabled in [false,true,false]:
		viewer.set_contact_markers_enabled(enabled);viewer.set_overlay_enabled(enabled)
		check(equal(before,capture()),"marker/HP overlay isolation")
	viewer.set_playing(false)
	viewer.timeline.advance(.1);viewer.call("_sync")
	check(equal(before,capture()),"pause")
	for speed in [.25,1.0,2.0]:
		viewer.seek_tick(0.6);viewer.set_speed(speed);viewer.set_playing(true)
		for step in [.003,.004,.013]: viewer.timeline.advance(step);viewer.call("_sync")
		viewer.set_playing(false)
		var reached: float=viewer.timeline.get_snapshot().position_tick
		var continuous:=capture()
		viewer.restart_viewer();viewer.set_playing(false);viewer.seek_tick(reached)
		check(equal(continuous,capture()),"advance partitions/speed/restart vs sameexactclock")
	viewer.set_speed(1.0)
	# Recompile from cold immutable history, with no displayed-pose input.
	viewer.seek_tick(.8);before=capture()
	var binding: String=viewer.drivers.a0.get_release_plan().binding
	check(viewer.drivers.a0.configure_return(viewer.timeline,"a0").ok,"bounded cold recompile")
	check(viewer.drivers.a0.get_release_plan().binding==binding,"identical compiled plan")
	viewer.call("_sync");check(equal(before,capture()),"recompile preserves actual pose")
	check(corrected>0,"nonzero actual correction exercised")
	print("RETURN_SCENE_TESTS "+JSON.stringify({"assertions":checks,"failures":failures,"applied_foot_observations":corrected,"timestamp_cases":times.size(),"episodes":episodes}))
	viewer.queue_free();await process_frame
	quit(0 if failures==0 else 1)
