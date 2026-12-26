extends SceneTree
const Library := preload("res://scripts/presentation/HeroCombatAnimationLibrary.gd")
const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var checks := 0
var failures: Array[String] = []

func check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures.append(message)
		push_error(message)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var source := load(Library.PATH) as AnimationLibrary
	var a := Library.create_for_actor()
	var b := Library.create_for_actor()
	check(a != null and b != null, "libraries exist")
	for action in Library.ACTIONS:
		check(a.get_animation(action) != b.get_animation(action), action + " actor isolation")
		check(a.get_animation(action) != source.get_animation(action), action + " cache isolation")
		var before := b.get_animation(action).loop_mode
		a.get_animation(action).loop_mode = Animation.LOOP_PINGPONG
		check(b.get_animation(action).loop_mode == before and source.get_animation(action).loop_mode == before, action + " mutation isolation")
	check(a.get_animation("guard_idle") != a.get_animation("idle"), "fallback actions have independent clips")
	var scene := load("res://scenes/presentation/Hero3D.tscn") as PackedScene
	var hero := scene.instantiate()
	root.add_child(hero)
	var mapper := Mapper.new()
	var player := mapper.find_animation_player(hero)
	check(player.has_animation_library("combat"), "production actor installs library")
	hero.call("advance_replay_animation_to", 0.0)
	for action in ["idle", "move", "basic_jab", "hit_body", "death"]:
		player.play("combat/" + action)
		player.advance(0)
		var animation := player.get_animation("combat/" + action)
		for time: float in [0.0, animation.length * 0.5, animation.length, animation.length * 0.25]:
			player.seek(time, true)
			var expected := fmod(time, animation.length) if animation.loop_mode != Animation.LOOP_NONE else time
			check(is_equal_approx(player.current_animation_position, expected), action + " seek position")
		player.seek(animation.length * 0.25, true)
		hero.set("_replay_animation_time_ms", 100.0)
		var paused_position := player.current_animation_position
		for frame in range(3):
			await process_frame
			hero.call("advance_replay_animation_to", 100.0)
		check(is_equal_approx(player.current_animation_position, paused_position), action + " replay pause")
	hero.free()
	print("[HeroCombatLibraryIsolation] checks=%d failures=%s" % [checks, failures])
	quit(0 if failures.is_empty() else 1)
