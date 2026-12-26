extends "res://FootContactTimeline.gd"
const Release = preload("res://FootOffsetReleasePolicy.gd")
const RETURN_CHECKPOINT := "hp_link_presentation_checkpoint_v5"
var _return_plans: Dictionary={}

func load_recording(raw: Variant,policy_version: String=Policy.VERSION,calibration: Variant=null,floor_mode: String="flat") -> Dictionary:
	_return_plans={}
	if raw is Dictionary and raw.get("tick_rate")!=10:
		_snapshot={}
		return {"ok":false,"error":"Return experiment requires the unchanged10Hz recording"}
	return super.load_recording(raw,policy_version,calibration,floor_mode)

func register_return_plans(plans: Dictionary) -> void:
	_return_plans=plans.duplicate(true)

func get_snapshot() -> Dictionary:
	var result: Dictionary=super.get_snapshot()
	if result.is_empty(): return result
	result.return_policy_version=Release.VERSION
	for actor in result.actions:
		if _return_plans.has(actor): result.actions[actor].foot_release={"policy_version":Release.VERSION,"plan_binding":_return_plans[actor].binding,"actor_id":actor,"time_ms":result.time_ms}
	return result

func _return_state(time_ms: float) -> Dictionary:
	var result: Dictionary={}
	for actor in _return_plans:
		result[actor]={"plan_binding":_return_plans[actor].binding}
		for foot in ["left","right"]:
			var value: Dictionary=Release.active(_return_plans[actor].plans[foot],time_ms)
			result[actor][foot]={"episode_id":value.episode_id,"phase":value.phase,"segment":value.segment,"gain":Policy._encode(float(value.gain)),"deadline_ms":Policy._encode(float(value.deadline_ms)),"remaining_ms":Policy._encode(float(value.remaining_ms)),"target_x":Policy._encode(value.target_offset.x),"target_z":Policy._encode(value.target_offset.z)}
	return result

func create_checkpoint() -> Dictionary:
	if _snapshot.is_empty() or _return_plans.size()!=_snapshot.actions.size(): return {}
	return {"checkpoint_version":RETURN_CHECKPOINT,"return_policy":Release.parameters_binding(),"base_checkpoint":super.create_checkpoint(),"return_state":_return_state(float(_snapshot.time_ms))}

func _validate_checkpoint(value: Variant) -> Dictionary:
	if not Policy._keys(value,["checkpoint_version","return_policy","base_checkpoint","return_state"]) or value.checkpoint_version!=RETURN_CHECKPOINT or value.return_policy!=Release.parameters_binding(): return {"ok":false,"error":"Unsupported return checkpoint; v4 remains A1.8 only"}
	var validated: Dictionary=super._validate_checkpoint(value.base_checkpoint)
	if not validated.ok: return validated
	var expected: Dictionary=_return_state(float(validated.clock.position_tick)*1000.0/10.0)
	if not _json_validator._same_json(value.return_state,expected): return {"ok":false,"error":"Return curve/plan/checkpoint binding mismatch"}
	return validated

func restore_checkpoint(value: Variant) -> Dictionary:
	var validated:=_validate_checkpoint(value)
	if not validated.ok: return validated
	# Call the original base state restoration directly: super.restore_checkpoint
	# dynamically invokes this v5 validator on a v4 object in GDScript.
	var v4: Dictionary=value.base_checkpoint
	var restored: Dictionary=_base.restore_checkpoint(v4.base_checkpoint)
	if not restored.ok: return restored
	_contact_state=_policy.restore_cursors(v4.contact_state)
	_restored_contact_cursors=_contact_state.duplicate(true)
	_refresh()
	return {"ok":true,"error":""}
