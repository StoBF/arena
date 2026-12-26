extends RefCounted

const TimingPolicy := preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")

const _ACTION_SCENE_CANDIDATES := {
	"hit_light": ["res://3d_models/Character/Hitt_Chast/exported-model.glb"],
	"hit_medium": ["res://3d_models/Character/Hit_Head/exported-model .glb"],
	"hit_heavy": ["res://3d_models/Character/Hit_Knockback/exported-model.glb"],
	"knockdown_front": ["res://3d_models/Character/Hit_Knockback/exported-model.glb"],
	"knockdown_back": ["res://3d_models/Character/Hit_Knockback/exported-model.glb"],
	"get_up": ["res://3d_models/Character/StandUP/exported-model.glb"],
	"hit_knockback": ["res://3d_models/Character/Hit_Knockback/exported-model.glb"],
	"idle": [
		"res://3d_models/Character/Fight_idle/exported-model (1).glb",
		"res://3d_models/Character/Stand/Idle.fbx",
		"res://3d_models/Character/Stand/Character_Entry.fbx",
	],
	"move": [
		"res://3d_models/Character/Idle_fwd_Loop/exported-model.glb",
		"res://3d_models/Character/Dush_RM_Skill/exported-model.glb",
	],
	"basic_attack": [
		"res://3d_models/Character/Punch_Jab/exported-model.glb",
		"res://3d_models/Character/Punch_Cross/exported-model.glb",
		"res://3d_models/Character/Fight_left_jab/exported-model.glb",
		"res://3d_models/Character/Fightr_right_jab/exported-model (1).glb",
		"res://3d_models/Character/Melee_Hook/exported-model (1).glb",
	],
	"basic_jab": [
		"res://3d_models/Character/Punch_Jab/exported-model.glb",
		"res://3d_models/Character/Fight_left_jab/exported-model.glb",
	],
	"basic_cross": [
		"res://3d_models/Character/Punch_Cross/exported-model.glb",
		"res://3d_models/Character/Fightr_right_jab/exported-model (1).glb",
	],
	"basic_hook": [
		"res://3d_models/Character/Melee_Hook/exported-model (1).glb",
		"res://3d_models/Character/Punch_Cross/exported-model.glb",
	],
	"basic_heavy": [
		"res://3d_models/Character/OverhandThrow/exported-model.glb",
		"res://3d_models/Character/Melee_Hook/exported-model (1).glb",
	],
	"basic_tired_light": [
		"res://3d_models/Character/Punch_Jab/exported-model.glb",
		"res://3d_models/Character/Fight_left_jab/exported-model.glb",
	],
	"counter_punch": [
		"res://3d_models/Character/Punch_Cross/exported-model.glb",
		"res://3d_models/Character/Fightr_right_jab/exported-model (1).glb",
		"res://3d_models/Character/Melee_Hook/exported-model (1).glb",
	],
	"heavy_attack": [
		"res://3d_models/Character/Melee_Hook/exported-model (1).glb",
		"res://3d_models/Character/OverhandThrow/exported-model.glb",
		"res://3d_models/Character/Punch_Cross/exported-model.glb",
	],
	"skill_cast_start": [
		"res://3d_models/Character/Speel_simple_enter/exported-model.glb",
		"res://3d_models/Character/PowerUP/exported-model.glb",
	],
	"skill_cast_loop": [
		"res://3d_models/Character/Spell Simple Idle Loop/exported-model.glb",
		"res://3d_models/Character/PowerUP/exported-model.glb",
	],
	"skill_cast_release": [
		"res://3d_models/Character/Spell Simple Shoot_fierboll/exported-model.glb",
		"res://3d_models/Character/Throw_fierboll/exported-model.glb",
		"res://3d_models/Character/Use_skill_controll/exported-model.glb",
		"res://3d_models/Character/Skill_1/exported-model.glb",
	],
	"projectile_throw": [
		"res://3d_models/Character/Spell Simple Shoot_fierboll/exported-model.glb",
		"res://3d_models/Character/Throw_fierboll/exported-model.glb",
		"res://3d_models/Character/OverhandThrow/exported-model.glb",
	],
	"hit_body": [
		"res://3d_models/Character/Hitt_Chast/exported-model.glb",
		"res://3d_models/Character/Hit_Knockback/exported-model.glb",
	],
	"hit_head": [
		"res://3d_models/Character/Hit_Head/exported-model .glb",
		"res://3d_models/Character/Hitt_Chast/exported-model.glb",
	],
	"knockback": [
		"res://3d_models/Character/Hit_Knockback/exported-model.glb",
		"res://3d_models/Character/Hit_Knockback_RM/exported-model.glb",
	],
	"stun_idle": [
		"res://3d_models/Character/idle_stun_loop/exported-model.glb",
		"res://3d_models/Character/Fight_idle/exported-model (1).glb",
	],
	"death": [
		"res://3d_models/Character/Hit_Knockback_RM/exported-model.glb",
		"res://3d_models/Character/Hit_Knockback/exported-model.glb",
	],
	"dodge": [
		"res://3d_models/Character/Dush_RM_Skill/exported-model.glb",
		"res://3d_models/Character/Idle_fwd_Loop/exported-model.glb",
	],
	"stand_up": [
		"res://3d_models/Character/StandUP/exported-model.glb",
		"res://3d_models/Character/Stand/Character_Entry.fbx",
	],
}

