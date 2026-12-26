extends SceneTree
## Observe actual AnimationMixer applications on the real loaded hero skeleton.
var _applications := 0
var failures: Array[String] = []

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, message: String) -> void:
	if not ok:
		failures.append(message)
		push_error(message)

func _on_applied() -> void:
	_applications += 1

func _run() -> void:
	var hero = load("res://scenes/presentation/Hero3D.tscn").instantiate()
	root.add_child(hero)
	hero.play_action("move", {})
	hero.advance_replay_animation_to(100.0)
	var player: AnimationPlayer = hero._mapper.find_animation_player(hero._model_instance)
	check(player != null and player.has_signal("mixer_applied"), "real model exposes AnimationMixer application signal")
	if not failures.is_empty():
		quit(1)
		return
	player.mixer_applied.connect(_on_applied)
	var started := Time.get_ticks_usec()
	for event_index in range(600):
		hero.advance_replay_animation_to(100.0)
	var result := {"same_clock_calls": 600, "mixer_applications": _applications,
		"elapsed_us": Time.get_ticks_usec() - started,
		"audit_only": OS.get_environment("REPLAY_ANIMATION_AUDIT_ONLY") == "1"}
	if not result.audit_only:
		check(_applications == 0, "unchanged battle clock and animation do not reapply the skeleton")
		hero.play_action("basic_jab", {"event_time_ms": 100.0, "duration_ms": 250.0})
		hero.advance_replay_animation_to(100.0)
		check(_applications > 0 and player.current_animation == "combat/basic_jab", "new action applies its initial pose even at the same clock")
		var applications_after_action := _applications
		hero.advance_replay_animation_to(100.0)
		check(_applications == applications_after_action, "unchanged newly applied action does not reapply")
		hero.advance_replay_animation_to(150.0)
		check(_applications > applications_after_action and player.current_animation_position > 0.0, "clock progression advances the real skeleton")
		hero.advance_replay_animation_to(400.0)
		check(not player.is_playing(), "server animation deadline still trims the clip")
		hero.play_action("move", {})
		hero.advance_replay_animation_to(50.0)
		check(is_equal_approx(hero._replay_animation_time_ms, 50.0), "reverse seek adopts the restored clock")
		var previous_player_id := player.get_instance_id()
		hero._load_model_path(hero.base_model_scene_path, false)
		var replacement: AnimationPlayer = hero._mapper.find_animation_player(hero._model_instance)
		replacement.play("Fighting Idle")
		hero.advance_replay_animation_to(50.0)
		check(replacement.get_instance_id() != previous_player_id and hero._replay_animation_player_ref.get_ref() == replacement, "model replacement invalidates weak player cache even at the same clock")
		check(hero._replay_animation_player_id == replacement.get_instance_id(), "replacement model applies its initial pose")
	result["failures"] = failures
	var file := FileAccess.open(OS.get_environment("REPLAY_ANIMATION_RESULT"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  "))
	file.close()
	print("REPLAY_ANIMATION_CLOCK ", JSON.stringify(result))
	hero.queue_free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
