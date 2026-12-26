extends VBoxContainer
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")

signal play_pause_requested
signal next_event_requested
signal next_tick_requested
signal reset_requested
signal replay_speed_changed(speed: float)
signal seek_requested(event_index: int)
signal camera_preset_requested(preset: String)

const PresentationText := preload("res://scripts/combat_replay/ReplayPresentationText.gd")

const DEFAULT_REPLAY_SPEED := 0.75

@onready var _header_label: Label = %HeaderLabel
@onready var _meta_label: Label = %MetaLabel
@onready var _status_label: Label = %StatusLabel
@onready var _tick_label: Label = %TickLabel
@onready var _event_index_label: Label = %EventIndexLabel
@onready var _play_pause_btn: Button = %PlayPauseBtn
@onready var _next_event_btn: Button = %NextEventBtn
@onready var _next_tick_btn: Button = %NextTickBtn
@onready var _reset_btn: Button = %ResetBtn
@onready var _speed_option: OptionButton = %SpeedOption
@onready var _selected_combatant_text: RichTextLabel = %SelectedCombatantText
@onready var _last_event_text: RichTextLabel = %LastEventText
@onready var _last_projectile_text: RichTextLabel = %LastProjectileText
@onready var _last_aoe_text: RichTextLabel = %LastAoeText
@onready var _debug_log_text: RichTextLabel = %DebugLogText
@onready var _event_list: ItemList = %EventList

var _advanced: bool = false
var _timeline: HSlider
var _last_snapshot: Dictionary = {}
var _tick_rate: float = 10.0
var _dragging_timeline: bool = false
var _highlights: OptionButton

var _events: Array[Dictionary] = []
var _log_lines: Array[String] = []
var _suppress_seek_signal: bool = false


func _ready() -> void:
	_setup_speed_options()
	_build_player_controls()
	_play_pause_btn.pressed.connect(func() -> void: play_pause_requested.emit())
	_next_event_btn.pressed.connect(func() -> void: next_event_requested.emit())
	_next_tick_btn.pressed.connect(func() -> void: next_tick_requested.emit())
	_reset_btn.pressed.connect(func() -> void: reset_requested.emit())
	_speed_option.item_selected.connect(_on_speed_selected)
	_event_list.item_selected.connect(_on_event_selected)
	_set_rich_text(_selected_combatant_text, Words.text("No combatant selected."))
	_set_rich_text(_last_event_text, "No events applied yet.")
	_set_rich_text(_last_projectile_text, "No projectile events yet.")
	_set_rich_text(_last_aoe_text, "No AoE events yet.")
	_set_rich_text(_debug_log_text, "Replay debug log ready.")
	replay_speed_changed.emit(DEFAULT_REPLAY_SPEED)


func set_replay_package(replay_package: Dictionary) -> void:
	var manifest: Dictionary = replay_package.get("manifest", {})
	_events.assign(replay_package.get("events", []))
	_event_list.clear()

	_tick_rate = maxf(1.0, float(manifest.get("tick_rate", replay_package.get("initial_state", {}).get("tick_rate", 10))))
	_header_label.text = Words.text("Battle replay")
	_meta_label.text = Words.text("Watch the battle at your own pace.")
	if _advanced:
		_populate_event_list()
	_populate_highlights()


