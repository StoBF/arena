extends SceneTree
## Regression for the actual navigation installer and the embedded view states.

func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var nav := root.get_node("UIManager")
	var scene := Control.new()
	root.add_child(scene)
	var old := ColorRect.new()
	old.name = "BG"
	scene.add_child(old)
	var begin := Time.get_ticks_usec()
	nav._install_orbital_backdrop(scene, "Arena")
	var backdrop := scene.get_node("OrbitalBackdrop")
	assert(not old.visible)
	assert(scene.get_child(0) == backdrop)
	assert(backdrop.mouse_filter == Control.MOUSE_FILTER_IGNORE)
	var picture := backdrop.get_child(1) as TextureRect
	assert(picture != null and picture.texture != null)
	var ids := ["Login", "Register", "PlayerHub", "Hero", "HeroDetail", "Generate", "DeletedHeroes", "Arena", "Raid", "Warehouse", "Forge", "Auction", "Medical"]
	for id in ids:
		backdrop.set_route(id)
		assert(picture.texture != null, "Missing background for " + id)
		assert(picture.texture.get_width() >= 1500)
		for child in backdrop.get_children():
			assert(child.mouse_filter == Control.MOUSE_FILTER_IGNORE)
	backdrop.set_route("Settings")
	assert(picture.texture == null)
	var elapsed_ms := (Time.get_ticks_usec() - begin) / 1000.0
	var replay := Control.new()
	root.add_child(replay)
	nav._install_orbital_backdrop(replay, "CombatReplay")
	assert(replay.get_node_or_null("OrbitalBackdrop") == null)
	var medical: Control = (load("res://scenes/medical/MedicalScene.tscn") as PackedScene).instantiate()
	root.add_child(medical)
	nav._install_orbital_backdrop(medical, "Medical")
	assert(not medical.get_node("MedicalBackground").visible)
	var medical_backdrop: Control = medical.get_node("OrbitalBackdrop")
	assert(medical_backdrop.visible)
	assert((medical_backdrop.get_child(1) as TextureRect).texture != null)
	print("PASS orbital backgrounds: 13 routes/states, static input-transparent layers, replay excluded; switch sequence %.1f ms" % elapsed_ms)
	scene.queue_free()
	replay.queue_free()
	medical.queue_free()
	quit(0)
