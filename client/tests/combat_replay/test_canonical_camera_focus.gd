extends SceneTree
## Actual engine camera projection during bounded canonical auto-camera turns.
## The auto-goal is a deterministic focus-director fixture; no mouse is claimed.
var _failures: Array[String] = []
var _results: Array[Dictionary] = []

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	for case: Dictionary in [
		{"arena":"relay_station_v1","turn":90.0,"focus":Vector3.ZERO},
		{"arena":"relay_station_v1","turn":180.0,"focus":Vector3.ZERO},
		{"arena":"signal_ring_v1","turn":180.0,"focus":Vector3(6,0,3)},
		{"arena":"vault_warden_lair_v1","turn":180.0,"focus":Vector3.ZERO},
		{"arena":"relay_station_v1","turn":180.0,"focus":Vector3.ZERO,"reverse":true,"moving":true,"pause":true},
		{"arena":"relay_station_v1","turn":180.0,"focus":Vector3.ZERO,"pole":true,"height":0.0},
	]:
		await _turn(case)
	var output := OS.get_environment("CAMERA_FOCUS_TEST_OUTPUT")
	if not output.is_empty():
		var file := FileAccess.open(output,FileAccess.WRITE)
		file.store_string(JSON.stringify({"cases":_results,"failures":_failures},"  "))
		file.close()
	for failure: String in _failures:
		push_error(failure)
	print("[CanonicalCameraFocus] cases=%d failures=%d" % [_results.size(),_failures.size()])
	quit(0 if _failures.is_empty() else 1)

func _turn(case: Dictionary) -> void:
	var viewport := SubViewport.new()
	viewport.size=Vector2i(1116,896)
	viewport.own_world_3d=true
	root.add_child(viewport)
	var arena: Node3D=load("res://scenes/combat/arenas/%s.tscn" % str(case.arena)).instantiate()
	viewport.add_child(arena)
	await process_frame
	arena.set_camera_current(true)
	arena.fit_camera_to_arena_bounds()
	var camera: Camera3D=arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D")
	var initial_angle: float=arena.camera_angle
	if case.get("pole",false):
		camera.global_transform=Transform3D(Basis.IDENTITY,Vector3(0,12,0)).looking_at(Vector3.ZERO,Vector3.FORWARD)
	arena.set_camera_playback_active(true)
	arena._camera_auto_goal={"angle":arena.camera_angle+float(case.turn),"distance":arena.camera_distance,
		"height":case.get("height",arena.camera_height),"focus":case.focus}
	var previous:=camera.global_transform
	var max_projection_error:=0.0
	var max_translation:=0.0
	var max_rotation:=0.0
	var behind:=false
	var focus_inside:=true
	var min_height:=INF
	var finite:=true
	var paused:=false
	var pause_transform:=Transform3D.IDENTITY
	var pause_stable:=true
	for frame in range(150):
		if case.get("moving",false):
			arena._camera_auto_goal["focus"]=Vector3(sin(frame*0.025)*4.0,0,cos(frame*0.025)*3.0)
		if case.get("reverse",false) and frame==50:
			arena._camera_auto_goal["angle"]=initial_angle+45.0
		if case.get("pause",false) and frame==70:
			arena.set_camera_playback_active(false)
			pause_transform=camera.global_transform
			paused=true
		if paused and frame==90:
			arena.set_camera_playback_active(true)
			paused=false
		await process_frame
		var current:=camera.global_transform
		finite=finite and current.origin.is_finite() and current.basis.x.is_finite() and current.basis.y.is_finite() and current.basis.z.is_finite()
		min_height=minf(min_height,current.origin.y)
		if paused:
			pause_stable=pause_stable and current.is_equal_approx(pause_transform)
		max_translation=maxf(max_translation,previous.origin.distance_to(current.origin))
		max_rotation=maxf(max_rotation,rad_to_deg(previous.basis.get_rotation_quaternion().angle_to(current.basis.get_rotation_quaternion())))
		var focus: Vector3=arena._camera_focus_position
		var projected:=camera.unproject_position(focus)
		max_projection_error=maxf(max_projection_error,projected.distance_to(Vector2(viewport.size)*0.5))
		focus_inside=focus_inside and Rect2(Vector2(8,8),Vector2(viewport.size)-Vector2(16,16)).has_point(projected)
		behind=behind or camera.is_position_behind(focus)
		previous=current
	var label: String="%s turn %d" % [case.arena,int(case.turn)]
	if not case.get("pole",false) and (behind or max_projection_error>2.0):
		_failures.append("%s loses its actual focus: max error %.3f pixels, behind=%s" % [label,max_projection_error,str(behind)])
	# Directly-overhead recovery may use the angular cap, so it need not remain
	# pixel-centered immediately. It must remain visible with a finite basis.
	if case.get("pole",false) and (behind or not focus_inside):
		_failures.append("%s loses focus while crossing the vertical view: %.3f pixels" % [label,max_projection_error])
	if max_translation>14.0/60.0+0.001:
		_failures.append("%s exceeds bounded camera travel: %.6f m/frame" % [label,max_translation])
	if max_rotation>45.0/60.0+0.02:
		_failures.append("%s exceeds bounded camera rotation: %.6f degrees/frame" % [label,max_rotation])
	if not finite or min_height<6.25-0.001:
		_failures.append("%s has invalid basis or camera height: %.6f" % [label,min_height])
	if not pause_stable:
		_failures.append("%s moved while camera playback was paused" % label)
	_results.append({"case":label,"max_focus_error_pixels":max_projection_error,"focus_behind":behind,
		"focus_inside_viewport":focus_inside,
		"max_translation_m_per_frame":max_translation,"max_rotation_deg_per_frame":max_rotation,
		"moving_focus":case.get("moving",false),"direction_reversal":case.get("reverse",false),
		"pause_stable":pause_stable,"pole_fixture":case.get("pole",false),"finite_basis":finite,"minimum_height_m":min_height})
	arena.set_camera_playback_active(false)
	viewport.queue_free()
	await process_frame
