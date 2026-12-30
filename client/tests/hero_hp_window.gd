extends "res://tests/manual_room_duel.gd"
## One real client, driven by Server/tests/hero_hp_acceptance.py. Adds only what the
## duel driver lacks: open a page in a chosen language, read texts, answer a question.

## The betting panel stands beside the page, not in it.
func find_control(key: String) -> Control:
	var found := super.find_control(key)
	return found if found != null else root.find_child(key, true, false) as Control

func perform(command: Dictionary) -> Dictionary:
	match str(command.do):
		"open":
			load("res://scripts/arena/ArenaText.gd").set_locale(str(command.locale))
			ui.navigate_to("PlayerHub")
			await until(func() -> bool: return scene_is("PlayerHub"))
			ui.navigate_to(str(command.page))
			var opened := await until(func() -> bool: return scene_is(str(command.page)))
			await create_timer(0.5).timeout
			if opened and command.page == "Arena":
				var duel: Button = page().get_node("%OneVsOneBtn")
				if duel.is_visible_in_tree() and not duel.disabled:
					duel.pressed.emit()
			return {"ok": opened}
		"hero":
			var selector := find_control("MedicalHeroSelector") as OptionButton
			for index in selector.item_count if selector else 0:
				if int(selector.get_item_metadata(index)) == int(command.id):
					selector.select(index)
					selector.item_selected.emit(index)
					return {"ok": true}
			return {"ok": false, "why": "no such hero"}
		"texts":
			var out := {"ok": true, "scene": str(ui.get("_current_scene_name"))}
			for key: String in command.names:
				var control := find_control(key)
				if control != null and control.is_visible_in_tree():
					out[key] = {"text": control.get("text"), "disabled": control is BaseButton and control.disabled}
			return out
		"bets":
			var panel := find_control("SpectatorBetting")
			return {"ok": panel != null, "reason": panel._closed.text if panel._closed.is_visible_in_tree() else "", "job": panel._job_id, "disabled": panel._confirm.disabled} if panel else {"ok": false}
		"show":
			var control := find_control(str(command.name))
			var parent := control.get_parent() if control else null
			while parent != null:
				if parent is ScrollContainer:
					parent.ensure_control_visible(control)
				parent = parent.get_parent()
			await process_frame
			return {"ok": control != null}
		"answer":
			for dialog in root.find_children("*", "ConfirmationDialog", true, false):
				if dialog.visible:
					var ok: Button = dialog.get_ok_button()
					var at: Vector2 = Vector2(dialog.position) + ok.get_global_rect().get_center()
					var text: String = dialog.dialog_text
					if command.get("shot"):
						await RenderingServer.frame_post_draw
						root.get_texture().get_image().save_png(folder.path_join(str(command.shot)))
					await pointer(at, false)
					await button(at, true)
					await button(at, false)
					return {"ok": not dialog.visible, "text": text, "why": "the button did not take the click"}
			return {"ok": false, "why": "no question"}
	return await super.perform(command)