const _FALLBACK_ACTION := {
	"hit_arm": "hit_body",
	"hit_leg": "hit_body",
	"parry_start": "idle",
	"parry_success": "hit_body",
	"parry_failed": "hit_head",
	"parry_deflected": "hit_body",
	"guard_idle": "idle",
	"block_light": "hit_body",
	"block_heavy": "hit_head",
	"perfect_block": "hit_body",
	"guard_break": "hit_head",
	"hit_light": "hit_body",
	"hit_medium": "hit_head",
	"hit_heavy": "knockback",
	"hit_knockback": "knockback",
	"knockdown_front": "knockback",
	"knockdown_back": "knockback",
	"get_up": "stand_up",
	"skill_cast_loop": "idle",
	"skill_cast_release": "basic_attack",
	"projectile_throw": "skill_cast_release",
	"basic_jab": "basic_attack",
	"basic_cross": "basic_attack",
	"basic_hook": "basic_attack",
	"basic_heavy": "heavy_attack",
	"basic_tired_light": "basic_attack",
	"counter_punch": "basic_cross",
	"heavy_attack": "basic_attack",
	"hit_body": "idle",
	"hit_head": "hit_body",
	"knockback": "hit_body",
	"dodge": "move",
	"stun_idle": "idle",
	"death": "knockback",
	"stand_up": "idle",
}

var _missing_scene_warnings: Dictionary = {}
var _missing_animation_warnings: Dictionary = {}
var _played_animation_logs: Dictionary = {}
var _scene_path_cache: Dictionary = {}


func scene_path_for_action(logical_action: String) -> String:
	var action_key: String = canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"
	if _scene_path_cache.has(action_key):
		return str(_scene_path_cache[action_key])

	var candidates_variant: Variant = _ACTION_SCENE_CANDIDATES.get(action_key, [])
	var candidates: Array = candidates_variant if candidates_variant is Array else []
	for candidate_variant: Variant in candidates:
		var candidate: String = str(candidate_variant)
		if ResourceLoader.exists(candidate):
			_scene_path_cache[action_key] = candidate
			return candidate

	var fallback_action: String = str(_FALLBACK_ACTION.get(action_key, "idle"))
	if fallback_action != action_key:
		var fallback_path: String = scene_path_for_action(fallback_action)
		if fallback_path != "":
			_scene_path_cache[action_key] = fallback_path
			return fallback_path

	_warn_missing_scene_once(action_key)
	_scene_path_cache[action_key] = ""
	return ""


func find_animation_player(root: Node) -> AnimationPlayer:
	if root is AnimationPlayer:
		return root as AnimationPlayer
	for child: Node in root.get_children():
		var child_node: Node = child as Node
		if child_node == null:
			continue
		var found: AnimationPlayer = find_animation_player(child_node)
		if found != null:
			return found
	return null


