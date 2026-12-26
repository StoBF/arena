extends SceneTree
## Offline rendered fixtures of the production shell, room, betting and chat.
## No server requests, secrets, combat outputs or player sessions are fabricated.
const Words := preload("res://scripts/arena/ArenaText.gd")

var scene: Control
var shell: Control
var heroes: Array = []
var base: Dictionary
var out := "res://../artifacts/orbital-circuit/final/"
var captures: Array = []

func _initialize() -> void: call_deferred("run")
func run() -> void:
	root.size = Vector2i(1366,768)
	root.get_node("AppState").store_tokens("offline-layout-only", "offline-layout-only")
	root.get_node("NetworkManager")._auth_state = "recovering"
	root.get_node("NetworkManager")._refresh_retry_after = 2147483647
	root.get_node("AppState").set_user({"id":7,"nickname":"Layout fixture","balance":1000})
	for i in range(10):
		heroes.append({"id":10+i,"name":["Олександр Довгий Позивний","Astra","Maksymilian Niezwyciężony","Kira","Ion"][i%5],"owner_id":7 if i<5 else 8,"primary_role":"STRIKER","available_for_gameplay":true,"stats":{"health":120,"stamina":90,"defense":20},"equipment":[{"name":"Pulse alloy vest"}],"skills":[{"name":"Pulse"}]})
	root.get_node("HeroManager")._heroes = heroes.slice(0,5)
	var manager: Node = load("res://tests/test_hub_chat_binding.gd").CounterChat.new()
	root.add_child(manager)
	manager.set("_send_retry_available",false)
	shell = load("res://scenes/Main.tscn").instantiate()
	shell.set_script(load("res://tests/closed_upgrade_shell_probe.gd"))
	shell.chat_manager = manager
	root.add_child(shell)
	scene = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	shell._viewport.add_child(scene)
	root.get_node("UIManager")._install_orbital_backdrop(scene, "Arena")
	root.get_node("UIManager")._current_scene = scene
	shell._conceal_legacy_navigation()
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._mode = "five_v_five"
	scene._selected_room_id = 77
	base = {"id":77,"mode":"five_v_five","status":"planning","team_a_ids":[7],"team_b_ids":[8],"team_a_hero_ids":[10,11,12,13,14],"team_b_hero_ids":[15,16,17,18,19],"team_a_heroes":heroes.slice(0,5),"team_b_heroes":heroes.slice(5,10),"ready_a":[],"ready_b":[8],"planning_ends_at":"2026-11-22T15:00:00"}
	scene._betting_panel._loading = true
	scene._betting_panel._toggle.set_pressed_no_signal(true)
	scene._betting_panel._body.show()
	scene._betting_panel._matches.add_item("#77 / 5 × 5 / QUEUED [layout fixture]")
	scene._betting_panel.apply_quote({"available_balance":"1000","can_bet":false,"disabled_reason":"PARTICIPANT_CANNOT_BET","offers":[{"id":1,"market_type":"pvp_outcome","odds":{"a":"1.80","b":"1.80","draw":"3.00"},"odds_version":"layout_fixture","state":"OPEN","deadline":"2026-11-22T15:00:00+00:00","limits":{"min_stake":1,"max_stake":1000,"account_liability":10000,"market_payout":50000}}]})
	manager.message_received.emit("general",{"id":2,"sender_id":8,"text":"Chat remains available beside the preparation board."})
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(out))
	for dimensions in [Vector2i(1366,768),Vector2i(1920,1080)]:
		root.size = dimensions
		for locale in ["en","uk","pl"]:
			Words.set_locale(locale)
			shell._command_deck._refresh_captions()
			shell._refresh_command_context()
			scene._mode = "five_v_five"
			await capture("shell-full-"+locale,base)
			var empty := base.duplicate(true)
			empty.team_a_hero_ids = []
			empty.team_b_hero_ids = [15]
			await capture("shell-empty-"+locale,empty)
			scene._hero_submit_in_progress = true
			await capture("shell-pending-"+locale,base)
			scene._hero_submit_in_progress = false
			var failed := base.duplicate(true)
			failed.execution_admission_error = "EXECUTION_QUEUE_FULL"
			await capture("shell-error-"+locale,failed)
			scene._room_sync_unconfirmed = true
			await capture("shell-reconnect-"+locale,base)
			scene._room_sync_unconfirmed = false
			var spectator := base.duplicate(true)
			spectator.spectator = true
			root.get_node("AppState").set_user({"id":9,"nickname":"Spectator fixture","balance":1000})
			root.get_node("HeroManager")._heroes = heroes.slice(0,5)
			await capture("shell-spectator-"+locale,spectator)
			root.get_node("AppState").set_user({"id":7,"nickname":"Layout fixture","balance":1000})
			root.get_node("HeroManager")._heroes = heroes.slice(0,5)
			var queued := base.duplicate(true)
			queued.execution = {"state":"QUEUED","queue_position":null,"queue_age_seconds":18,"retry_count":0}
			queued.status = "in_progress"
			await capture("shell-queued-"+locale,queued)
			var duel := base.duplicate(true)
			duel.mode = "one_v_one"
			duel.team_a_hero_ids = [10]
			duel.team_b_hero_ids = [15]
			scene._mode = "one_v_one"
			await capture("shell-duel-"+locale,duel)
			scene._set_state(scene.ArenaState.MATCH_IN_PROGRESS)
			scene._match_check_timer.stop()
			scene._match_status.text = Words.text("arena_execution_running")
			scene._progress_bar.indeterminate = true
			await save_frame("shell-running-"+locale)
			scene._set_state(scene.ArenaState.MODE_SELECTION)
			scene._mode_selection_panel.get_node("ModeButtons").hide()
			scene._mode_selection_panel.get_node("ModeTitle").hide()
			scene._ensure_raid_surface()
			scene._raid_scroll.show()
			var party: Array = []
			for index in [0,1,5,6,7]:
				party.append({"hero_id":heroes[index].id,"user_id":heroes[index].owner_id,"hero":heroes[index],"is_ready":false})
			scene.get_node("OrbitalBackdrop").set_route("Raid")
			scene._render_raid_room_state("ROOM_LOBBY",{"id":"layout-fixture","state":"LOCKED","participants":party,"boss":{"name":"Vault Warden / layout fixture","stats":{"health":229,"stamina":160,"defense":18}}})
			await save_frame("shell-raid-"+locale)
			scene._hide_canonical_raid()
	var manifest := FileAccess.open(out+"room-coverage.json",FileAccess.WRITE)
	manifest.store_string(JSON.stringify(captures,"\t"))
	manifest.close()
	print("[ClosedUpgradeShell] %d rendered fixtures; board/chat rectangles disjoint PASS"%captures.size())
	shell.queue_free()
	await process_frame
	root.get_node("AppState").clear_tokens()
	quit(0)

func capture(label: String, room: Dictionary) -> void:
	scene._current_room = room
	scene._selected_room_id = 77
	scene._sync_selected_roster_from_room(room)
	scene._sync_readiness_from_room(room)
	scene._set_state(scene.ArenaState.ROOM_VIEW)
	scene._localize_arena()
	scene._render_room_view()
	await save_frame(label)

func save_frame(label: String) -> void:
	for frame in range(8): await process_frame
	await RenderingServer.frame_post_draw
	assert(not scene._preparation_board.get_global_rect().intersects(shell._chat_dock.get_global_rect()))
	assert(scene._preparation_board.get_global_rect().end.x <= shell._chat_dock.get_global_rect().position.x)
	if label.begins_with("shell-raid"):
		var actions: Control = scene.find_child("RaidRoomActions",true,false)
		assert(actions.get_global_rect().end.y < root.size.y)
		assert(not actions.get_global_rect().intersects(shell._chat_dock.get_global_rect()))
	var path := out+"%s-%dx%d.png"%[label,root.size.x,root.size.y]
	assert(root.get_texture().get_image().save_png(path) == OK)
	captures.append({"state":label,"width":root.size.x,"height":root.size.y,"file":path.get_file()})
	print("CAPTURE ",path)
