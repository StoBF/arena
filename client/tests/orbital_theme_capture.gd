extends SceneTree
## In-engine style specimen: hover/press cells explicitly display the same
## theme resources used by those runtime states; focus and disabled are live.

func _initialize() -> void:
	call_deferred("_capture")


func _capture() -> void:
	var theme: Theme = root.get_node("ThemeController").grid_theme
	var canvas := Control.new()
	canvas.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	canvas.theme = theme
	root.add_child(canvas)
	var bg := ColorRect.new()
	bg.color = Palette.BG_BASE
	bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	canvas.add_child(bg)
	var layout := VBoxContainer.new()
	layout.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	layout.offset_left = 32
	layout.offset_right = -32
	layout.offset_top = 32
	layout.offset_bottom = -32
	layout.add_theme_constant_override("separation", 16)
	canvas.add_child(layout)
	var title := Label.new()
	title.text = "ORBITAL CIRCUIT — BUTTON STATE SPECIMEN"
	title.add_theme_font_size_override("font_size", 24)
	layout.add_child(title)
	var description := Label.new()
	description.text = "Hover and pressed use their actual theme resources; focus and disabled are live controls."
	description.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	layout.add_child(description)
	var grid := GridContainer.new()
	grid.columns = 6
	grid.add_theme_constant_override("h_separation", 12)
	grid.add_theme_constant_override("v_separation", 12)
	layout.add_child(grid)
	for caption: String in ["Variation", "Normal", "Hover", "Pressed", "Focus", "Disabled"]:
		var heading := Label.new()
		heading.text = caption
		heading.custom_minimum_size.x = 180
		heading.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
		grid.add_child(heading)
	var focused: Button
	for entry: Array in [["Primary", "OrbitalPrimaryButton"], ["Secondary", "OrbitalSecondaryButton"], ["Ready", "OrbitalReadyButton"], ["Danger", "OrbitalDangerButton"], ["Icon", "OrbitalIconButton"]]:
		var heading := Label.new()
		heading.text = entry[0]
		grid.add_child(heading)
		var kind: String = entry[1]
		for state: String in ["normal", "hover", "pressed", "focus", "disabled"]:
			if state == "focus" and kind != "OrbitalPrimaryButton":
				assert(theme.has_stylebox("focus", kind))
				var shared_focus := Label.new()
				shared_focus.text = "Shared focus ring"
				shared_focus.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
				grid.add_child(shared_focus)
				continue
			var button := Button.new()
			button.theme_type_variation = kind
			button.text = "◆" if kind == "OrbitalIconButton" else "Action / Дія"
			button.custom_minimum_size = Vector2(160, 48)
			if state in ["hover", "pressed"]:
				assert(theme.has_stylebox(state, kind))
				button.add_theme_stylebox_override("normal", theme.get_stylebox(state, kind))
				button.add_theme_color_override("font_color", theme.get_color("font_" + state + "_color", kind))
			elif state == "disabled":
				button.disabled = true
			elif state == "focus" and kind == "OrbitalPrimaryButton":
				focused = button
			grid.add_child(button)
	for frame in range(3): await process_frame
	focused.grab_focus()
	assert(focused.has_focus())
	var output := "res://../artifacts/orbital-circuit/final/"
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(output))
	for dimensions: Vector2i in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		root.size = dimensions
		for frame in range(4): await process_frame
		await RenderingServer.frame_post_draw
		var path := output + "button-states-%dx%d.png" % [dimensions.x, dimensions.y]
		assert(root.get_texture().get_image().save_png(path) == OK)
		print("CAPTURE ", path)
	canvas.queue_free()
	await process_frame
	quit(0)
