extends "res://FootContactViewer.gd"
const ReturnTimeline=preload("res://FootOffsetReleaseTimeline.gd")
const ReturnDriver=preload("res://FootOffsetReleaseDriver.gd")

func _ready() -> void:
	_contact_mode="baseline"
	super._ready()
	_contact_picker.set_item_text(0,"A · A1.7 baseline")
	_contact_picker.set_item_text(1,"Inference only control")
	_contact_picker.set_item_text(2,"B · A1.8 correction")
	_contact_picker.add_item("C · A1.9 return budget (opt-in)")
	for connection in _contact_picker.item_selected.get_connections(): _contact_picker.item_selected.disconnect(connection.callable)
	_contact_picker.item_selected.connect(func(index: int): set_contact_mode(["baseline","inference","correction","budget"][index]))

func load_recording(path: String=FIXTURE_PATH) -> Dictionary:
	timeline=ReturnTimeline.new()
	var result: Dictionary=super.load_recording(path)
	if not result.ok: return result
	var plans: Dictionary={}
	for actor in drivers:
		var configured: Dictionary=drivers[actor].configure_return(timeline,actor)
		if not configured.ok:
			push_error(configured.error)
			_fail(configured.error)
			return configured
		plans[actor]=drivers[actor].get_release_plan()
	timeline.register_return_plans(plans)
	timeline.pause();timeline.seek_tick(0.0);_sync()
	return result

func _create_actor(actor_view: Dictionary) -> void:
	super._create_actor(actor_view)
	var driver=ReturnDriver.new()
	driver.bind(combatants[actor_view.id])
	driver.set_contact_validator(Callable(timeline,"validate_contact_descriptor"))
	driver.set_contact_mode(_contact_mode)
	drivers[actor_view.id]=driver

func set_contact_mode(value: String) -> bool:
	if not value in ["baseline","inference","correction","budget"]: return false
	_contact_mode=value
	for driver in drivers.values(): driver.set_contact_mode(value)
	if is_instance_valid(_contact_picker): _contact_picker.select(["baseline","inference","correction","budget"].find(value))
	if _validated: _sync()
	return true
