extends SceneTree
## Lifecycle reproduction, separate processes per mode. Never waits for a cue
## to finish; uses the ordinary UIManager shutdown drain.
var output := ""
var mode := ""
var receipt: Dictionary = {}
var owned_voice_ids: Array[int] = []
var cue_started_us := 0

func _initialize() -> void:
	_run.call_deferred()

func save() -> void:
	var file := FileAccess.open(output,FileAccess.WRITE)
	file.store_string(JSON.stringify(receipt,"  "))
	file.close()

func _run() -> void:
	mode = OS.get_environment("ARENA_AUDIO_SHUTDOWN_MODE")
	output = OS.get_environment("ARENA_AUDIO_SHUTDOWN_RESULT")
	var source := OS.get_environment("ARENA_SAVED_REPLAY_DIR").path_join("duel-replay.json")
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(source))
	var actual: Dictionary = {}
	for event: Dictionary in raw.events:
		if event.event_type == "DAMAGE":
			actual = event
			break
	if actual.is_empty() or output.is_empty():
		quit(2)
		return
	var settings := root.get_node("ClientSettings")
	settings.set_combat_sound_settings(true,0.65)
	var ui := root.get_node("UIManager")
	var audio: Node
	var player: AudioStreamPlayer
	var shell: Control
	var request_counter: int = root.get_node("NetworkManager").get("_next_request_id")
	if mode.begins_with("main-"):
		shell = load("res://scenes/Main.tscn").instantiate()
		root.add_child(shell)
		# Main's unmodified _ready establishes its real shell and close route.
		# Remove the unused Login before its deferred network probe runs.
		var login: Node = ui.get("_current_scene")
		login.free()
		ui.set("_current_scene",null)
		var page: Control = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
		page.set_script(load("res://tests/support/HeadlessAudioReplayScene.gd"))
		(ui.get("_viewport") as Node).add_child(page)
		ui.set("_current_scene",page)
		ui.set("_current_scene_name","CombatReplay")
		var package: Dictionary = load("res://scripts/combat_replay/CombatReplayLoader.gd").new().load_replay_package(raw.manifest,raw.events,raw.checkpoints)
		page.inject_replay_package(package)
		var controller: Node = page.get("_controller")
		controller.set_process(false)
		controller.set_replay_speed(1.0)
		controller.play()
		controller._process(float(actual.time_ms)/1000.0)
		cue_started_us = Time.get_ticks_usec()
		audio = controller.get("_combat_audio")
		if mode != "main-replay":
			audio.suspend(true)
			audio.begin_forward_frame(float(actual.time_ms),1.0)
			audio.consume_event(actual)
			cue_started_us = Time.get_ticks_usec()
	else:
		shell = Control.new()
		root.add_child(shell)
		ui.set("application_shell",shell)
		audio = load("res://scripts/combat_replay/ReplayCombatAudio.gd").new()
		shell.add_child(audio)
		audio.configure()
		if mode == "plain-player":
			player = AudioStreamPlayer.new()
			shell.add_child(player)
			player.bus = "Master"
			player.stream = audio.get("_clips")["hit"]
			player.play()
			cue_started_us = Time.get_ticks_usec()
		else:
			audio.begin_forward_frame(float(actual.time_ms),1.0)
			audio.consume_event(actual)
			cue_started_us = Time.get_ticks_usec()
	var diagnostics: Dictionary = audio.get_diagnostics()
	for voice: Node in audio.get("_voices"):
		owned_voice_ids.append(voice.get_instance_id())
	receipt = {"mode":mode,"event_seq":actual.seq,"event_tick":actual.tick,"event_type":actual.event_type,
		"audio_driver":AudioServer.call("get_driver_name") if AudioServer.has_method("get_driver_name") else "unavailable",
		"mix_rate":AudioServer.get_mix_rate(),"display_driver":DisplayServer.get_name(),
		"audio_at_close":diagnostics,"ordinary_player_playing":player.playing if player != null else false,
		"actual_http_mutations":int(root.get_node("NetworkManager").get("_next_request_id"))-request_counter,
		"route":"Main/UIManager.request_quit; ordinary ClientShutdown drain; no cue completion wait",
		"owner_path":str(audio.get_path()),"voice_ids":owned_voice_ids}
	if mode == "owned-free":
		audio.free()
		receipt["voice_nodes_freed_before_quit"] = owned_voice_ids.all(func(id: int) -> bool: return not is_instance_id_valid(id))
	if mode == "plain-player":
		audio.free() # Isolate a vanilla AudioStreamPlayer with the identical WAV.
	if mode in ["owned-early-stop","main-early-stop"]:
		audio.suspend()
		receipt["early_stop"] = audio.get_diagnostics()
	if mode == "owned-clear":
		audio.suspend()
		for voice: Node in audio.get("_voices"):
			voice.set("stream",null)
		receipt["early_clear"] = audio.get_diagnostics()
	save()
	print("AUDIO_SHUTDOWN_REPRO ",JSON.stringify(receipt))
	receipt["cue_to_request_us"] = Time.get_ticks_usec()-cue_started_us
	save()
	ui.request_quit()