func update_state(snapshot: Dictionary) -> void:
	_last_snapshot = snapshot
	var battle_state: Dictionary = snapshot.get("battle_state", {})
	var current_event_index: int = int(snapshot.get("current_event_index", -1))
	var current_event_seq: int = int(snapshot.get("current_event_seq", -1))
	var next_event_seq: int = int(snapshot.get("next_event_seq", -1))
	var total_events: int = int(snapshot.get("total_events", 0))
	var total_ticks: int = int(snapshot.get("total_ticks", 0))
	var current_tick: int = int(snapshot.get("current_tick", 0))

	_status_label.text = "state=%s | phase=%s | last=%s" % [
		"playing" if bool(snapshot.get("is_playing", false)) else "paused",
		str(battle_state.get("phase", "READY")),
		str(battle_state.get("last_event_type", "-")),
	]
	_tick_label.text = "tick %d / %d | time %.0f ms" % [
		current_tick,
		total_ticks,
		float(snapshot.get("current_time_ms", 0.0)),
	]
	_event_index_label.text = "event idx=%d seq=%d / %d | next seq=%d | speed x%.2f" % [
		current_event_index,
		current_event_seq,
		max(0, total_events - 1),
		next_event_seq,
		float(snapshot.get("replay_speed", 1.0)),
	]
	_play_pause_btn.text = Words.text("Pause") if bool(snapshot.get("is_playing", false)) else Words.text("Play")

	var selected_combatant: Dictionary = snapshot.get("selected_combatant", {})
	if selected_combatant.is_empty():
		_set_rich_text(_selected_combatant_text, Words.text("No combatant selected."))
	else:
		_set_rich_text(_selected_combatant_text, _format_combatant(selected_combatant, current_tick))
		_selected_combatant_text.tooltip_text = Stats.replay_tooltip(selected_combatant)

	var last_event: Dictionary = snapshot.get("last_event", {})
	if last_event.is_empty():
		_set_rich_text(_last_event_text, "No events applied yet.")
	else:
		_set_rich_text(_last_event_text, _format_event(last_event, current_event_index, current_event_seq))

	var last_projectile_event: Dictionary = battle_state.get("last_projectile_event", {})
	if last_projectile_event.is_empty():
		_set_rich_text(_last_projectile_text, "No projectile events yet.")
	else:
		_set_rich_text(_last_projectile_text, _format_projectile_event(last_projectile_event))

	var last_aoe_event: Dictionary = battle_state.get("last_aoe_event", {})
	if last_aoe_event.is_empty():
		_set_rich_text(_last_aoe_text, "No AoE events yet.")
	else:
		_set_rich_text(_last_aoe_text, _format_aoe_event(last_aoe_event))

	for i in range(_speed_option.item_count):
		if is_equal_approx(float(_speed_option.get_item_metadata(i)), float(snapshot.get("replay_speed", DEFAULT_REPLAY_SPEED))):
			_speed_option.select(i)
			break
	var playing: bool = bool(snapshot.get("is_playing", false))
	var finished: bool = total_events > 0 and current_event_index >= total_events - 1
	_play_pause_btn.disabled = total_events == 0
	_reset_btn.disabled = total_events == 0
	_play_pause_btn.text = Words.text("Pause") if playing else (Words.text("Watch again") if finished else Words.text("Play"))
	if not _advanced:
		_status_label.text = Words.text("Battle finished") if finished else (Words.text("Playing") if playing else (Words.text("Paused") if total_events > 0 else Words.text("No replay loaded")))
		_tick_label.text = "%s / %s" % [PresentationText.clock_text(float(snapshot.get("current_time_ms", 0)) / 1000.0), PresentationText.clock_text(total_ticks / _tick_rate)]
		_meta_label.text = Words.text("Team %s wins") % str(battle_state.get("winner_team", "")).to_upper() if finished and str(battle_state.get("winner_team", "")) in ["a", "b"] else Words.text("Watch the battle at your own pace.")
		if finished and battle_state.get("final_state_available") == false:
			_status_label.text = Words.text("Battle cancelled")
			_meta_label.text = Words.text("Battle cancelled due to technical error. Final state unavailable; verified history only.")
	_timeline.editable = total_events > 0
	_timeline.max_value = maxf(0.1, total_ticks / _tick_rate)
	if not _dragging_timeline:
		_timeline.set_value_no_signal(float(snapshot.get("current_time_ms", 0)) / 1000.0)
	if _advanced and current_event_index >= 0 and current_event_index < _event_list.item_count:
		_suppress_seek_signal = true
		_event_list.select(current_event_index)
		_event_list.ensure_current_is_visible()
		_suppress_seek_signal = false


func append_log(message: String) -> void:
	if message.strip_edges() == "":
		return
	_log_lines.append(message)
	while _log_lines.size() > 30:
		_log_lines.remove_at(0)
	_set_rich_text(_debug_log_text, "\n".join(_log_lines))


