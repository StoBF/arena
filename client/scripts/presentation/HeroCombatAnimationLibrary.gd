extends RefCounted
## Generated animation data only. Each actor owns mutable playback clips.
const PATH := "res://animations/hero_combat_v1.res"
const ACTIONS: Array[String] = [
	"guard_idle", "block_light", "block_heavy", "perfect_block", "guard_break",
	"idle", "move", "basic_attack", "basic_jab", "basic_cross", "basic_hook",
	"basic_heavy", "basic_tired_light", "counter_punch", "skill_cast_start",
	"skill_cast_loop", "skill_cast_release", "projectile_throw", "hit_light",
	"hit_medium", "hit_heavy", "hit_knockback", "hit_body", "hit_head", "knockback",
	"stun_idle", "death", "stand_up", "knockdown_front", "knockdown_back", "get_up",
]
static var _source: AnimationLibrary

static func create_for_actor() -> AnimationLibrary:
	if _source == null:
		_source = load(PATH) as AnimationLibrary
	if _source == null or _source.get_animation_list().size() != ACTIONS.size():
		push_error("[HeroCombatAnimationLibrary] Missing or incomplete generated library. Run client/tools/build_hero_combat_library.gd.")
		return null
	var library := AnimationLibrary.new()
	for action in ACTIONS:
		if not _source.has_animation(action):
			push_error("[HeroCombatAnimationLibrary] Missing action: " + action)
			return null
		library.add_animation(action, _source.get_animation(action).duplicate(true) as Animation)
	return library
