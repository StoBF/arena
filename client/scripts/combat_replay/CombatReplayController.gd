extends Node

signal replay_loaded(replay_package: Dictionary)
signal state_changed(snapshot: Dictionary)
signal log_message(message: String)
signal combatant_selected(snapshot: Dictionary)

const CombatEventApplierScript := preload("res://scripts/combat_replay/CombatEventApplier.gd")

var _applier: CombatEventApplierScript
var _arena_surface: Control
var _combatant_container: Control
var _projectile_layer: Control
var _aoe_layer: Control
var _arena_3d: Node

var _replay_package: Dictionary = {}
var _events: Array[Dictionary] = []
var _checkpoints: Array[Dictionary] = []
var _current_tick: int = 0
var _applied_event_count: int = 0
var _last_event_index: int = -1
var _last_event: Dictionary = {}
var _playback_time_ms: float = 0.0
var _is_playing: bool = false
var _replay_speed: float = 0.75
var _total_ticks: int = 0


func _ready() -> void:
	set_process(true)


func setup(
	arena_surface: Control,
	combatant_container: Control,
	projectile_layer: Control = null,
	aoe_layer: Control = null,
	arena_3d: Node = null,
) -> void:
	_arena_surface = arena_surface
	_combatant_container = combatant_container
	_projectile_layer = projectile_layer
	_aoe_layer = aoe_layer
	_arena_3d = arena_3d
	if _applier == null:
		_applier = CombatEventApplierScript.new()
		_applier.debug_message.connect(_on_applier_debug_message)
		_applier.combatant_selected.connect(_on_combatant_selected)
	_applier.configure(
		_arena_surface,
		_combatant_container,
		_projectile_layer,
		_aoe_layer,
		_arena_3d,
	)


func load_replay_package(replay_package: Dictionary) -> void:
	_replay_package = replay_package.duplicate(true)
	_events = []
	_checkpoints = []
	var events: Array = replay_package.get("events", [])
	for event: Dictionary in events:
		_events.append(event.duplicate(true))
	var checkpoints: Array = replay_package.get("checkpoints", [])
	for checkpoint: Dictionary in checkpoints:
		_checkpoints.append(checkpoint.duplicate(true))

	var summary: Dictionary = replay_package.get("summary", {})
	_total_ticks = max(
		int(summary.get("total_ticks", 0)),
		_last_event_tick(),
	)

	reset_replay()
	replay_loaded.emit(_replay_package)

	var warnings: Array = replay_package.get("warnings", [])
	for warning: String in warnings:
		log_message.emit("[CombatReplay] %s" % warning)

	_emit_state()


func play() -> void:
	if _events.is_empty() and _total_ticks <= 0:
		return
	_is_playing = true
	_emit_state()


func pause() -> void:
	_is_playing = false
	_emit_state()


func stop_playback() -> void:
	pause()


func toggle_playback() -> void:
	if _is_playing:
		pause()
	else:
		play()


func reset_replay() -> void:
	_is_playing = false
	_current_tick = 0
	_applied_event_count = 0
	_last_event_index = -1
	_last_event = {}
	_playback_time_ms = 0.0
	if _applier != null:
		_applier.reset_replay(
			_replay_package.get("initial_state", {}),
			_replay_package.get("world_bounds_cm", {}),
		)
	_sync_visual_time()
	_emit_state()


func refresh_visuals() -> void:
	if _applier == null:
		return
	_applier.refresh_layouts()
	_sync_visual_time()
	_emit_state()


func step_event() -> void:
	pause()
	if _applied_event_count >= _events.size():
		return
	_apply_next_event()
	_sync_visual_time()
	_emit_state()


func step_tick() -> void:
	pause()
	if _total_ticks <= 0 and _events.is_empty():
		return

	var target_tick: int = min(_total_ticks, _current_tick + 1)
	if target_tick <= _current_tick and _applied_event_count < _events.size():
		target_tick = int(_events[_applied_event_count].get("tick", _current_tick))

	_current_tick = max(_current_tick, target_tick)
	_playback_time_ms = max(_playback_time_ms, _tick_to_time_ms(_current_tick))
	while _applied_event_count < _events.size():
		var next_event: Dictionary = _events[_applied_event_count]
		if int(next_event.get("tick", 0)) > target_tick:
			break
		_apply_next_event()
	_sync_visual_time()
	_emit_state()


func set_replay_speed(speed: float) -> void:
	_replay_speed = clamp(speed, 0.1, 8.0)
	_emit_state()


func seek_to_event_index(event_index: int) -> void:
	pause()
	var target_applied_count: int = clamp(event_index + 1, 0, _events.size())
	if target_applied_count == _applied_event_count:
		return

	if target_applied_count < _applied_event_count:
		_restore_to_applied_count(target_applied_count)
	else:
		while _applied_event_count < target_applied_count:
			_apply_next_event()
	_sync_visual_time()
	_emit_state()


