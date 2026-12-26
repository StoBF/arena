extends RefCounted

const CombatAnimationMapperScript := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")

var _mapper: CombatAnimationMapperScript = CombatAnimationMapperScript.new()
var _warning_keys: Dictionary = {}


func play_action(root: Node, logical_action: String, timing: Dictionary = {}) -> void:
	if root == null:
		return
	var action_key: String = _mapper.canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"

	var animation_tree: AnimationTree = _find_animation_tree(root)
	if animation_tree != null and animation_tree.active:
		_drive_animation_tree(animation_tree, action_key)
		return

	_mapper.play_best_animation(root, action_key, _desired_duration_ms(timing))
	if bool(timing.get("seek_to_end", false)):
		var player: AnimationPlayer = _mapper.find_animation_player(root)
		if player != null and player.current_animation != "":
			player.seek(player.current_animation_length, true)
			player.pause()


func canonical_action(logical_action: String) -> String:
	return _mapper.canonical_action(logical_action)


func action_policy(logical_action: String) -> Dictionary:
	return _mapper.action_policy(logical_action)


func _find_animation_tree(root: Node) -> AnimationTree:
	if root is AnimationTree:
		return root as AnimationTree
	for child: Node in root.get_children():
		var child_node: Node = child as Node
		if child_node == null:
			continue
		var found: AnimationTree = _find_animation_tree(child_node)
		if found != null:
			return found
	return null


func _drive_animation_tree(animation_tree: AnimationTree, action_key: String) -> void:
	var playback: Variant = animation_tree.get("parameters/playback")
	if playback is Object:
		var playback_object: Object = playback
		if playback_object.has_method("travel"):
			playback_object.call("travel", StringName(action_key))
			return
	_warn_once(
		"animation_tree:%s" % action_key,
		"[HeroAnimationController] Active AnimationTree found, but no state-machine playback is exposed for action '%s'. Not driving AnimationPlayer in parallel." % action_key
	)


func _desired_duration_ms(timing: Dictionary) -> float:
	var direct_keys: Array[String] = [
		"duration_ms",
		"effective_duration_ms",
		"movement_duration_ms",
		"cast_duration_ms",
		"projectile_travel_ms",
	]
	for key: String in direct_keys:
		if timing.has(key):
			var value: float = float(timing.get(key, 0.0))
			if value > 0.0:
				return value

	var tick_duration_ms: float = float(timing.get("tick_duration_ms", 0.0))
	if tick_duration_ms <= 0.0:
		return 0.0

	var tick_keys: Array[String] = [
		"effective_attack_interval_ticks",
		"cast_time_ticks",
		"projectile_travel_ticks",
	]
	for key: String in tick_keys:
		if timing.has(key):
			var tick_count: int = int(timing.get(key, 0))
			if tick_count > 0:
				return float(tick_count) * tick_duration_ms
	return 0.0


func _warn_once(key: String, message: String) -> void:
	if _warning_keys.has(key):
		return
	_warning_keys[key] = true
	push_warning(message)


func duration_ms(timing: Dictionary) -> float:
	return _desired_duration_ms(timing)