func _setup_speed_options() -> void:
	if _speed_option.item_count > 0:
		return
	for speed in [0.25, 0.5, DEFAULT_REPLAY_SPEED, 1.0, 2.0, 4.0]:
		var label: String = "x%.2f" % speed
		_speed_option.add_item(label)
		_speed_option.set_item_metadata(_speed_option.item_count - 1, speed)
		if is_equal_approx(speed, DEFAULT_REPLAY_SPEED):
			_speed_option.select(_speed_option.item_count - 1)


func _populate_event_list() -> void:
	_event_list.clear()
	for index in range(_events.size()):
		var event: Dictionary = _events[index]
		_event_list.add_item(_format_event_list_item(index, event))


func _format_event_list_item(index: int, event: Dictionary) -> String:
	var actor: String = str(event.get("actor_combatant_id", "system"))
	if actor.strip_edges() == "":
		actor = "system"
	var target_ids: Array = event.get("target_ids", [])
	var payload: Dictionary = event.get("payload", {})
	var target: String = str(target_ids[0]) if not target_ids.is_empty() else str(payload.get("target_id", "-"))
	var suffix_parts: Array[String] = []
	if payload.has("projectile_id"):
		suffix_parts.append("p=%s" % str(payload.get("projectile_id", "")))
	if payload.has("aoe_shape"):
		suffix_parts.append("aoe=%s" % str(payload.get("aoe_shape", "")))
	var suffix: String = " | " + " | ".join(suffix_parts) if not suffix_parts.is_empty() else ""
	return "#%02d S%02d T%02d %-18s %s -> %s%s" % [
		index,
		int(event.get("seq", index)),
		int(event.get("tick", 0)),
		str(event.get("event_type", "")),
		actor,
		target,
		suffix,
	]


func _format_combatant(snapshot: Dictionary, current_tick: int) -> String:
	if not _advanced:
		return "%s\n%s\n%s\n%s" % [str(snapshot.get("display_name", "—")), PresentationText.fighter_state(snapshot), Stats.replay_hp_text(snapshot), Stats.replay_posture_text(snapshot)] + ("\n" + PresentationText.injury_status(snapshot) if not PresentationText.injury_status(snapshot).is_empty() else "")
	return "id=%s\nhero_id=%s team=%s\nhp=%s/%s stamina=%s\nposition=(%s, %s) facing=%s\nstate=%s control=%s target=%s\nmovement_intent=%s reason=%s path=%s\nzones=%s\nlast_terrain=%s\naction=%s\ncooldowns=%s\neffects=%s\nincoming_targets=%s marked_target=%s current_tick=%d" % [
		str(snapshot.get("combatant_id", "")),
		str(snapshot.get("hero_id", "")),
		str(snapshot.get("team_id", "")),
		str(snapshot.get("hp", "")),
		str(snapshot.get("max_hp", "")),
		str(snapshot.get("stamina", "")),
		str(snapshot.get("position_x_cm", "")),
		str(snapshot.get("position_z_cm", "")),
		str(snapshot.get("facing_deg", "")),
		str(snapshot.get("state", "")),
		str(snapshot.get("control_state", "")),
		str(snapshot.get("current_target_id", "-")),
		str(snapshot.get("last_movement_intent", "")),
		str(snapshot.get("last_movement_reason", "")),
		JSON.stringify(snapshot.get("last_movement_path_debug", {})),
		JSON.stringify(snapshot.get("active_zone_memberships", {})),
		JSON.stringify(snapshot.get("last_terrain_event", {})),
		str(snapshot.get("current_action", "")),
		_format_array(snapshot.get("cooldowns", [])),
		JSON.stringify(snapshot.get("active_effects", [])),
		str(snapshot.get("incoming_target_count", 0)),
		str(snapshot.get("is_target_marker", false)),
		current_tick,
	]


func _format_event(event: Dictionary, event_index: int, event_seq: int) -> String:
	return "event_index=%d\nevent_seq=%d\n%s" % [
		event_index,
		event_seq,
		JSON.stringify(event, "\t"),
	]