func _process(delta: float) -> void:
	if not _is_playing or (_events.is_empty() and _total_ticks <= 0):
		return

	_playback_time_ms += delta * 1000.0 * _replay_speed
	var state_changed_this_frame: bool = false
	var target_tick: int = min(_total_ticks, int(floor(_playback_time_ms / _tick_duration_ms())))
	if target_tick > _current_tick:
		_current_tick = target_tick
		state_changed_this_frame = true
	while _applied_event_count < _events.size():
		var next_event: Dictionary = _events[_applied_event_count]
		if float(next_event.get("time_ms", 0)) > _playback_time_ms:
			break
		_apply_next_event()
		state_changed_this_frame = true

	_sync_visual_time()

	if _applied_event_count >= _events.size() and _current_tick >= _total_ticks:
		_is_playing = false
		state_changed_this_frame = true

	if state_changed_this_frame:
		_emit_state()


func _apply_next_event() -> void:
	if _applied_event_count < 0 or _applied_event_count >= _events.size():
		return
	var event: Dictionary = _events[_applied_event_count]
	if _applier != null:
		_applier.apply_event(event)
	_last_event = event.duplicate(true)
	_last_event_index = _applied_event_count
	_applied_event_count += 1
	_current_tick = max(_current_tick, int(event.get("tick", _current_tick)))
	_playback_time_ms = max(_playback_time_ms, float(event.get("time_ms", _playback_time_ms)))


func _restore_to_applied_count(target_applied_count: int) -> void:
	var checkpoint: Dictionary = _nearest_checkpoint(target_applied_count)
	if checkpoint.is_empty():
		reset_replay()
	else:
		_is_playing = false
		_current_tick = int(checkpoint.get("tick", 0))
		_applied_event_count = int(checkpoint.get("seq_after", 0))
		_last_event_index = _applied_event_count - 1
		_last_event = _events[_last_event_index].duplicate(true) if _last_event_index >= 0 else {}
		_playback_time_ms = _tick_to_time_ms(_current_tick)
		if _applier != null:
			_applier.restore_checkpoint(
				_replay_package.get("initial_state", {}),
				checkpoint,
				_replay_package.get("world_bounds_cm", {}),
			)

	while _applied_event_count < target_applied_count:
		_apply_next_event()

	if target_applied_count == 0:
		_last_event_index = -1
		_last_event = {}


func _nearest_checkpoint(target_applied_count: int) -> Dictionary:
	var best_checkpoint: Dictionary = {}
	for checkpoint: Dictionary in _checkpoints:
		var seq_after: int = int(checkpoint.get("seq_after", 0))
		if seq_after > target_applied_count:
			continue
		if best_checkpoint.is_empty() or seq_after >= int(best_checkpoint.get("seq_after", 0)):
			best_checkpoint = checkpoint
	return best_checkpoint


func _last_event_tick() -> int:
	if _events.is_empty():
		return 0
	return int(_events[_events.size() - 1].get("tick", 0))


func _tick_duration_ms() -> float:
	var manifest: Dictionary = _replay_package.get("manifest", {})
	var tick_rate: int = max(1, int(manifest.get("tick_rate", 1)))
	return max(1.0, 1000.0 / float(tick_rate))


func _tick_to_time_ms(tick: int) -> float:
	return float(tick) * _tick_duration_ms()


func _build_state_snapshot() -> Dictionary:
	var current_event_seq: int = -1
	if not _last_event.is_empty():
		current_event_seq = int(_last_event.get("seq", -1))

	var next_event_seq: int = -1
	if _applied_event_count >= 0 and _applied_event_count < _events.size():
		next_event_seq = int(_events[_applied_event_count].get("seq", -1))

	return {
		"is_playing": _is_playing,
		"replay_speed": _replay_speed,
		"current_tick": _current_tick,
		"current_time_ms": _playback_time_ms,
		"current_event_index": _last_event_index,
		"current_event_seq": current_event_seq,
		"next_event_index": _applied_event_count,
		"next_event_seq": next_event_seq,
		"total_events": _events.size(),
		"total_ticks": _total_ticks,
		"last_event": _last_event.duplicate(true),
		"selected_combatant": _applier.get_selected_combatant_snapshot() if _applier != null else {},
		"battle_state": _applier.get_battle_state_snapshot() if _applier != null else {},
	}


func _emit_state() -> void:
	state_changed.emit(_build_state_snapshot())


func _on_applier_debug_message(message: String) -> void:
	log_message.emit(message)


func _on_combatant_selected(_combatant_id: String) -> void:
	var snapshot: Dictionary = _applier.get_selected_combatant_snapshot() if _applier != null else {}
	combatant_selected.emit(snapshot)
	_emit_state()


func _sync_visual_time() -> void:
	if _applier == null:
		return
	_applier.set_replay_time(_playback_time_ms, _current_tick)
