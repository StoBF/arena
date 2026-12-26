extends Node
## Authoritative replay feedback only. Clips are original, deterministic PCM,
## prepared once; this node owns a fixed voice pool and no timers or Tweens.

const SAMPLE_RATE := 22050
const MAX_VOICES := 6
const MAX_PER_FRAME := 3
const MAX_PER_SECOND := 14
const MAX_EVENT_AGE_MS := 180.0
const MAX_KEYS := 256
static var _clips: Dictionary = {}
static var _clip_build_count := 0

var _voices: Array[Node] = []
var _spatial_root: Node3D
var _arena: Node3D
var _viewport: Viewport
var _previous_listener := false
var _settings: Node
var _seen: Dictionary = {}
var _key_order: Array[String] = []
var _recent_wall_ms: Array[int] = []
var _forward := false
var _cursor_ms := -1.0
var _frame_voices := 0
var _enabled := true
var _volume := 0.65
var _played := 0
var _suppressed := 0
var _played_kinds: Dictionary = {}


func configure(arena: Node = null, settings: Node = null) -> void:
	_settings = settings
	if _settings == null and is_inside_tree():
		_settings = get_node_or_null("/root/ClientSettings")
	if _settings != null and _settings.has_signal("settings_changed"):
		if not _settings.is_connected("settings_changed", _on_settings_changed):
			_settings.connect("settings_changed", _on_settings_changed)
	_on_settings_changed({})
	if not _voices.is_empty():
		return
	_prepare_clips()
	_arena = arena as Node3D
	if _arena != null and _arena.is_inside_tree():
		_spatial_root = Node3D.new()
		_spatial_root.name = "ReplayCombatAudioVoices"
		_arena.add_child(_spatial_root)
		_viewport = _arena.get_viewport()
		_previous_listener = _viewport.audio_listener_enable_3d
		_viewport.audio_listener_enable_3d = true
	for index in range(MAX_VOICES):
		var voice: Node
		if _spatial_root != null:
			var spatial := AudioStreamPlayer3D.new()
			spatial.unit_size = 32.0
			spatial.max_distance = 180.0
			spatial.max_db = 0.0
			spatial.panning_strength = 0.65
			_spatial_root.add_child(spatial)
			voice = spatial
		else:
			voice = AudioStreamPlayer.new()
			add_child(voice)
		voice.name = "CombatVoice%d" % index
		voice.set("bus", "Master")
		_voices.append(voice)


func begin_forward_frame(cursor_ms: float, speed: float) -> void:
	_frame_voices = 0
	# A resumed/seeked replay never flushes a backlog of old contacts into audio.
	if cursor_ms < _cursor_ms or speed > 2.0 or speed <= 0.0 or not _enabled:
		suspend()
		_cursor_ms = cursor_ms
		return
	_cursor_ms = cursor_ms
	_forward = true


func consume_event(event: Dictionary) -> void:
	if not _forward or not _enabled or _volume <= 0.0:
		return
	var kind := _sound_kind(event)
	if kind.is_empty():
		return
	var key := _event_key(event, kind)
	if _seen.has(key):
		return
	_seen[key] = true
	_key_order.append(key)
	if _key_order.size() > MAX_KEYS:
		_seen.erase(_key_order.pop_front())
	if _cursor_ms - float(event.get("time_ms", _cursor_ms)) > MAX_EVENT_AGE_MS:
		_suppressed += 1
		return
	var now := Time.get_ticks_msec()
	while not _recent_wall_ms.is_empty() and now - _recent_wall_ms[0] >= 1000:
		_recent_wall_ms.pop_front()
	var important := kind in ["warning", "finish"]
	if _frame_voices >= MAX_PER_FRAME or (_recent_wall_ms.size() >= MAX_PER_SECOND and not important):
		_suppressed += 1
		return
	var voice: Node = null
	for candidate in _voices:
		if is_instance_valid(candidate) and not bool(candidate.get("playing")):
			voice = candidate
			break
	if voice == null:
		_suppressed += 1
		return
	voice.set("stream", _clips[kind])
	voice.set("volume_db", linear_to_db(_volume) - (7.0 if important else 10.0))
	voice.set("pitch_scale", 1.0)
	if voice is AudioStreamPlayer3D:
		var position := Vector3.ZERO
		if _arena != null and _arena.has_method("server_cm_to_world_position") and event.get("position_x_cm") != null and event.get("position_z_cm") != null:
			position = _arena.call("server_cm_to_world_position", {"x": event["position_x_cm"], "z": event["position_z_cm"]})
		elif _arena != null and _arena.has_method("get_arena_center"):
			position = _arena.call("get_arena_center")
		(voice as AudioStreamPlayer3D).global_position = position + Vector3.UP
	voice.call("play")
	_frame_voices += 1
	_recent_wall_ms.append(now)
	_played += 1
	_played_kinds[kind] = int(_played_kinds.get(kind, 0)) + 1


func suspend(clear_history: bool = false) -> void:
	_forward = false
	for voice in _voices:
		if is_instance_valid(voice):
			voice.call("stop")
	if clear_history:
		_seen.clear()
		_key_order.clear()
		_recent_wall_ms.clear()
		_cursor_ms = -1.0


func get_diagnostics() -> Dictionary:
	var active := 0
	for voice in _voices:
		if is_instance_valid(voice) and bool(voice.get("playing")):
			active += 1
	return {"played": _played, "kinds": _played_kinds.duplicate(), "suppressed": _suppressed,
		"active_voices": active, "voice_count": _voices.size(), "cached_clips": _clips.size(),
		"clip_build_count": _clip_build_count, "dedup_keys": _seen.size(), "forward": _forward,
		"spatial": _spatial_root != null, "enabled": _enabled, "volume": _volume}


