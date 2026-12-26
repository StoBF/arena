extends "res://AuthoritativeHpLinkViewer.gd"
## New isolated A1.7 composition, reusing the A1.6 scene/controls/overlay.

const BlendTimeline = preload("res://PoseBlendTimeline.gd")
const BlendDriver = preload("res://PoseBlendDriver.gd")


func _ready() -> void:
	timeline = BlendTimeline.new()
	super._ready()


func _create_actor(actor_view: Dictionary) -> void:
	super._create_actor(actor_view)
	var id: String = str(actor_view.id)
	var driver = BlendDriver.new()
	driver.bind(combatants[id])
	drivers[id] = driver


func get_visual_snapshot() -> Dictionary:
	var result: Dictionary = super.get_visual_snapshot()
	var state: Dictionary = timeline.get_snapshot() if _validated else {}
	result.pose_blend_policy_version = state.get("pose_blend_policy_version", "")
	result.pose_blends = state.get("pose_blends", {}).duplicate(true)
	return result


func _sync_ui(snapshot: Dictionary) -> void:
	super._sync_ui(snapshot)
	if _validated:
		_badge.text = "VALIDATED LOCAL SERVER CAPTURE · deterministic pose blending"
		_inspector.tooltip_text += "\n\nPose blend policy: pose_blend_visual_policy_v1\nFull-body local poses only; original action and gait clocks remain authoritative inputs."
	for id in _cards:
		var state: Dictionary = drivers[id].get_snapshot()
		var blend: Dictionary = state.get("blend", {})
		_cards[id].tooltip_text += "\n\nSeparate pose transition:\n" + JSON.stringify(blend, "  ")
		_cards[id].tooltip_text += "\nRig compatibility:\n" + JSON.stringify(state.get("rig_compatibility", {}), "  ")
