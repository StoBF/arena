extends SceneTree

# The presentation camera must retain the pose chosen by replay framing across
# actual engine physics steps. An immediate-only assertion misses SpringArm3D
# overwriting its direct Camera3D child after the script has returned.
const ArenaScene := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const POSITION_EPSILON := 0.001
const BASIS_EPSILON := 0.0001

var _checks := 0
var _failures: Array[String] = []


func _initialize() -> void:
    call_deferred("_run")


func _run() -> void:
    var arena: Node3D = ArenaScene.instantiate()
    root.add_child(arena)
    await process_frame
    var camera: Camera3D = arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D")
    var original_id := camera.get_instance_id()
    var bounds: Array = [
        AABB(Vector3(-3.0, 0.0, -1.0), Vector3(1.0, 2.0, 1.0)),
        AABB(Vector3(2.0, 0.0, 1.0), Vector3(1.0, 2.0, 1.0)),
    ]
    arena.call("frame_combatants", bounds, true, {
        "focus": {"mode": "TACTICAL_OVERVIEW", "focus_ids": ["a", "b"]},
        "bounds": bounds,
    })
    await _assert_stable_after_physics(camera, "overview framing")

    # These are the same presentation entry points invoked as authoritative
    # events update the bounds; they must not compete with a physics writer.
    for event_index in range(3):
        var moved_bounds: Array = [
            AABB(Vector3(-2.0 + event_index * 0.2, 0.0, -1.0), Vector3(1.0, 2.0, 1.0)),
            AABB(Vector3(1.0, 0.0, 1.0 - event_index * 0.1), Vector3(1.0, 2.0, 1.0)),
        ]
        arena.call("frame_combatants", moved_bounds, false, {
            "focus": {"mode": "ACTION_FOCUS", "focus_ids": ["a", "b"]},
            "bounds": moved_bounds,
        })
        await _assert_stable_after_physics(camera, "event framing %d" % event_index)

    var before_zoom := camera.global_transform
    arena.call("zoom_camera", -1.5)
    _check(camera.global_position.distance_to(before_zoom.origin) > POSITION_EPSILON, "zoom changes camera pose")
    await _assert_stable_after_physics(camera, "zoom")

    var before_pan := camera.global_transform
    var pan_key := InputEventKey.new()
    pan_key.keycode = KEY_W
    pan_key.pressed = true
    _check(bool(arena.call("handle_replay_camera_input", pan_key, true)), "pan input remains handled")
    _check(camera.global_position.distance_to(before_pan.origin) > POSITION_EPSILON, "pan changes camera pose")
    await _assert_stable_after_physics(camera, "pan")

    var before_focus := camera.global_transform
    arena.call("set_camera_focus_position", Vector3(5.0, 0.0, -4.0))
    _check(camera.global_position.distance_to(before_focus.origin) > POSITION_EPSILON, "follow focus changes camera pose")
    await _assert_stable_after_physics(camera, "follow focus")

    arena.call("reset_camera")
    await _assert_stable_after_physics(camera, "reset")
    _check(camera.get_instance_id() == original_id, "camera instance survives framing and controls")
    _check(is_equal_approx(camera.fov, float(arena.get("presentation_fov_deg"))), "presentation FOV remains authoritative")
    _check(camera.projection == Camera3D.PROJECTION_PERSPECTIVE, "perspective projection is preserved")

    # SpringArm3D reenables its internal callback whenever it enters the tree.
    # Reusing a paused arena must retain ownership even though _ready() does
    # not run again on this same instance.
    var pose_before_reentry := camera.global_transform
    root.remove_child(arena)
    root.add_child(arena)
    _check(camera.global_position.distance_to(pose_before_reentry.origin) <= POSITION_EPSILON,
        "same-instance tree reentry retains the paused camera pose")
    await _assert_stable_after_physics(camera, "same-instance tree reentry")
    arena.queue_free()
    await process_frame

    await _assert_collision_mode_preserved()

    print("[ReplayCameraTemporalStability] checks=%d failures=%d" % [_checks, _failures.size()])
    for failure: String in _failures:
        push_error("[ReplayCameraTemporalStability] " + failure)
    quit(0 if _failures.is_empty() else 1)


func _assert_stable_after_physics(camera: Camera3D, label: String) -> void:
    var expected := camera.global_transform
    var expected_id := camera.get_instance_id()
    var expected_fov := camera.fov
    var expected_projection := camera.projection
    for step in range(3):
        # physics_frame precedes node callbacks; process_frame resumes after
        # their internal physics work, so we inspect the final engine pose.
        var before_physics := Engine.get_physics_frames()
        await physics_frame
        await process_frame
        _check(Engine.get_physics_frames() > before_physics, "%s crosses actual physics step %d" % [label, step])
        _check(camera.global_position.distance_to(expected.origin) <= POSITION_EPSILON,
            "%s retains position after physics %d: expected=%s actual=%s" % [label, step, expected.origin, camera.global_position])
        _check(_basis_delta(camera.global_basis, expected.basis) <= BASIS_EPSILON,
            "%s retains orientation after physics %d" % [label, step])
        _check(camera.get_instance_id() == expected_id and is_equal_approx(camera.fov, expected_fov) and camera.projection == expected_projection,
            "%s retains camera identity and lens after physics %d" % [label, step])


func _assert_collision_mode_preserved() -> void:
    # A separate authored instance starts in the supported collision-enabled
    # mode. It must still let SpringArm3D run and react to a real physics body.
    var arena: Node3D = ArenaScene.instantiate()
    arena.set("presentation_disable_spring_arm_collision", false)
    root.add_child(arena)
    await process_frame
    var arm: SpringArm3D = arena.get_node("CameraRig/Pivot/SpringArm3D")
    var camera: Camera3D = arm.get_node("Camera3D")
    _check(arm.is_physics_processing_internal(), "collision-enabled arm retains internal physics")
    _check(arm.collision_mask != 0, "collision-enabled arm retains its authored mask")

    var blocker := StaticBody3D.new()
    blocker.collision_layer = 1
    blocker.collision_mask = 0
    var collider := CollisionShape3D.new()
    var box := BoxShape3D.new()
    box.size = Vector3(4.0, 4.0, 4.0)
    collider.shape = box
    blocker.add_child(collider)
    root.add_child(blocker)
    blocker.global_position = arm.global_position + arm.global_basis.z.normalized() * arm.spring_length * 0.5
    for step in range(3):
        await physics_frame
        await process_frame
    _check(arm.get_hit_length() > 0.0 and arm.get_hit_length() < arm.spring_length * 0.8,
        "collision-enabled arm still retracts against a real blocker: hit=%s length=%s" % [arm.get_hit_length(), arm.spring_length])
    var expected := arm.global_position + arm.global_basis.z.normalized() * arm.get_hit_length()
    _check(camera.global_position.distance_to(expected) <= POSITION_EPSILON,
        "collision-enabled camera remains positioned by its arm")
    blocker.queue_free()
    arena.queue_free()
    await process_frame


func _basis_delta(left: Basis, right: Basis) -> float:
    return maxf(left.x.distance_to(right.x), maxf(left.y.distance_to(right.y), left.z.distance_to(right.z)))


func _check(condition: bool, message: String) -> void:
    _checks += 1
    if not condition:
        _failures.append(message)
