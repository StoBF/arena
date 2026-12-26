extends RefCounted
## Offline visual vector schedule. No previous displayed frame is state.
const VERSION := "foot_offset_release_policy_v1"
const SAMPLE_MS := 2.0
const RETURN_SPEED_M_S := 2.0
const ACQUIRE_SPEED_M_S := 4.0
const MAX_OFFSET_M := 0.12
const POSITION_EPS_M := 0.00001
const SPEED_EPS_M_S := 0.03
const MAX_EPISODES := 256
const MAX_SAMPLES := 50000
const GAIN_TRIALS := [1.0, 0.5, 0.25, 0.0]

static func parameters() -> Dictionary:
	return {"version":VERSION,"sample_ms":SAMPLE_MS,"return_speed_m_s":RETURN_SPEED_M_S,"acquire_speed_m_s":ACQUIRE_SPEED_M_S,"maximum_offset_m":MAX_OFFSET_M,"position_tolerance_m":POSITION_EPS_M,"speed_tolerance_m_s":SPEED_EPS_M_S,"gain_trials":GAIN_TRIALS,"interpolation":"piecewise_cubic_smoothstep_v1","units":"ms,m,world_horizontal_xz","lookahead":"offline_complete_recording"}

static func parameters_binding() -> String:
	return var_to_bytes(parameters()).hex_encode().sha256_text()

static func smooth(u: float) -> float:
	var x := clampf(u,0.0,1.0)
	return x*x*(3.0-2.0*x)

static func compile_episode(episode: Dictionary, times: Array, offsets: Array) -> Dictionary:
	var start: float = episode.start_tick*100.0
	var release: float = episode.release_tick*100.0
	var finish: float = episode.end_tick*100.0
	var row := {"episode_id":episode.episode_id,"foot_id":episode.foot_id,"actor_id":episode.actor_id,"gait_session_id":episode.gait_session_id,"start_ms":start,"release_ms":release,"end_ms":finish,"anchor_binding":episode.anchor_binding,"reference_action_id":episode.anchor_sample.action.instance_id,"knots":[],"gain":0.0,"admission_reason":"zero_or_short_window","trials":[],"target_return_peak_m_s":0.0,"target_acquire_peak_m_s":0.0}
	if times.size()!=offsets.size() or times.is_empty() or times.size()>MAX_SAMPLES or release<=start or finish<=release: return row
	var gain := 1.0
	var peak_acquire := 0.0
	var maximum := 0.0
	for index in times.size():
		var c: Vector3 = offsets[index]
		if not c.is_finite() or not is_finite(float(times[index])) or c.y != 0.0: return row
		if index>0 and float(times[index])<=float(times[index-1]): return row
		maximum = maxf(maximum,c.length())
		var remaining: float = (finish-float(times[index]))*.001
		if remaining<=0.0: return row
		if c.length()>0.0: gain = minf(gain,RETURN_SPEED_M_S*remaining/(1.5*c.length()))
		if index>0:
			var peak: float = 1.5*c.distance_to(offsets[index-1])/((float(times[index])-float(times[index-1]))*.001)
			peak_acquire = maxf(peak_acquire,peak)
		row.knots.append({"time_ms":times[index],"offset":c})
	if float(times[0])!=start or float(times.back())!=release or (offsets[0] as Vector3).length()>POSITION_EPS_M: row.knots=[]; return row
	if maximum<=POSITION_EPS_M: return row
	var release_vector: Vector3 = offsets.back()
	var return_peak: float = 1.5*release_vector.length()/((finish-release)*.001)
	gain = minf(gain,MAX_OFFSET_M/maximum)
	if peak_acquire>0.0: gain=minf(gain,ACQUIRE_SPEED_M_S/peak_acquire)
	if return_peak>0.0: gain=minf(gain,RETURN_SPEED_M_S/return_peak)
	row.gain=clampf(gain,0.0,1.0)
	row.admission_reason="geometric_budget"
	row.raw_maximum_m=maximum
	row.raw_release_offset=release_vector
	row.target_return_peak_m_s=return_peak*row.gain
	row.target_acquire_peak_m_s=peak_acquire*row.gain
	return row

static func evaluate(row: Dictionary, time_ms: float) -> Dictionary:
	var result := {"episode_id":row.get("episode_id",""),"foot_id":row.get("foot_id",""),"target_offset":Vector3.ZERO,"target_velocity":Vector3.ZERO,"gain":row.get("gain",0.0),"phase":"inactive","deadline_ms":row.get("end_ms",0.0),"remaining_ms":maxf(0.0,float(row.get("end_ms",0.0))-time_ms),"segment":-1}
	if not is_finite(time_ms) or row.get("knots",[]).is_empty() or row.gain<=0.0 or time_ms<=row.start_ms or time_ms>=row.end_ms: return result
	var first: Vector3
	var last: Vector3
	var low: float
	var high: float
	if time_ms>=row.release_ms:
		first=row.knots.back().offset; last=Vector3.ZERO; low=row.release_ms;high=row.end_ms
		result.phase="return";result.segment=row.knots.size()-1
	else:
		var index:=0
		while index+1<row.knots.size()-1 and time_ms>=float(row.knots[index+1].time_ms): index+=1
		first=row.knots[index].offset;last=row.knots[index+1].offset
		low=row.knots[index].time_ms;high=row.knots[index+1].time_ms
		result.phase="admission";result.segment=index
	var u: float=clampf((time_ms-low)/(high-low),0.0,1.0)
	result.target_offset=first.lerp(last,smooth(u))*float(row.gain)
	result.target_velocity=(last-first)*(6.0*u*(1.0-u)/((high-low)*.001))*float(row.gain)
	return result

static func active(plan: Array, time_ms: float) -> Dictionary:
	for row in plan:
		if time_ms>=row.start_ms and time_ms<row.end_ms: return evaluate(row,time_ms)
	return {"target_offset":Vector3.ZERO,"target_velocity":Vector3.ZERO,"phase":"inactive","episode_id":"","gain":0.0,"segment":-1,"deadline_ms":time_ms,"remaining_ms":0.0}