func _format_projectile_event(snapshot: Dictionary) -> String:
	return "type=%s\nseq=%s tick=%s\nprojectile_id=%s\nsource=%s target=%s\nskill=%s impact_tick=%s" % [
		str(snapshot.get("event_type", "")),
		str(snapshot.get("seq", "")),
		str(snapshot.get("tick", "")),
		str(snapshot.get("projectile_id", "")),
		str(snapshot.get("source_combatant_id", "")),
		str(snapshot.get("target_id", "")),
		str(snapshot.get("source_skill_code", "")),
		str(snapshot.get("impact_tick", "")),
	]


func _format_aoe_event(snapshot: Dictionary) -> String:
	return "type=%s\nseq=%s tick=%s\nshape=%s\nactor=%s target=%s\nskill=%s projectile=%s" % [
		str(snapshot.get("event_type", "")),
		str(snapshot.get("seq", "")),
		str(snapshot.get("tick", "")),
		str(snapshot.get("shape", "")),
		str(snapshot.get("actor_combatant_id", "")),
		str(snapshot.get("target_id", "")),
		str(snapshot.get("source_skill_code", "")),
		str(snapshot.get("projectile_id", "")),
	]


func _set_rich_text(node: RichTextLabel, value: String) -> void:
	node.clear()
	node.add_text(value)


func _format_array(value: Variant) -> String:
	if not (value is Array):
		return "[]"
	var text_bits: Array[String] = []
	for item in value:
		text_bits.append(str(item))
	return "[]" if text_bits.is_empty() else "[" + ", ".join(text_bits) + "]"


func _on_speed_selected(index: int) -> void:
	replay_speed_changed.emit(float(_speed_option.get_item_metadata(index)))


func _on_event_selected(index: int) -> void:
	if _suppress_seek_signal:
		return
	seek_requested.emit(index)


func _build_player_controls() -> void:
	(get_node("PlaybackPanel/PlaybackMargin/PlaybackVBox/SpeedRow/SpeedText") as Label).text = Words.text("Replay speed")
	var speed_row: HBoxContainer = _speed_option.get_parent()
	var speed_flow := HFlowContainer.new()
	speed_row.name = "LegacySpeedRow"
	speed_flow.name = "SpeedRow"
	speed_row.get_parent().add_child(speed_flow)
	speed_row.get_parent().move_child(speed_flow, speed_row.get_index())
	for control: Node in speed_row.get_children():
		control.reparent(speed_flow)
	speed_row.queue_free()
	(get_node("SelectedPanel/SelectedMargin/SelectedVBox/SelectedTitle") as Label).text = Words.text("Selected fighter")
	_header_label.text = Words.text("Battle replay")
	_header_label.add_theme_font_size_override("font_size", 24)
	_header_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
	_meta_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
	_play_pause_btn.custom_minimum_size.y = 40
	_speed_option.custom_minimum_size.y = 44
	_reset_btn.custom_minimum_size.y = 40
	_reset_btn.text = Words.text("Restart")
	_play_pause_btn.tooltip_text = Words.text("Play or pause | Space")
	_reset_btn.tooltip_text = Words.text("Return to the beginning")
	_next_event_btn.text = Words.text("Step")
	_next_tick_btn.text = Words.text("Tick")
	var previous_row: HBoxContainer = _play_pause_btn.get_parent()
	var controls := HFlowContainer.new()
	controls.name = "PlaybackActions"
	previous_row.get_parent().add_child(controls)
	previous_row.get_parent().move_child(controls, previous_row.get_index())
	for control: Node in previous_row.get_children():
		control.reparent(controls)
	previous_row.queue_free()
	_timeline = HSlider.new()
	_timeline.name = "ReplayTimeline"
	_timeline.step = 0.1
	_timeline.editable = false
	_play_pause_btn.disabled = true
	_reset_btn.disabled = true
	_timeline.custom_minimum_size.y = 28
	_timeline.tooltip_text = Words.text("Scrub through the battle")
	var playback: VBoxContainer = _tick_label.get_parent() as VBoxContainer
	playback.add_child(_timeline)
	playback.move_child(_timeline, _tick_label.get_index() + 1)
	_timeline.drag_started.connect(func() -> void: _dragging_timeline = true)
	_timeline.drag_ended.connect(func(changed: bool) -> void:
		_dragging_timeline = false
		if changed: seek_seconds(_timeline.value)
	)
	_timeline.value_changed.connect(func(seconds: float) -> void:
		if not _dragging_timeline: seek_seconds(seconds)
	)
	var tips := Label.new()
	tips.text = Words.text("Space  Play / pause\nLeft / Right  Skip 5s\nF  Follow fighter | Mouse wheel  Zoom")
	tips.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	tips.add_theme_font_size_override("font_size", 12)
	playback.add_child(tips)
	_highlights = OptionButton.new()
	_highlights.custom_minimum_size.y = 44
	_highlights.name = "ReplayHighlights"
	_highlights.fit_to_longest_item = false
	_highlights.clip_text = true
	_highlights.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_highlights.item_selected.connect(func(index: int) -> void:
		if index > 0:
			seek_requested.emit(int(_highlights.get_item_metadata(index)))
	)
	playback.add_child(_highlights)
	_populate_highlights()
	var camera := OptionButton.new()
	camera.custom_minimum_size.y = 44
	camera.name = "ReplayCameraPreset"
	for label: String in ["Overview", "Action", "Follow fighter"]:
		camera.add_item(Words.text(label))
	camera.tooltip_text = Words.text("Camera preset")
	camera.item_selected.connect(func(index: int) -> void:
		camera_preset_requested.emit(["overview", "action", "follow"][index])
	)
	playback.add_child(camera)
	var details := CheckButton.new()
	details.name = "ReplayDetailsToggle"
	details.text = Words.text("Technical details")
	details.tooltip_text = Words.text("Inspect individual events and replay diagnostics")
	add_child(details)
	move_child(details, get_node("SelectedPanel").get_index() + 1)
	details.toggled.connect(_set_advanced)
	_set_advanced(false)