func _on_settings_changed(_snapshot: Dictionary) -> void:
	if _settings != null:
		if _settings.has_method("combat_sounds_enabled"):
			_enabled = bool(_settings.call("combat_sounds_enabled"))
		if _settings.has_method("combat_sounds_volume"):
			_volume = clampf(float(_settings.call("combat_sounds_volume")), 0.0, 1.0)
	# Settings changes take effect on existing voices immediately, including mute.
	suspend()


func _exit_tree() -> void:
	suspend()
	if is_instance_valid(_spatial_root):
		_spatial_root.free()
	if is_instance_valid(_viewport):
		_viewport.audio_listener_enable_3d = _previous_listener
	_voices.clear()
	if is_instance_valid(_settings) and _settings.is_connected("settings_changed", _on_settings_changed):
		_settings.disconnect("settings_changed", _on_settings_changed)


static func _sound_kind(event: Dictionary) -> String:
	var payload: Dictionary = event.get("payload", {})
	var hints: Dictionary = event.get("presentation_hints", {})
	if bool(hints.get("replay_client_ignore", false)):
		return ""
	match str(event.get("event_type", "")).to_upper():
		"DAMAGE", "HAZARD_DAMAGE":
			return "hit" if float(payload.get("amount", payload.get("damage", 0))) > 0 else ""
		"BLOCK", "PARRY": return "block"
		"PERFECT_BLOCK": return "perfect_block"
		"MISS": return "miss"
		"DODGE": return "dodge"
		"KNOCKDOWN", "DOWNED": return "knockdown"
		"BATTLE_ENDED": return "finish"
		"SKILL_CAST_START":
			# Only the server's committed heavy-action timing authorizes a warning.
			if str(payload.get("warden_action", "")) in ["vault_breaker", "stone_sweep", "fault_slam"] and payload.has("active_tick") and int(payload["active_tick"]) > int(event.get("tick", 0)):
				return "warning"
	return ""


static func _event_key(event: Dictionary, kind: String) -> String:
	var payload: Dictionary = event.get("payload", {})
	var actor := str(payload.get("source_id", event.get("actor_combatant_id", "")))
	var targets: Array = event.get("target_ids", [])
	var target := str(payload.get("target_id", targets[0] if not targets.is_empty() else ""))
	var attack := str(payload.get("action_id", payload.get("attack_id", payload.get("correlation_id", ""))))
	var tick := int(payload.get("active_tick", event.get("tick", 0)))
	# A blocked chip hit and its BLOCK row represent the same contact. Diagnostic
	# aliases are ignored above; identity remains independent of event sequence.
	var family := "contact" if kind in ["hit", "block", "perfect_block"] else kind
	return "%s|%s|%s|%s|%s|%d" % [event.get("battle_uuid", ""), family, actor, target, attack, tick]


static func _prepare_clips() -> void:
	if not _clips.is_empty():
		return
	for kind in ["hit", "block", "perfect_block", "miss", "dodge", "knockdown", "warning", "finish"]:
		_clips[kind] = _synthesize(kind)
		_clip_build_count += 1


static func _synthesize(kind: String) -> AudioStreamWAV:
	var duration := 0.14
	var frequency := 120.0
	match kind:
		"block": frequency = 510.0; duration = 0.16
		"perfect_block": frequency = 830.0; duration = 0.23
		"miss": frequency = 290.0; duration = 0.11
		"dodge": frequency = 440.0; duration = 0.16
		"knockdown": frequency = 75.0; duration = 0.28
		"warning": frequency = 155.0; duration = 0.42
		"finish": frequency = 330.0; duration = 0.5
	var count := int(duration * SAMPLE_RATE)
	var data := PackedByteArray()
	data.resize(count * 2)
	var noise_state: int = 17041 # private deterministic noise; never randf/randi
	for sample_index in range(count):
		var t := float(sample_index) / SAMPLE_RATE
		var progress := t / duration
		noise_state = (noise_state * 1103515245 + 12345) & 0x7fffffff
		var noise := float(noise_state) / 1073741824.0 - 1.0
		var envelope := minf(1.0, t / 0.004) * pow(1.0 - progress, 2.0)
		var tone := sin(TAU * frequency * t * (1.0 - 0.22 * progress))
		var value := 0.0
		match kind:
			"hit": value = 0.62 * tone + 0.28 * noise * exp(-t * 42.0)
			"block", "perfect_block": value = 0.32 * tone + 0.19 * sin(TAU * frequency * 2.73 * t) + 0.16 * noise * exp(-t * 35.0)
			"miss": value = 0.22 * noise * sin(PI * progress)
			"dodge": value = 0.18 * noise * sin(PI * progress) + 0.09 * sin(TAU * (frequency * t + 210.0 * t * t))
			"knockdown": value = 0.62 * tone + 0.18 * noise * exp(-t * 20.0)
			"warning": value = 0.32 * tone + 0.12 * sin(TAU * frequency * 1.5 * t)
			"finish": value = 0.21 * sin(TAU * frequency * t) + 0.14 * sin(TAU * frequency * 1.5 * t) + 0.10 * sin(TAU * frequency * 2.0 * t)
		data.encode_s16(sample_index * 2, int(clampf(value * envelope, -1.0, 1.0) * 32767))
	var stream := AudioStreamWAV.new()
	stream.format = AudioStreamWAV.FORMAT_16_BITS
	stream.mix_rate = SAMPLE_RATE
	stream.stereo = false
	stream.data = data
	return stream
