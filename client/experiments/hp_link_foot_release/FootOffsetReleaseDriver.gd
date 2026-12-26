extends "res://FootContactDriver.gd"
## Reuses the unchanged A1.8 solver, height gate, native detector and A1.7 pose.
const Release = preload("res://FootOffsetReleasePolicy.gd")
var _release_mode := "baseline"
var _release_plans: Dictionary = {"left":[],"right":[]}
var _release_binding := ""
var _actor_id := ""
var _release_states: Dictionary = {}
var _planning_us := 0
var _release_eval_us := 0
var _release_error := ""

func set_contact_mode(value: String) -> bool:
	if not value in ["baseline","inference","correction","budget"]: return false
	_release_mode=value
	return super.set_contact_mode("inference" if value=="budget" else value)

func get_release_plan() -> Dictionary:
	return {"binding":_release_binding,"plans":_release_plans.duplicate(true),"parameters":Release.parameters(),"planning_us":_planning_us,"rig_reason":_rig_reason}

func _original_at(timeline: RefCounted, time_ms: float) -> Dictionary:
	timeline.seek_tick(time_ms*.01)
	var snapshot: Dictionary = timeline.get_snapshot()
	var action: Dictionary = snapshot.actions[_actor_id].duplicate(true)
	action.erase("foot_release")
	return {"snapshot":snapshot,"action":action,"motion":snapshot.motion[_actor_id]}

func _solve_vector(pose: Array, foot: String, vector: Vector3) -> Dictionary:
	var support: Vector3 = _solver.support_world(pose,_skeleton.global_transform,foot)
	var height: float = _height_weight(support.y,foot)
	# No old contact_weight is applied here. Existing nonlinear solver guards
	# and the actual-height gate remain active and may attenuate this target.
	var solved: Dictionary = _solver.solve(pose,_skeleton.global_transform,foot,support+vector,height)
	solved.support_height_weight=height
	solved.planned_offset_world=vector
	return solved

func configure_return(timeline: RefCounted, actor: String) -> Dictionary:
	var started := Time.get_ticks_usec()
	_actor_id=actor;_release_binding="";_release_plans={"left":[],"right":[]}
	_anchors.clear()
	var original_tick: float = timeline.get_snapshot().position_tick
	var episodes: Dictionary = timeline.get_contact_plan()[actor]
	var old_mode := _release_mode
	var count:=0
	var samples:=0
	for foot in ["left","right"]:
		for episode in episodes[foot]:
			count+=1
			if count>Release.MAX_EPISODES: return {"ok":false,"error":"Return episode limit exceeded"}
			if episode.start_tick<0.0: continue
			var times: Array=[];var offsets: Array=[]
			var start: float=episode.start_tick*100.0
			var release: float=episode.release_tick*100.0
			var time:=start
			while true:
				samples+=1
				if samples>Release.MAX_SAMPLES: return {"ok":false,"error":"Return sample limit exceeded"}
				var row := _original_at(timeline,time)
				super.set_contact_mode("correction")
				if not super.sync(row.action,row.snapshot.time_ms,row.motion.position_cm,row.motion.facing_deg): return {"ok":false,"error":"Original A18 planning sample rejected: "+_last_error}
				var offset:=Vector3.ZERO
				if _compatible and _contacts.get(foot,{}).has("support_world"):
					offset=_contacts[foot].support_world-_contacts[foot].baseline_support_world
					offset.y=0.0
				times.append(time);offsets.append(offset)
				if time>=release: break
				time=minf(time+Release.SAMPLE_MS,release)
			var plan: Dictionary=Release.compile_episode(episode,times,offsets)
			var original_gain: float=plan.gain
			for fraction in Release.GAIN_TRIALS:
				plan.gain=original_gain*float(fraction)
				var measured:=_verify_episode(timeline,foot,plan)
				plan.trials.append({"fraction":fraction,"gain":plan.gain,"verification":measured})
				if measured.ok:
					plan.admission_reason="sampled_solver_budget" if plan.gain>0.0 else "infeasible_solver_or_zero"
					break
			plan.target_return_peak_m_s*=float(plan.gain)/original_gain if original_gain>0 else 0.0
			plan.target_acquire_peak_m_s*=float(plan.gain)/original_gain if original_gain>0 else 0.0
			_release_plans[foot].append(plan)
	_release_binding=var_to_bytes({"policy":Release.parameters(),"contact_plan":timeline._policy.get_binding(),"calibration":timeline._policy.get_calibration_binding(),"rig":_base._rig.rest_fingerprint,"asset":_calibration.get("source_asset",{}),"actor":actor,"plans":_release_plans}).hex_encode().sha256_text()
	_planning_us=Time.get_ticks_usec()-started
	timeline.seek_tick(original_tick)
	set_contact_mode(old_mode)
	return {"ok":true,"error":""}