func _set_advanced(enabled: bool) -> void:
	_advanced = enabled
	if enabled and _event_list.item_count != _events.size():
		_populate_event_list()
	for path in ["LastEventPanel", "LogPanel", "EventListPanel"]:
		(get_node(path) as Control).visible = enabled
	_next_event_btn.visible = true
	_next_tick_btn.visible = enabled
	_event_index_label.visible = enabled
	_selected_combatant_text.custom_minimum_size.y = 180 if enabled else 152
	if not _last_snapshot.is_empty(): update_state(_last_snapshot)


func seek_seconds(seconds: float) -> void:
	# Seek to the final event at/before this timestamp so same-tick state is complete.
	var lo := 0
	var hi := _events.size()
	while lo < hi:
		var mid := (lo + hi) >> 1
		if float(_events[mid].get("time_ms", float(_events[mid].get("tick", 0)) * 1000.0 / _tick_rate)) <= seconds * 1000.0:
			lo = mid + 1
		else:
			hi = mid
	seek_requested.emit(lo - 1)


func _populate_highlights() -> void:
	if _highlights == null:
		return
	_highlights.clear()
	_highlights.add_item(Words.text("Highlights"))
	# Markers reference persisted events; they never infer damage or outcomes.
	var names := {"KNOCKDOWN": "On the ground", "GUARD_BREAK": "Guard broken", "PARRY": "Parrying", "DEATH": "Defeated", "SKILL_CAST_START": "Casting", "BATTLE_ENDED": "Battle finished"}
	for index in range(_events.size()):
		var event: Dictionary = _events[index]
		var kind := str(event.get("event_type", ""))
		if not names.has(kind):
			continue
		var seconds := float(event.get("time_ms", float(event.get("tick", 0)) * 1000.0 / _tick_rate)) / 1000.0
		_highlights.add_item("%s · %s · %s" % [PresentationText.clock_text(seconds), Words.text(names[kind]), str(event.get("actor_combatant_id", ""))])
		_highlights.set_item_metadata(_highlights.item_count - 1, index)
		if _highlights.item_count >= 40:
			break
	_highlights.disabled = _highlights.item_count <= 1
