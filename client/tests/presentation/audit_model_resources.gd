extends SceneTree

const MODEL_PATHS: Array[String] = [
    "res://3d_models/Character/Dush_RM_Skill/exported-model.glb",
    "res://3d_models/Character/Fightr_right_jab/exported-model (1).glb",
    "res://3d_models/Character/Fight_idle/exported-model (1).glb",
    "res://3d_models/Character/Fight_left_jab/exported-model.glb",
    "res://3d_models/Character/Hitt_Chast/exported-model.glb",
    "res://3d_models/Character/Hit_Head/exported-model .glb",
    "res://3d_models/Character/Hit_Knockback/exported-model.glb",
    "res://3d_models/Character/Hit_Knockback_RM/exported-model.glb",
    "res://3d_models/Character/Idle_breake/exported-model.glb",
    "res://3d_models/Character/Idle_fwd_Loop/exported-model.glb",
    "res://3d_models/Character/idle_stun_loop/exported-model.glb",
    "res://3d_models/Character/Melee_Hook/exported-model (1).glb",
    "res://3d_models/Character/OverhandThrow/exported-model.glb",
    "res://3d_models/Character/PowerUP/exported-model.glb",
    "res://3d_models/Character/Punch_Cross/exported-model.glb",
    "res://3d_models/Character/Punch_Jab/exported-model.glb",
    "res://3d_models/Character/Skill_1/exported-model.glb",
    "res://3d_models/Character/Speel_simple_enter/exported-model.glb",
    "res://3d_models/Character/Speel_simple_exit/exported-model.glb",
    "res://3d_models/Character/Spell Simple Idle Loop/exported-model.glb",
    "res://3d_models/Character/Spell Simple Shoot_fierboll/exported-model.glb",
    "res://3d_models/Character/Stand/Character_Entry.fbx",
    "res://3d_models/Character/Stand/exported-model.glb",
    "res://3d_models/Character/Stand/Idle.fbx",
    "res://3d_models/Character/StandUP/exported-model.glb",
    "res://3d_models/Character/Throw_fierboll/exported-model.glb",
    "res://3d_models/Character/Use_skill_controll/exported-model.glb",
]

func _initialize() -> void:
    call_deferred("_run")

func _run() -> void:
    for path in MODEL_PATHS:
        var packed: PackedScene = load(path) as PackedScene
        if packed == null:
            print("MODEL|%s|MISSING" % path)
            continue
        var instance: Node = packed.instantiate()
        get_root().add_child(instance)
        var player: AnimationPlayer = _find_player(instance)
        var bounds: AABB = _bounds(instance)
        var names: Array[String] = []
        var animation_rows: Array[String] = []
        if player != null:
            for name: String in player.get_animation_list():
                names.append(name)
                var animation := player.get_animation(StringName(name))
                animation_rows.append("%s:%.3f:loop=%d" % [name, animation.length if animation != null else -1.0, animation.loop_mode if animation != null else -1])
        print("MODEL|%s|height=%.4f|min_y=%.4f|max_y=%.4f|size=%s|animations=%s" % [path, bounds.size.y, bounds.position.y, bounds.end.y, str(bounds.size), JSON.stringify(animation_rows)])
        instance.free()
    quit(0)

func _find_player(root: Node) -> AnimationPlayer:
    if root is AnimationPlayer:
        return root as AnimationPlayer
    for child: Node in root.get_children():
        var found: AnimationPlayer = _find_player(child)
        if found != null:
            return found
    return null

func _bounds(root: Node) -> AABB:
    var result := AABB()
    var has_bounds := false
    var nodes: Array[Node] = [root]
    while not nodes.is_empty():
        var node: Node = nodes.pop_back()
        if node is MeshInstance3D:
            var mesh_node := node as MeshInstance3D
            if mesh_node.mesh != null:
                var local := mesh_node.get_aabb()
                var corners := [local.position, local.position + Vector3(local.size.x, 0, 0), local.position + Vector3(0, local.size.y, 0), local.position + Vector3(0, 0, local.size.z), local.end, local.position + Vector3(local.size.x, local.size.y, 0), local.position + Vector3(local.size.x, 0, local.size.z), local.position + Vector3(0, local.size.y, local.size.z)]
                for corner: Vector3 in corners:
                    var point := (mesh_node.global_transform * Transform3D(Basis.IDENTITY, corner)).origin
                    if not has_bounds:
                        result = AABB(point, Vector3.ZERO)
                        has_bounds = true
                    else:
                        result = result.expand(point)
        for child: Node in node.get_children():
            nodes.append(child)
    return result