func _verify_episode(timeline: RefCounted, foot: String, plan: Dictionary) -> Dictionary:
	if plan.gain==0.0: return {"ok":true,"return_peak_m_s":0.0,"acquire_peak_m_s":0.0,"nonzero_samples":0,"fallbacks":0,"grid_ms":Release.SAMPLE_MS}
	var time: float=plan.start_ms
	var previous:=Vector3.ZERO;var previous_time:=time
	var return_peak:=0.0;var acquire_peak:=0.0;var nonzero:=0;var fallbacks:=0
	while true:
		var row:=_original_at(timeline,time)
		super.set_contact_mode("inference")
		if not super.sync(row.action,row.snapshot.time_ms,row.motion.position_cm,row.motion.facing_deg): return {"ok":false,"reason":"invalid_original_sample"}
		var value: Dictionary=Release.evaluate(plan,time)
		var actual:=Vector3.ZERO
		if _compatible:
			var solved:=_solve_vector(_baseline.pose,foot,value.target_offset)
			actual=solved.applied_displacement_world;actual.y=0.0
			if not str(solved.fallback_reason).is_empty(): fallbacks+=1
		if actual.length()>Release.POSITION_EPS_M: nonzero+=1
		if time>previous_time:
			var speed: float=actual.distance_to(previous)/((time-previous_time)*.001)
			if previous_time>=plan.release_ms: return_peak=maxf(return_peak,speed)
			else: acquire_peak=maxf(acquire_peak,speed)
		previous=actual;previous_time=time
		if time>=plan.end_ms: break
		var next: float=minf(time+Release.SAMPLE_MS,plan.end_ms)
		if time<plan.release_ms and next>plan.release_ms: next=plan.release_ms
		time=next
	return {"ok":return_peak<=Release.RETURN_SPEED_M_S+Release.SPEED_EPS_M_S and acquire_peak<=Release.ACQUIRE_SPEED_M_S+Release.SPEED_EPS_M_S and fallbacks==0,"return_peak_m_s":return_peak,"acquire_peak_m_s":acquire_peak,"nonzero_samples":nonzero,"fallbacks":fallbacks,"grid_ms":Release.SAMPLE_MS}

func sync(action: Dictionary,time_ms: float,position_cm: Vector3,facing_deg: float=0.0) -> bool:
	var original:=action.duplicate(true)
	var descriptor: Variant=original.get("foot_release",{})
	original.erase("foot_release")
	var rejected:=false
	if _release_mode=="budget" and not _release_binding.is_empty():
		rejected=not descriptor is Dictionary or descriptor!={"policy_version":Release.VERSION,"plan_binding":_release_binding,"actor_id":_actor_id,"time_ms":time_ms}
	if not super.sync(original,time_ms,position_cm,facing_deg): return false
	_release_states={};_release_error="invalid_or_mismatched_return_descriptor" if rejected else ""
	var started:=Time.get_ticks_usec()
	if _release_mode=="budget" and _compatible and not rejected and _contact_error.is_empty() and not _release_binding.is_empty():
		var pose: Array=_baseline.pose.duplicate()
		for foot in ["left","right"]:
			var value: Dictionary=Release.active(_release_plans[foot],time_ms)
			_release_states[foot]=value.duplicate(true)
			var state: Dictionary=_contacts.get(foot,{})
			if state.get("eligible",false) and state.get("state","") in ["stance","release"] and value.episode_id==state.episode_id:
				var solved:=_solve_vector(pose,foot,value.target_offset)
				pose=solved.pose
				for key in solved:
					if key not in ["pose","ok","anchor_world"]: state[key]=solved[key]
				if state.get("has_anchor",false): state.anchor_residual_m=Vector2(state.support_world.x-state.anchor_world.x,state.support_world.z-state.anchor_world.z).length()
				_contacts[foot]=state
		for index in pose.size():
			if pose[index]!=_baseline.pose[index]: _skeleton.set_bone_pose(index,pose[index])
		_skeleton.force_update_all_bone_transforms()
	_release_eval_us=Time.get_ticks_usec()-started
	return true

func get_snapshot() -> Dictionary:
	var result: Dictionary=super.get_snapshot()
	result.return_policy_version=Release.VERSION
	result.return_mode=_release_mode
	result.return_plan_binding=_release_binding
	result.return_states=_release_states.duplicate(true)
	result.return_error=_release_error
	result.return_eval_us=_release_eval_us
	result.return_planning_us=_planning_us
	return result
