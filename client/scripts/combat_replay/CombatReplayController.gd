extends Node

signal replay_loaded(replay_package: Dictionary)
## A manual seek to the last row is not a request to leave the player.
signal playback_finished
signal state_changed(snapshot: Dictionary)
signal log_message(message: String)
signal combatant_selected(snapshot: Dictionary)

const CombatEventApplierScript := preload("res://scripts/combat_replay/CombatEventApplier.gd")
const ReplayCombatAudioScript := preload("res://scripts/combat_replay/ReplayCombatAudio.gd")

var _applier: CombatEventApplierScript
var _arena_surface: Control
var _combatant_container: Control
var _projectile_layer: Control
var _aoe_layer: Control
var _arena_3d: Node
var _combat_audio: ReplayCombatAudioScript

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
var _batching_seek_presentation: bool = false
var _batching_playback_frame: bool = false
# Optional, local-only timing probe. Disabled in ordinary gameplay.
var _profile_replay := OS.get_environment("REPLAY_PROFILE") == "1"
var _profile_last_frame: Dictionary = {}
var _profile_applied_tokens: PackedStringArray = []
var _profile_event_us := 0
var _profile_camera_us := 0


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
	if _combat_audio == null:
		_combat_audio = ReplayCombatAudioScript.new()
		_combat_audio.name = "ReplayCombatAudio"
		add_child(_combat_audio)
		_combat_audio.configure(_arena_3d)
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
	if not bool(replay_package.get("ok", false)):
		pause()
		if _combat_audio != null:
			_combat_audio.suspend(true)
		# Clear any previous replay before reporting a compatibility failure so
		# no partially initialized entities remain visible.
		_replay_package = {}
		_events = []
		_checkpoints = []
		_applied_event_count = 0
		_last_event_index = -1
		_last_event = {}
		_current_tick = 0
		_total_ticks = 0
		_playback_time_ms = 0.0
		if _applier != null:
			_applier.set_experimental_traversal_enabled(false)
			_applier.reset_replay({}, {})
		var code := str(replay_package.get("code", "REPLAY_UNSUPPORTED"))
		var message := str(replay_package.get("error", "Replay could not be loaded."))
		log_message.emit("[CombatReplay:%s] %s" % [code, message])
		_emit_state()
		return
	_replay_package = replay_package.duplicate(true)
	if _applier != null:
		_applier.set_experimental_traversal_enabled(bool(replay_package.get("compatibility", {}).get("arena_traversal_v1", false)))
	_events = []
	_checkpoints = []
	# The owned package above is already a deep copy. The ordered rows are
	# read-only; do not duplicate every nested payload again for indexing.
	_events.assign(_replay_package.get("events", []))
	_checkpoints.assign(_replay_package.get("checkpoints", []))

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
	if not _events.is_empty() and _applied_event_count >= _events.size():
		reset_replay()
	_is_playing = true
	_set_camera_playback_active(true)
	_emit_state()


func pause() -> void:
	_is_playing = false
	if _combat_audio != null:
		_combat_audio.suspend()
	_set_camera_playback_active(false)
	_emit_state()


func _set_camera_playback_active(active: bool) -> void:
	if _arena_3d != null and is_instance_valid(_arena_3d) and _arena_3d.has_method("set_camera_playback_active"):
		_arena_3d.call("set_camera_playback_active", active)


func stop_playback() -> void:
	pause()


func toggle_playback() -> void:
	if _is_playing:
		pause()
	else:
		play()


func reset_replay() -> void:
	_is_playing = false
	if _combat_audio != null:
		_combat_audio.suspend(true)
	_set_camera_playback_active(false)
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
	_frame_presentation_camera(true)
	_sync_visual_time()
	_emit_state()


func refresh_visuals() -> void:
	if _applier == null:
		return
	_applier.refresh_layouts()
	_sync_visual_time()
	_emit_state()


func get_presentation_readability_snapshot() -> Dictionary:
	var snapshot: Dictionary = {}
	if _applier != null:
		if _applier.has_method("get_presentation_focus_snapshot"):
			snapshot["focus"] = _applier.call("get_presentation_focus_snapshot")
		if _applier.has_method("get_presentation_label_layout_snapshot"):
			snapshot["labels"] = _applier.call("get_presentation_label_layout_snapshot")
	if _arena_3d != null and is_instance_valid(_arena_3d) and _arena_3d.has_method("get_presentation_readability_diagnostics"):
		snapshot["camera"] = _arena_3d.call("get_presentation_readability_diagnostics")
	return snapshot