func play_best_animation(root: Node, logical_action: String, desired_duration_ms: float = 0.0) -> void:
	var action_key: String = canonical_action(logical_action)
	var player: AnimationPlayer = find_animation_player(root)
	if player == null:
		_warn_missing_animation_once(action_key, "AnimationPlayer")
		return

	var animation_list: PackedStringArray = player.get_animation_list()
	if animation_list.is_empty():
		_warn_missing_animation_once(action_key, "empty")
		return

	var selected_name: StringName = _select_animation_name(animation_list, action_key, false)
	if selected_name == StringName(""):
		_warn_missing_animation_once(action_key, "name")
		if action_key != "idle":
			selected_name = _select_animation_name(animation_list, "idle", false)
		if selected_name == StringName("") and not animation_list.is_empty():
			selected_name = StringName(animation_list[0])
		if selected_name == StringName(""):
			return

	var animation: Animation = player.get_animation(selected_name)
	if animation != null:
		animation.loop_mode = Animation.LOOP_LINEAR if action_loops(action_key) else Animation.LOOP_NONE
	# Repeated MOVE/STOP and duplicate replay events must not restart an
	# animation that is already playing.  A finished one-shot is restarted only
	# when a new authoritative action reaches this boundary.
	if player.is_playing() and player.current_animation == selected_name:
		return
	player.speed_scale = _playback_speed_for_duration(player, selected_name, desired_duration_ms)
	player.play(selected_name)
	_log_play_once(action_key, player, selected_name)


func selected_animation_name(player: AnimationPlayer, logical_action: String) -> StringName:
	if player == null:
		return StringName("")
	var animation_list: PackedStringArray = player.get_animation_list()
	if animation_list.is_empty():
		return StringName("")
	return _select_animation_name(animation_list, canonical_action(logical_action))


func canonical_action(logical_action: String) -> String:
	var action_key: String = logical_action.strip_edges().to_lower()
	match action_key:
		"run", "walk":
			return "move"
		"engage", "chase", "pressure":
			return "move"
		"retreat", "kite", "backpedal", "hold_range", "reposition":
			return "move"
		"attack":
			return "basic_attack"
		"jab", "basic_jab":
			return "basic_jab"
		"cross", "basic_cross":
			return "basic_cross"
		"hook", "basic_hook":
			return "basic_hook"
		"basic_heavy":
			return "basic_heavy"
		"tired_light", "basic_tired_light":
			return "basic_tired_light"
		"counter", "counter_attack", "counter_punch":
			return "counter_punch"
		"crit", "critical", "heavy":
			return "heavy_attack"
		"cast":
			return "skill_cast_start"
		"cast_start":
			return "skill_cast_start"
		"cast_release":
			return "skill_cast_release"
		"projectile_cast":
			return "projectile_throw"
		"fireball", "fireball_shoot", "shoot":
			return "projectile_throw"
		"skill", "skill_attack", "control_skill", "skill_control":
			return "skill_cast_release"
		"hit":
			return "hit_body"
		"hit_react":
			return "hit_body"
		"stun":
			return "stun_idle"
		_:
			return action_key


func action_loops(logical_action: String) -> bool:
	var action_key := canonical_action(logical_action)
	return action_key in ["idle", "move", "skill_cast_loop", "stun_idle", "guard_idle"]


func action_is_terminal(logical_action: String) -> bool:
	return canonical_action(logical_action) == "death"


func action_policy(logical_action: String) -> Dictionary:
	var action_key := canonical_action(logical_action)
	return {
		"semantic": action_key,
		"loop": action_loops(action_key),
		"interruptible": not action_is_terminal(action_key),
		"priority": 100 if action_is_terminal(action_key) else (50 if not action_loops(action_key) else 10),
		"return_state": "terminal" if action_is_terminal(action_key) else ("locomotion" if not action_loops(action_key) else action_key),
		"fallback": str(_FALLBACK_ACTION.get(action_key, "idle")),
	}


