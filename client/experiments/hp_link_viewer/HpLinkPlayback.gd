extends RefCounted
## Display state only: seek replays absolute actor snapshots, never combat rules.

const Fixture = preload("res://HpLinkFixture.gd")
var _fixture: Dictionary = {}
var _position_tick: float = -1.0
var _playing: bool = false
var _speed: float = 1.0
var _snapshot: Dictionary = {}

func load_fixture(value: Variant) -> Dictionary:
	var result: Dictionary = Fixture.new().validate_case(value)
	if not result.ok:
		_fixture = {}
		_snapshot = {}
		_playing = false
		_position_tick = -1.0
		return {"ok": false, "error": result.error}
	_fixture = result.fixture
	_playing = false
	_position_tick = float(_fixture.start_tick) - 1.0
	_rebuild()
	return {"ok": true, "error": ""}

func seek_tick(value: float) -> void:
	if _fixture.is_empty() or not is_finite(value):
		return
	_position_tick = clampf(value, float(_fixture.start_tick) - 1.0, float(_fixture.end_tick))
	if _position_tick >= float(_fixture.end_tick):
		_playing = false
	_rebuild()

func play() -> void:
	if _fixture.is_empty():
		return
	if _position_tick >= float(_fixture.end_tick):
		restart()
	_playing = true
	_rebuild()

func pause() -> void:
	_playing = false
	if not _fixture.is_empty():
		_rebuild()

func set_speed(value: float) -> bool:
	if not is_finite(value) or value < 0.1 or value > 8.0:
		return false
	_speed = value
	if not _fixture.is_empty():
		_rebuild()
	return true

func advance(delta: float) -> void:
	if _playing and is_finite(delta) and delta >= 0.0:
		seek_tick(_position_tick + delta * float(_fixture.tick_rate) * _speed)

func restart() -> void:
	if _fixture.is_empty():
		return
	_playing = false
	_position_tick = float(_fixture.start_tick) - 1.0
	_rebuild()

func get_snapshot() -> Dictionary:
	return _snapshot.duplicate(true)

func _rebuild() -> void:
	var actors := {}
	for actor in _fixture.initial_actors:
		actors[actor.id] = actor
	var sources := {}
	var links := {}
	var pulses: Array = []
	var last_event := {}
	var last_terminal_event := {}
	var terminal_reason := ""
	var count := 0
	for event in _fixture.events:
		if float(event.tick) > _position_tick:
			break
		count += 1
		last_event = event
		# Absolute projection snapshots are display values, not HP/stamina deltas.
		for actor in event.actors_after:
			actors[actor.id] = actor
		match event.transition.kind:
			"source_created":
				sources[event.source.source_id] = event.source
			"link_created":
				links[event.link.link_id] = event.link
			"link_cancelled":
				links.erase(event.link.link_id)
				terminal_reason = event.transition.cancellation_reason
				last_terminal_event = event
			"source_ended":
				sources.erase(event.source.source_id)
				for lid in links.keys():
					if links[lid].source_id == event.source.source_id:
						links.erase(lid)
				terminal_reason = event.transition.cancellation_reason
				last_terminal_event = event
			"pulse":
				var duration: float = maxf(1.0, float(_fixture.tick_rate) * 0.8)
				var progress: float = (_position_tick - float(event.tick)) / duration
				if progress >= 0.0 and progress < 1.0:
					var pulse: Dictionary = event.duplicate(true)
					pulse.visual_progress = progress
					pulses.append(pulse)
	var visible_pulses: Array = []
	for pulse in pulses:
		if sources.has(pulse.source.source_id) and (pulse.link == null or links.has(pulse.link.link_id)):
			visible_pulses.append(pulse)
	_snapshot = {
		"position_tick": _position_tick, "playing": _playing, "speed": _speed,
		"start_tick": _fixture.start_tick, "end_tick": _fixture.end_tick, "tick_rate": _fixture.tick_rate,
		"actors": actors, "sources": sources, "links": links, "recent_pulses": visible_pulses,
		"last_event": last_event, "last_terminal_event": last_terminal_event,
		"terminal_reason": terminal_reason, "applied_event_count": count,
	}
