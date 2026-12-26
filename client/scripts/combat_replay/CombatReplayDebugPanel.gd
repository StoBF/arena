extends VBoxContainer

signal play_pause_requested
signal next_event_requested
signal next_tick_requested
signal reset_requested
signal replay_speed_changed(speed: float)
signal seek_requested(event_index: int)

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

var _events: Array[Dictionary] = []
var _log_lines: Array[String] = []
var _suppress_seek_signal: bool = false


func _ready() -> void:
	_setup_speed_options()
	_play_pause_btn.pressed.connect(func() -> void: play_pause_requested.emit())
	_next_event_btn.pressed.connect(func() -> void: next_event_requested.emit())
	_next_tick_btn.pressed.connect(func() -> void: next_tick_requested.emit())
	_reset_btn.pressed.connect(func() -> void: reset_requested.emit())
	_speed_option.item_selected.connect(_on_speed_selected)
	_event_list.item_selected.connect(_on_event_selected)
	_set_rich_text(_selected_combatant_text, "No combatant selected.")
	_set_rich_text(_last_event_text, "No events applied yet.")
	_set_rich_text(_last_projectile_text, "No projectile events yet.")
	_set_rich_text(_last_aoe_text, "No AoE events yet.")
	_set_rich_text(_debug_log_text, "Replay debug log ready.")
	replay_speed_changed.emit(DEFAULT_REPLAY_SPEED)


func set_replay_package(replay_package: Dictionary) -> void:
	var manifest: Dictionary = replay_package.get("manifest", {})
	var summary: Dictionary = replay_package.get("summary", {})
	_events = []
	var replay_events: Array = replay_package.get("events", [])
	for event: Dictionary in replay_events:
		_events.append(event.duplicate(true))

	_header_label.text = "Combat V2 Replay Debug Viewer"
	_meta_label.text = "%s | arena=%s | tick_rate=%s | winner=%s" % [
		str(manifest.get("battle_uuid", "no-battle-uuid")),
		str(manifest.get("arena_id", "unknown")),
		str(manifest.get("tick_rate", "?")),
		str(summary.get("winner_team", "?")),
	]
	_populate_event_list()


func update_state(snapshot: Dictionary) -> void:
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
	_play_pause_btn.text = "Pause" if bool(snapshot.get("is_playing", false)) else "Play"

	var selected_combatant: Dictionary = snapshot.get("selected_combatant", {})
	if selected_combatant.is_empty():
		_set_rich_text(_selected_combatant_text, "No combatant selected.")
	else:
		_set_rich_text(_selected_combatant_text, _format_combatant(selected_combatant, current_tick))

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

	if current_event_index >= 0 and current_event_index < _event_list.item_count:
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