func _frame_presentation_camera(immediate: bool = false) -> void:
	if _batching_seek_presentation:
		return
	if _arena_3d == null or not is_instance_valid(_arena_3d) or _applier == null:
		return
	if not _arena_3d.has_method("frame_combatants") or not _applier.has_method("get_presentation_bounds_world"):
		return
	if _applier.has_method("get_presentation_focus_bounds_world"):
		var focused: Variant = _applier.call("get_presentation_focus_bounds_world")
		if focused is Dictionary:
			var focused_data: Dictionary = focused as Dictionary
			var focused_bounds: Array = focused_data.get("bounds", []) as Array
			if not focused_bounds.is_empty():
				_arena_3d.call("frame_combatants", focused_bounds, immediate, focused_data)
				return
	var bounds: Variant = _applier.call("get_presentation_bounds_world")
	if bounds is Array and not (bounds as Array).is_empty():
		_arena_3d.call("frame_combatants", bounds, immediate, {})


func step_event() -> void:
	pause()
	if _applied_event_count >= _events.size():
		return
	var pending_diagnostic_camera := _apply_next_event()
	_sync_visual_time()
	if pending_diagnostic_camera:
		_frame_presentation_camera(false)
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
	var pending_diagnostic_camera := false
	while _applied_event_count < _events.size():
		var next_event: Dictionary = _events[_applied_event_count]
		if int(next_event.get("tick", 0)) > target_tick:
			break
		pending_diagnostic_camera = _apply_next_event()
	_sync_visual_time()
	if pending_diagnostic_camera:
		_frame_presentation_camera(false)
	_emit_state()


func set_replay_speed(speed: float) -> void:
	_replay_speed = clamp(speed, 0.1, 8.0)
	if _combat_audio != null and _replay_speed > 2.0:
		_combat_audio.suspend()
	_emit_state()


func seek_to_event_index(event_index: int) -> void:
	pause()
	if _combat_audio != null:
		_combat_audio.suspend(true)
	var target_applied_count: int = clamp(event_index + 1, 0, _events.size())
	if target_applied_count == _applied_event_count:
		return

	# Apply every authoritative event in the same order. Only intermediate
	# camera framing and marker/label redraws are unnecessary during a seek.
	_batching_seek_presentation = true
	if _applier != null:
		_applier.set_presentation_batching(true)
	if target_applied_count < _applied_event_count:
		_restore_to_applied_count(target_applied_count)
	else:
		while _applied_event_count < target_applied_count:
			_apply_next_event()
	if _applier != null:
		_applier.set_presentation_batching(false)
	_batching_seek_presentation = false
	_frame_presentation_camera(true)
	_sync_visual_time()
	_emit_state()


