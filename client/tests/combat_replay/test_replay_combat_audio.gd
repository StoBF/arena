extends SceneTree
## Production audio/controller, simulated replay clock, no network/server.
const Audio := preload("res://scripts/combat_replay/ReplayCombatAudio.gd")
const Language := preload("res://scripts/arena/ArenaText.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
class AudioSettings extends Node:
	signal settings_changed(snapshot: Dictionary)
	var enabled := true
	var volume := 0.65
	func combat_sounds_enabled() -> bool: return enabled
	func combat_sounds_volume() -> float: return volume

var checks := 0
var failures: Array[String] = []

func _initialize() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)

func event(kind: String, tick: int = 1, source: String = "a", target: String = "b") -> Dictionary:
	return {"battle_uuid": "audio-only-fixture", "seq": tick, "tick": tick, "time_ms": tick * 100,
		"event_type": kind, "actor_combatant_id": source, "target_ids": [target],
		"payload": {"amount": 4, "target_id": target, "active_tick": tick}}

func feed(audio: Node, row: Dictionary) -> void:
	audio.begin_forward_frame(float(row.time_ms), 1.0)
	audio.consume_event(row)

func _run() -> void:
	var settings := AudioSettings.new()
	root.add_child(settings)
	var audio := Audio.new()
	root.add_child(audio)
	audio.configure(null, settings)
	check(audio.get_diagnostics().cached_clips == 8, "eight semantic clips are cached")
	check(audio.get_diagnostics().clip_build_count == 8, "PCM generated once per kind")
	check(audio.get_diagnostics().voice_count == 6, "voice nodes have fixed capacity")
	for kind in ["ATTACK", "ATTACK_START", "BASIC_ATTACK_START", "POSTURE_DAMAGE", "STAMINA_RESTORED"]:
		feed(audio, event(kind))
	check(audio.get_diagnostics().played == 0, "attack intent and diagnostics never invent a hit")
	var damage := event("DAMAGE")
	feed(audio, damage)
	check(audio.get_diagnostics().played == 1, "positive DAMAGE plays one contact")
	audio.consume_event(damage)
	var alias := damage.duplicate(true)
	alias.event_type = "COUNTER_DAMAGE"
	alias.presentation_hints = {"replay_client_ignore": true}
	audio.consume_event(alias)
	check(audio.get_diagnostics().played == 1, "same action and diagnostic alias are not doubled")
	check((audio.get("_voices") as Array)[0].bus == "Master", "Master mute and volume remain authoritative")
	audio.suspend(true)
	feed(audio, event("PERFECT_BLOCK", 2))
	feed(audio, event("DAMAGE", 2))
	check(audio.get_diagnostics().played == 2, "block and chip DAMAGE share one contact")
	check(audio.get_diagnostics().kinds.get("perfect_block", 0) == 1, "perfect block has its own sound")
	for kind in ["MISS", "DODGE", "KNOCKDOWN", "BATTLE_ENDED"]:
		audio.suspend(true)
		feed(audio, event(kind, 3))
		var sound_kind: String = {"MISS":"miss","DODGE":"dodge","KNOCKDOWN":"knockdown","BATTLE_ENDED":"finish"}[kind]
		check(audio.get_diagnostics().kinds.get(sound_kind, 0) == 1, kind + " distinct semantic cue")
	var warning := event("SKILL_CAST_START", 4)
	warning.payload.warden_action = "stone_sweep"
	warning.payload.active_tick = 8
	audio.suspend(true)
	feed(audio, warning)
	check(audio.get_diagnostics().kinds.get("warning", 0) == 1, "committed future heavy action authorizes warning")
	warning.payload.erase("active_tick")
	check(Audio._sound_kind(warning).is_empty(), "missing authoritative heavy timing is silent")
	var zero := event("DAMAGE", 5)
	zero.payload.amount = 0
	check(Audio._sound_kind(zero).is_empty(), "zero damage does not sound like a hit")
	audio.suspend(true)
	var before: int = audio.get_diagnostics().played
	audio.begin_forward_frame(1000, 1.0)
	audio.consume_event(event("DAMAGE", 1))
	check(audio.get_diagnostics().played == before, "old contacts after hitch are dropped, not burst")
	audio.begin_forward_frame(1100, 4.0)
	audio.consume_event(event("DAMAGE", 11))
	check(audio.get_diagnostics().played == before, "speed above 2x is silent")
	feed(audio, event("DAMAGE", 12))
	check(audio.get_diagnostics().played == before + 1, "return to normal speed resumes future contacts")
	audio.suspend()
	check(audio.get_diagnostics().active_voices == 0, "pause stops outstanding voices")
	audio.consume_event(event("DAMAGE", 13))
	check(audio.get_diagnostics().played == before + 1, "paused event dispatch is silent")
	audio.begin_forward_frame(100, 1.0)
	audio.consume_event(event("DAMAGE", 1))
	check(audio.get_diagnostics().active_voices == 0, "backward clock stops and suppresses audio")
	settings.enabled = false
	settings.settings_changed.emit({})
	feed(audio, event("DAMAGE", 14))
	check(audio.get_diagnostics().played == before + 1, "disabled setting suppresses future hits")
	settings.enabled = true
	settings.volume = 0
	settings.settings_changed.emit({})
	feed(audio, event("DAMAGE", 15))
	check(audio.get_diagnostics().played == before + 1, "zero combat volume suppresses audio")
	settings.volume = 0.65
	settings.settings_changed.emit({})
	audio.suspend(true)
	audio.begin_forward_frame(2000, 1.0)
	for index in range(20):
		audio.consume_event(event("DAMAGE", 20, "a%d" % index))
	check(audio.get_diagnostics().active_voices <= Audio.MAX_VOICES, "simultaneous events respect voice cap")
	check(audio.get_diagnostics().played - (before + 1) == Audio.MAX_PER_FRAME, "per-frame burst cap is bounded")
	audio.begin_forward_frame(2100,1.0)
	for index in range(3):
		audio.consume_event(event("DAMAGE",21,"six%d" % index))
	check(audio.get_diagnostics().active_voices == Audio.MAX_VOICES, "two frames can fill exactly the fixed six voices")
	var full_count: int = audio.get_diagnostics().played
	feed(audio,event("DAMAGE",22,"seventh"))
	check(audio.get_diagnostics().played == full_count, "full pool drops instead of allocating or stealing a voice")
	audio.suspend(true)
	var rate_before: int = audio.get_diagnostics().played
	for index in range(30):
		audio.suspend()
		feed(audio,event("DAMAGE",30+index,"rate"))
	check(audio.get_diagnostics().played-rate_before == Audio.MAX_PER_SECOND,"sustained event rate is capped per wall second")
	for index in range(350):
		audio.begin_forward_frame(2000 + index * 100, 1.0)
		audio.consume_event(event("DAMAGE", 20 + index, "many"))
	check(audio.get_diagnostics().dedup_keys <= Audio.MAX_KEYS, "long replay dedup memory is bounded")
	check(audio.get_diagnostics().clip_build_count == 8, "no per-hit PCM generation")
	check(get_processed_tweens().is_empty(), "combat audio creates no Tween")
	var second_audio := Audio.new()
	root.add_child(second_audio)
	second_audio.configure(null, settings)
	check(second_audio.get_diagnostics().clip_build_count == 8, "next replay shares prepared clip cache")
	second_audio.free()

	# Real controller call sites: only its natural _process route may sound.
	var controller: Node = load("res://scripts/combat_replay/CombatReplayController.gd").new()
	root.add_child(controller)
	controller.set_process(false)
	var controller_audio := Audio.new()
	controller.add_child(controller_audio)
	controller_audio.configure(null, settings)
	controller.set("_combat_audio", controller_audio)
	var rows: Array[Dictionary] = [event("DAMAGE", 1),event("MISS", 2),event("DODGE", 3),event("BATTLE_ENDED", 4)]
	var original := JSON.stringify(rows)
	controller.load_replay_package({"ok":true,"events":rows,"checkpoints":[],"manifest":{"tick_rate":10},"summary":{"total_ticks":4}})
	controller.set_replay_speed(1)
	controller.step_event()
	check(controller_audio.get_diagnostics().played == 0, "controller manual event step is silent")
	controller.step_tick()
	check(controller_audio.get_diagnostics().played == 0, "controller manual tick step is silent")
	controller.reset_replay()
	controller.play()
	controller._process(0.1)
	check(controller_audio.get_diagnostics().played == 1, "controller natural forward playback sounds")
	controller.pause()
	check(controller_audio.get_diagnostics().active_voices == 0, "controller pause drains voices immediately")
	controller.seek_to_event_index(2)
	check(controller_audio.get_diagnostics().played == 1, "forward seek applies state silently")
	controller.seek_to_event_index(0)
	check(controller_audio.get_diagnostics().played == 1, "backward seek restores state silently")
	controller.play()
	controller._process(0.1)
	check(controller_audio.get_diagnostics().played == 2, "resume sounds only the next natural event")
	controller.reset_replay()
	check(controller_audio.get_diagnostics().active_voices == 0, "reset stops voices")
	controller.set_replay_speed(4)
	controller.play()
	controller._process(0.1)
	check(controller_audio.get_diagnostics().played == 2, "controller 4x playback applies all state without sound burst")
	check(controller.get("_applied_event_count") == 4, "audio suppression preserves authoritative event count")
	check(JSON.stringify(controller.get("_events")) == original, "audio leaves event content and ordering unchanged")
	controller.free()

	# Spatial pool belongs to its actual world and is explicitly released.
	var world := Node3D.new()
	root.add_child(world)
	var spatial := Audio.new()
	root.add_child(spatial)
	spatial.configure(world, settings)
	var owned_voices: Node3D = spatial.get("_spatial_root")
	var voice_id := owned_voices.get_instance_id()
	check(spatial.get_diagnostics().spatial, "3D arena enables spatial feedback")
	check(owned_voices.get_parent() == world, "3D voices inhabit arena world")
	spatial.free()
	check(not is_instance_id_valid(voice_id), "audio owner frees all external spatial voices")
	world.free()

	# Config writes restore the exact previous bytes; this is an isolated profile.
	var config_path := "user://client_settings.cfg"
	var old_config := FileAccess.get_file_as_bytes(config_path) if FileAccess.file_exists(config_path) else PackedByteArray()
	var client_settings := root.get_node("ClientSettings")
	client_settings.set_combat_sound_settings(false, 0.27)
	client_settings.load_settings()
	check(not client_settings.combat_sounds_enabled() and is_equal_approx(client_settings.combat_sounds_volume(),0.27), "combat settings survive reload")
	client_settings.set_combat_sound_settings(true, 7)
	check(client_settings.combat_sounds_volume() == 1, "volume is clamped")
	var cfg := FileAccess.open(config_path, FileAccess.WRITE)
	cfg.store_buffer(old_config)
	cfg.close()
	client_settings.load_settings()
	for locale in ["en","uk","pl"]:
		Language.set_locale(locale)
		for key in ["combat_sounds", "combat_volume"]:
			check(Words.text(key) != key and not Words.text(key).is_empty(), locale + " localized " + key)
		var page: Control = load("res://scenes/settings/SettingsScene.gd").new()
		root.add_child(page)
		page.size = Vector2(1024,640)
		await process_frame
		await process_frame
		check((page.find_child("CombatSoundsOption",true,false) as CheckBox).text == Words.text("combat_sounds"), locale + " settings toggle label")
		check((page.find_child("CombatVolumeOption",true,false) as HSlider).tooltip_text == Words.text("combat_volume"), locale + " settings volume label")
		var panel := page.find_child("SettingsPanel",true,false) as Control
		check(page.get_global_rect().encloses(panel.get_global_rect()), locale + " settings panel fits 1024x640 reserved content area")
		var scroll := page.find_child("SettingsScroll",true,false) as ScrollContainer
		scroll.ensure_control_visible(page.find_child("ApplySettingsButton",true,false))
		await process_frame
		check(scroll.get_global_rect().encloses((page.find_child("ApplySettingsButton",true,false) as Control).get_global_rect()), locale + " Apply remains reachable by scrolling")
		page.free()
	var result := {"checks":checks,"failures":failures,"audio":audio.get_diagnostics(),
		"input":"Godot production controller scripted replay clock; headless audio driver; no audible acceptance"}
	print("REPLAY_COMBAT_AUDIO ",JSON.stringify(result))
	var evidence := OS.get_environment("ARENA_AUDIO_EVIDENCE")
	if not evidence.is_empty():
		var file := FileAccess.open(evidence,FileAccess.WRITE)
		file.store_string(JSON.stringify(result,"  "))
		file.close()
	audio.free()
	settings.free()
	await process_frame
	await process_frame
	quit(0 if failures.is_empty() else 1)