func _select_animation_name(
	animation_list: PackedStringArray,
	logical_action: String,
	allow_first_fallback: bool = true,
) -> StringName:
	var action_key: String = logical_action.strip_edges().to_lower()
	var normalized_action: String = _normalize_animation_name(action_key)
	for animation_name: String in animation_list:
		var normalized_name: String = _normalize_animation_name(animation_name)
		if normalized_name == normalized_action or normalized_name.ends_with(normalized_action):
			return StringName(animation_name)

	var token_candidates: Array[String] = _tokens_for_action(action_key)
	for animation_name: String in animation_list:
		var normalized_name: String = _normalize_animation_name(animation_name)
		for token: String in token_candidates:
			if normalized_name.contains(token):
				return StringName(animation_name)
	if allow_first_fallback and not animation_list.is_empty():
		return StringName(animation_list[0])
	return StringName("")


func _tokens_for_action(action_key: String) -> Array[String]:
	match action_key:
		"move", "run":
			return ["move", "fwd", "walk", "run", "loop"]
		"basic_attack":
			return ["basicattack", "punch", "jab", "hook", "attack"]
		"basic_jab":
			return ["punchjab", "leftjab", "jab", "punch"]
		"basic_cross":
			return ["punchcross", "rightjab", "cross", "jab"]
		"basic_hook":
			return ["meleehook", "hook", "punch"]
		"basic_heavy":
			return ["overhandthrow", "meleehook", "hook", "heavy"]
		"basic_tired_light":
			return ["punchjab", "leftjab", "jab", "punch"]
		"counter_punch":
			return ["punchcross", "rightjab", "hook", "punch"]
		"heavy_attack":
			return ["heavyattack", "hook", "overhand", "cross", "attack"]
		"skill_cast_start":
			return ["skillcaststart", "enter", "power", "cast"]
		"skill_cast_loop":
			return ["skillcastloop", "idle", "loop", "spell"]
		"skill_cast_release", "projectile_throw":
			return ["skillcastrelease", "projectilethrow", "shoot", "throw", "skill", "fire"]
		"hit_arm", "hit_leg":
			return ["hitbody", "chast", "body"]
		"hit_body":
			return ["hitbody", "hit", "chast", "body"]
		"hit_head":
			return ["hithead", "head", "hit"]
		"knockback", "death", "knockdown_front", "knockdown_back":
			return ["knockback", "hit"]
		"stun_idle":
			return ["stunidle", "stun", "idle", "loop"]
		"dodge":
			return ["dodge", "dash", "dush", "move", "fwd"]
		"stand_up", "get_up":
			return ["standup", "stand"]
		_:
			return ["idle", "stand"]


func _playback_speed_for_duration(
	player: AnimationPlayer,
	animation_name: StringName,
	desired_duration_ms: float,
) -> float:
	if desired_duration_ms <= 0.0:
		return 1.0
	if not player.has_animation(animation_name):
		return 1.0
	var animation: Animation = player.get_animation(animation_name)
	if animation == null:
		return 1.0
	var source_duration_ms: float = max(1.0, float(animation.length) * 1000.0)
	return float(TimingPolicy.timing(source_duration_ms, desired_duration_ms)["speed"])


func _normalize_animation_name(value: String) -> String:
	return value.to_lower().replace(" ", "").replace("_", "").replace("-", "").replace("/", "")


func _warn_missing_scene_once(action_key: String) -> void:
	if _missing_scene_warnings.has(action_key):
		return
	_missing_scene_warnings[action_key] = true
	push_warning("[CombatAnimationMapper] No model scene found for action '%s'; using capsule fallback." % action_key)


func _warn_missing_animation_once(logical_action: String, reason: String) -> void:
	var key: String = "%s:%s" % [logical_action, reason]
	if _missing_animation_warnings.has(key):
		return
	_missing_animation_warnings[key] = true
	push_warning("[CombatAnimationMapper] No playable animation for action '%s' (%s)." % [logical_action, reason])


func _log_play_once(action_key: String, player: AnimationPlayer, animation_name: StringName) -> void:
	var key: String = "%s:%s:%s" % [action_key, str(player.get_path()), str(animation_name)]
	if _played_animation_logs.has(key):
		return
	_played_animation_logs[key] = true
	print("[CombatAnimationMapper] play action=%s animation=%s player=%s speed=%.2f" % [
		action_key,
		str(animation_name),
		str(player.get_path()),
		float(player.speed_scale),
	])