func _process(delta: float) -> void:
	if not _is_playing or (_events.is_empty() and _total_ticks <= 0):
		return
	var profile_start := Time.get_ticks_usec() if _profile_replay else 0
	_profile_event_us = 0
	_profile_camera_us = 0
	if _profile_replay and _applier != null:
		_applier._profile_event_refresh_us = 0
		_applier._profile_actor_clock_us = 0
		_applier._profile_focus_us = 0
	var profile_count_before := _applied_event_count

	_playback_time_ms += delta * 1000.0 * _replay_speed
	if _combat_audio != null:
		_combat_audio.begin_forward_frame(_playback_time_ms, _replay_speed)
	var state_changed_this_frame: bool = false
	var target_tick: int = min(_total_ticks, int(floor(_playback_time_ms / _tick_duration_ms())))
	if target_tick > _current_tick:
		_current_tick = target_tick
		state_changed_this_frame = true
	var pending_diagnostic_camera := false
	# These events are consumed in one rendered frame. Apply every authoritative
	# event in order, but draw/layout/focus the camera once after the batch.
	var use_frame_batch := not (_profile_replay and OS.get_environment("REPLAY_PROFILE_LEGACY") == "1")
	_batching_playback_frame = use_frame_batch
	if use_frame_batch and _applier != null:
		_applier.set_playback_frame_batching(true)
	while _applied_event_count < _events.size():
		var next_event: Dictionary = _events[_applied_event_count]
		if float(next_event.get("time_ms", 0)) > _playback_time_ms:
			break
		pending_diagnostic_camera = _apply_next_event(true)
		state_changed_this_frame = true
	_batching_playback_frame = false
	var profile_sync_start := Time.get_ticks_usec() if _profile_replay else 0
	_sync_visual_time()
	if use_frame_batch and _applier != null:
		# Logical state, clock, animations and focus still advance at every event.
		# Only the final visible actor labels/HP are published once per frame.
		_applier.set_playback_frame_batching(false)
	var profile_sync := Time.get_ticks_usec() - profile_sync_start if _profile_replay else 0
	if pending_diagnostic_camera or (use_frame_batch and _applied_event_count > profile_count_before):
		_frame_presentation_camera(false)

	var completed := _applied_event_count >= _events.size() and _current_tick >= _total_ticks
	if completed:
		_is_playing = false
		_set_camera_playback_active(false)
		state_changed_this_frame = true

	var profile_emit_start := Time.get_ticks_usec() if _profile_replay else 0
	if state_changed_this_frame:
		_emit_state()
	if completed:
		playback_finished.emit()
	if _profile_replay:
		_profile_last_frame = {"total_us": Time.get_ticks_usec() - profile_start,
			"event_us": _profile_event_us, "camera_us": _profile_camera_us,
			"event_refresh_us": _applier._profile_event_refresh_us if _applier != null else 0,
			"actor_clock_us": _applier._profile_actor_clock_us if _applier != null else 0,
			"focus_us": _applier._profile_focus_us if _applier != null else 0,
			"sync_us": profile_sync, "emit_us": Time.get_ticks_usec() - profile_emit_start,
			"event_count": _applied_event_count - profile_count_before,
			"applied": _applied_event_count, "tick": _current_tick}


func _apply_next_event(natural_forward: bool = false) -> bool:
	if _applied_event_count < 0 or _applied_event_count >= _events.size():
		return false
	var event: Dictionary = _events[_applied_event_count]
	if _profile_replay:
		_profile_applied_tokens.append("%s|%s|%s" % [event.get("seq", ""), event.get("tick", ""), event.get("event_type", "")])
	var diagnostic_only := CombatEventApplierScript.is_presentation_diagnostic(event)
	var profile_start := Time.get_ticks_usec() if _profile_replay else 0
	if _applier != null:
		_applier.apply_event(event)
	# Manual stepping/checkpoint restoration uses the default false. Only the
	# natural _process loop dispatches sounds, after authoritative event apply.
	if natural_forward and _is_playing and _combat_audio != null:
		_combat_audio.consume_event(event)
	if _profile_replay:
		_profile_event_us += Time.get_ticks_usec() - profile_start
	# Keep the presentation camera focused on the current living combatants as
	# authoritative movement/engagement changes their visual bounds. The arena
	# controller smooths this update when immediate=false, avoiding per-tick
	# jumps while allowing a converging 1v1 to become readable.
	if not diagnostic_only and not _batching_playback_frame:
		profile_start = Time.get_ticks_usec() if _profile_replay else 0
		_frame_presentation_camera(false)
		if _profile_replay:
			_profile_camera_us += Time.get_ticks_usec() - profile_start
	_last_event = event.duplicate(true)
	_last_event_index = _applied_event_count
	_applied_event_count += 1
	_current_tick = max(_current_tick, int(event.get("tick", _current_tick)))
	_playback_time_ms = max(_playback_time_ms, float(event.get("time_ms", _playback_time_ms)))
	return diagnostic_only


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
			_applier.rebuild_attack_presentation(_events, _applied_event_count, checkpoint)
			_applier.rebuild_movement_presentation(_events, _applied_event_count, checkpoint)
			if _applier.has_method("rebuild_presentation_focus"):
				_applier.call("rebuild_presentation_focus", _events, _applied_event_count)
			if _applier.has_method("rebuild_projectile_visuals"):
				_applier.call("rebuild_projectile_visuals", _events, _applied_event_count)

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
		"combatants": _applier.get_all_combatant_snapshots() if _applier != null else [],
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


func get_event_range(first_index: int, last_index: int) -> Array[Dictionary]:
	return _events.slice(maxi(0, first_index), mini(_events.size(), last_index + 1))
