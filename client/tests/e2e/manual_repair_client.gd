extends Node
## Explicit disposable acceptance harness; uses real autoloads and API routes.
const Words := preload("res://scripts/arena/ArenaText.gd")
var output := ""
var label := ""
var capturing := false

func _ready() -> void:
    call_deferred("_start")

func _start() -> void:
    var config_path := OS.get_environment("ARENA_REPAIR_LOGIN")
    output = OS.get_environment("ARENA_REPAIR_OUTPUT")
    if config_path.is_empty() or output.is_empty() or not ServerConfig.base_url().begins_with("http://127.0.0.1:8778"):
        push_error("Acceptance harness requires the explicit isolated loopback profile.")
        get_tree().quit(2)
        return
    var config: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(config_path))
    label = str(config.label).to_upper()
    Words.set_locale("uk")
    ClientSettings.set_display_settings(Vector2i(int(config.width), int(config.height)), "windowed", false)
    var login: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_LOGIN, {"login": config.login, "password": config.password})
    if not login.get("ok", false):
        push_error("Isolated acceptance login failed: HTTP %s" % login.get("_status_code", 0))
        get_tree().quit(3)
        return
    AppState.store_tokens(str(login.access_token), str(login.refresh_token))
    var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
    if not me.get("ok", false):
        get_tree().quit(4)
        return
    AppState.consume_authenticated_me_response(me)
    var main := preload("res://scenes/Main.tscn").instantiate()
    get_tree().root.add_child(main)
    DisplayServer.window_set_title("Hero Manager · Repair Lab " + label)
    ChatManager.battle_result_received.connect(_capture_result_notice)
    UIManager.navigate_to("Warehouse")
    var deadline := Time.get_ticks_msec() + 60000
    while Time.get_ticks_msec() < deadline:
        var scene: Node = UIManager.get("_current_scene")
        if is_instance_valid(scene) and bool(scene.get("_equipment_state_known")) and not scene.get("_selected_hero").is_empty():
            await get_tree().create_timer(2).timeout
            await capture("warehouse")
            print("[RepairLab] READY client=" + label)
            if OS.get_environment("ARENA_REPAIR_AUTOMATE") == "true":
                await _automate()
            if OS.get_environment("ARENA_REPAIR_JOURNEY") == "true":
                await _journey()
            if OS.get_environment("ARENA_REPAIR_VISUAL") == "true":
                await _visual_checks()
            if OS.get_environment("ARENA_REPAIR_CHAT") == "true":
                await _chat_checks()
            return
        await get_tree().create_timer(0.25).timeout
    push_error("Acceptance workspace failed to become ready within 60 seconds.")

func capture(tag: String) -> void:
    if capturing:
        return
    capturing = true
    for frame in range(4):
        await get_tree().process_frame
    await RenderingServer.frame_post_draw
    var rendered: Image = get_viewport().get_texture().get_image()
    var size := rendered.get_size()
    var stem := "%s-%s-%dx%d-%s" % [label, tag, size.x, size.y, Words.current_locale()]
    var error := rendered.save_png(output.path_join(stem + ".png"))
    var rectangles: Array = []
    _collect_rects(UIManager.get("_current_scene"), rectangles)
    var file := FileAccess.open(output.path_join(stem + ".json"), FileAccess.WRITE)
    file.store_string(JSON.stringify({"viewport": [size.x, size.y], "scene": str(UIManager.get("_current_scene_name")), "controls": rectangles, "png_error": error}, "\t"))
    capturing = false

func _collect_rects(node: Node, rows: Array) -> void:
    if node is Control and node.is_visible_in_tree():
        var control := node as Control
        var rect := control.get_global_rect()
        rows.append({"name": str(control.name), "type": control.get_class(), "rect": [rect.position.x, rect.position.y, rect.size.x, rect.size.y], "minimum": [control.get_combined_minimum_size().x, control.get_combined_minimum_size().y]})
    for child in node.get_children():
        _collect_rects(child, rows)

func _unhandled_key_input(event: InputEvent) -> void:
    if not event is InputEventKey or not event.pressed or event.echo:
        return
    if event.keycode == KEY_F10:
        var current := DisplayServer.window_get_size()
        ClientSettings.set_display_settings(Vector2i(1920, 1080) if current.x < 1800 else Vector2i(1366, 768), "windowed")
        await capture("resized")
    elif event.keycode == KEY_F11:
        var locales := ["uk", "pl", "en"]
        Words.set_locale(locales[(locales.find(Words.current_locale()) + 1) % locales.size()])
        UIManager.navigate_to("Warehouse")
    elif event.keycode == KEY_F12:
        await capture("manual")

var checks: Array[Dictionary] = []

func check(value: bool, detail: String) -> void:
    checks.append({"passed": value, "detail": detail})
    print("[RepairLab] CHECK " + str(value) + " " + detail)
    var file := FileAccess.open(output.path_join("acceptance.json"), FileAccess.WRITE)
    file.store_string(JSON.stringify(checks, "\t"))

func click_control(control: Control, local_point := Vector2.ZERO) -> void:
    var point := control.get_global_rect().get_center() if local_point == Vector2.ZERO else control.global_position + local_point
    var embedded_popup := control.get_window() != get_tree().root
    var dispatch_viewport: Viewport = control.get_viewport()
    if embedded_popup:
        point += Vector2(control.get_window().position)
        dispatch_viewport = control.get_window().get_parent().get_viewport()
    var motion := InputEventMouseMotion.new()
    motion.position = point
    motion.global_position = point
    if embedded_popup:
        dispatch_viewport.push_input(motion, true)
    else:
        Input.parse_input_event(motion)
    await get_tree().process_frame
    var event := InputEventMouseButton.new()
    event.button_index = MOUSE_BUTTON_LEFT
    event.position = point
    event.global_position = point
    event.pressed = true
    if embedded_popup:
        dispatch_viewport.push_input(event, true)
    else:
        Input.parse_input_event(event)
    await get_tree().process_frame
    event = event.duplicate()
    event.pressed = false
    if embedded_popup:
        dispatch_viewport.push_input(event, true)
    else:
        Input.parse_input_event(event)
    await get_tree().process_frame

func drag_control(source: Control, target: Control) -> void:
    var start := source.get_global_rect().get_center()
    var finish := target.get_global_rect().get_center()
    var down := InputEventMouseButton.new()
    down.button_index = MOUSE_BUTTON_LEFT
    down.position = start
    down.global_position = start
    down.pressed = true
    Input.parse_input_event(down)
    await get_tree().process_frame
    for step in range(1, 13):
        var move := InputEventMouseMotion.new()
        move.position = start.lerp(finish, float(step) / 12.0)
        move.global_position = move.position
        move.button_mask = MOUSE_BUTTON_MASK_LEFT
        move.relative = (finish - start) / 12.0
        Input.parse_input_event(move)
        await get_tree().process_frame
    var up := InputEventMouseButton.new()
    up.button_index = MOUSE_BUTTON_LEFT
    up.position = finish
    up.global_position = finish
    up.pressed = false
    Input.parse_input_event(up)
    await get_tree().process_frame

func _automate() -> void:
    var scene: Control = UIManager.get("_current_scene")
    var helmet: Control = scene.get("_equipment_slot_nodes").get("helmet")
    var source_index := 0
    for index in scene.get("_inventory_slots").size():
        var item: Dictionary = scene.get("_inventory_slots")[index].item
        if str(item.get("template", {}).get("slot_type", "")) == "helmet":
            source_index = index
            break
    var first: Control = scene.get("_grid").get_child(source_index)
    var instance_id: int = int(scene.get("_inventory_slots")[source_index].item.get("id", 0))
    await drag_control(first, helmet)
    await wait_for_inventory(scene)
    var equipped: Dictionary = scene.get("_equipment_by_slot").get("helmet", {})
    check(int(equipped.get("item_instance_id", 0)) == instance_id, "Native inventory-to-helmet drag reached authoritative equipment")
    await capture("equipped")
    ClientSettings.set_display_settings(Vector2i(1920,1080), "windowed")
    await get_tree().create_timer(1).timeout
    await capture("warehouse")
    check(get_viewport().get_texture().get_size() == Vector2(1920,1080), "Rendered viewport resized to 1920x1080")
    # Click the physical recipe, using actual native Control input routing.
    await click_control(scene.get("_grid").get_child(4))
    await get_tree().create_timer(1).timeout
    check(bool(scene.get("_modal_overlay").visible), "Physical recipe click opens the recipe widget")
    await capture("recipe-before")
    if scene.get("_modal_overlay").visible:
        var register_button: Button = scene.get("_modal_register_button")
        if register_button.visible and not register_button.disabled:
            await click_control(register_button)
            await wait_for_inventory(scene)
        check(not scene.get("_recipe_registration").is_empty(), "Physical recipe registered through real API")
        await capture("recipe-learned")
        var create_button: Button = scene.get("_modal_start_button")
        check(not create_button.disabled, "Create enabled after registration and ingredient validation")
        if not create_button.disabled:
            await click_control(create_button)
            var deadline := Time.get_ticks_msec() + 90000
            while Time.get_ticks_msec() < deadline and scene.get("_last_craft_result").is_empty():
                await get_tree().create_timer(0.5).timeout
            await wait_for_inventory(scene)
        check(not scene.get("_last_craft_result").is_empty(), "Craft reached a persisted terminal result without manual queue claim")
        check(scene.get("_modal_overlay").visible, "Widget remains open after crafting")
        await capture("recipe-result")
    ClientSettings.set_display_settings(Vector2i(1366,768), "windowed")
    await get_tree().create_timer(1).timeout
    await capture("recipe-small")
    print("[RepairLab] AUTOMATION COMPLETE")

func wait_for_inventory(scene: Node) -> void:
    # Real mutations refresh inventory, equipment, catalog and learned recipes.
    # Do not mistake a slow successful refresh for failure.
    await get_tree().create_timer(0.5).timeout
    var deadline := Time.get_ticks_msec() + 90000
    while Time.get_ticks_msec() < deadline:
        if not bool(scene.get("_inventory_action_pending")) and not bool(scene.get("_registration_pending")) and bool(scene.get("_equipment_state_known")) and bool(scene.get("_registration_loaded")):
            return
        await get_tree().create_timer(0.5).timeout

func _capture_result_notice(message: Dictionary) -> void:
    var file := FileAccess.open(output.path_join("received-result.json"), FileAccess.WRITE)
    file.store_string(JSON.stringify(message.get("system_metadata", {}), "\t"))
    await get_tree().create_timer(1).timeout
    await capture("battle-result")

func _journey() -> void:
    var heroes: Array = HeroManager.get("_heroes")
    # Use authoritative roster IDs, never a preselected UI label as identity.
    if heroes == null or heroes.size() < 2:
        check(false, "Journey requires the generated disposable roster")
        return
    var sale_id: int = int(heroes.back().get("id", 0))
    var duel_id: int = int(heroes.front().get("id", 0))
    var deadline: int
    if not bool(heroes.back().get("is_on_auction", false)):
        AppState.set_active_hero_id(sale_id)
        UIManager.navigate_to("Hero")
        var hero_scene: Control = UIManager.get("_current_scene")
        deadline = Time.get_ticks_msec() + 60000
        while Time.get_ticks_msec() < deadline and int(hero_scene.get("_current_hero").get("id", 0)) != sale_id:
            await get_tree().create_timer(0.5).timeout
        await get_tree().create_timer(2).timeout
        await click_control(hero_scene.get("_sell_hero_btn"))
        var dialog: Control = hero_scene.get("_sell_dialog")
        await get_tree().create_timer(1).timeout
        check(dialog.visible and int(dialog.get("_hero_id")) == sale_id, "List on auction opens populated dialog for selected hero")
        await capture("auction-dialog")
        if dialog.visible:
            dialog.get("_starting_field").text = "10.00"
            dialog.get("_buyout_field").text = "20.00"
            await click_control(dialog.get("_list_btn"))
            deadline = Time.get_ticks_msec() + 60000
            while Time.get_ticks_msec() < deadline and dialog.get("_last_listing").is_empty():
                await get_tree().create_timer(0.5).timeout
            check(not dialog.get("_last_listing").is_empty(), "Native auction submit produced an authoritative lot")
            await capture("auction-created")
    AppState.set_active_hero_id(duel_id)
    UIManager.navigate_to("Arena")
    var arena: Control = UIManager.get("_current_scene")
    await get_tree().create_timer(2).timeout
    await click_control(arena.get("_one_vs_one_btn"))
    await get_tree().create_timer(2).timeout
    await click_control(arena.get("_create_room_btn"))
    deadline = Time.get_ticks_msec() + 60000
    while Time.get_ticks_msec() < deadline and int(arena.get("_selected_room_id")) <= 0:
        await get_tree().create_timer(0.5).timeout
    var room_id: int = int(arena.get("_selected_room_id"))
    await get_tree().create_timer(3).timeout
    var dock: HBoxContainer = arena.get("_hero_dock_row")
    var hero_button := dock.get_node_or_null("HeroDock_%d" % duel_id) as Button
    if hero_button != null:
        await click_control(hero_button)
    await get_tree().create_timer(1).timeout
    check(room_id > 0 and arena.get("_current_room").get("team_a_hero_ids", []).is_empty() and str(arena.get("_selected_hero_id")) == str(duel_id), "Selected 1v1 preview remains distinct from commitment")
    await capture("arena-preview")
    if room_id <= 0:
        return
    await click_control(arena.get("_ready_btn"))
    deadline = Time.get_ticks_msec() + 60000
    while Time.get_ticks_msec() < deadline and arena.get("_current_room").get("team_a_hero_ids", []).is_empty():
        await get_tree().create_timer(0.5).timeout
    var committed: bool = not arena.get("_current_room").get("team_a_hero_ids", []).is_empty()
    check(committed, "Native explicit commitment persists chosen hero")
    if not committed:
        return
    await capture("arena-committed")
    await click_control(arena.get("_warehouse_btn"))
    var warehouse: Node = UIManager.get("_current_scene")
    await wait_for_inventory(warehouse)
    var participations: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_PARTICIPATIONS)
    var kept := false
    for room: Dictionary in participations.get("items", []):
        if int(room.get("id", 0)) == room_id and str(room.get("status", "")) == "waiting":
            kept = true
    check(kept, "Navigation to Warehouse preserves committed waiting room")
    var proof := FileAccess.open(output.path_join("journey.json"), FileAccess.WRITE)
    proof.store_string(JSON.stringify({"room_id":room_id,"hero_id":duel_id,"waiting_after_navigation":kept}))
    proof.close()
    deadline = Time.get_ticks_msec() + 300000
    var received := false
    while Time.get_ticks_msec() < deadline and not received:
        for message: Dictionary in ChatManager.result_messages():
            if int(message.get("system_metadata", {}).get("room_id", 0)) == room_id:
                received = true
        if not received:
            await get_tree().create_timer(1).timeout
    check(received, "Battle result arrives while viewing Warehouse")
    await capture("result-from-warehouse")
    if received:
        var main := get_tree().root.get_node("Main")
        var replay: Button = main.get("_result_notice_open")
        check(not replay.disabled, "Persisted result advertises an available replay")
        await click_control(replay)
        deadline = Time.get_ticks_msec() + 60000
        while Time.get_ticks_msec() < deadline and str(UIManager.get("_current_scene_name")) != "CombatReplay":
            await get_tree().create_timer(0.5).timeout
        check(str(UIManager.get("_current_scene_name")) == "CombatReplay", "Native notification click opens existing recorded replay viewer")
        await get_tree().create_timer(2).timeout
        await capture("replay")
    print("[RepairLab] JOURNEY COMPLETE")

func _visual_checks() -> void:
    var main := get_tree().root.get_node("Main")
    main.get("_result_notice").hide()
    var dock: Control = UIManager.global_chat_dock
    var chat_identity := dock.get_instance_id()
    for locale in ["uk","pl","en"]:
        Words.set_locale(locale)
        UIManager.navigate_to("Warehouse")
        var scene: Control = UIManager.get("_current_scene")
        await wait_for_inventory(scene)
        await click_control(scene.get("_grid").get_child(0))
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await capture("final-warehouse")
        var book: ItemList = scene.get("_recipe_list")
        if book.item_count > 0:
            await click_control(book,Vector2(40,16))
            await get_tree().create_timer(0.5).timeout
            check(scene.get("_modal_overlay").visible,"Recipe book opens widget in "+locale)
            for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
                ClientSettings.set_display_settings(resolution,"windowed")
                await capture("final-recipe")
            var escape := InputEventKey.new()
            escape.keycode = KEY_ESCAPE
            escape.pressed = true
            Input.parse_input_event(escape)
            await get_tree().process_frame
            check(not scene.get("_modal_overlay").visible,"Escape dismisses recipe widget in "+locale)
        check(is_instance_valid(dock) and dock.is_visible_in_tree() and dock.get_instance_id() == chat_identity,
            "Warehouse navigation retains the persistent global chat in " + locale)
        check(scene.find_child("WarehouseChatButton",true,false) == null,
            "Warehouse no longer exposes the removed chat popup button in " + locale)
        await get_tree().create_timer(1).timeout
        await capture("global-chat")
    # Existing notification -> existing backend replay -> real playback controls.
    var messages := ChatManager.result_messages()
    if not messages.is_empty():
        var metadata: Dictionary = messages.back().system_metadata
        await ChatManager.open_result_replay(metadata)
        if str(UIManager.get("_current_scene_name")) == "CombatReplay":
            var replay: Control = UIManager.get("_current_scene")
            var panel: Node = replay.get("_debug_panel")
            var ready_deadline := Time.get_ticks_msec() + 60000
            while Time.get_ticks_msec() < ready_deadline and replay.get("_controller").get("_events").is_empty():
                await get_tree().create_timer(0.5).timeout
            await get_tree().create_timer(0.5).timeout
            await click_control(panel.get("_play_pause_btn"))
            await get_tree().create_timer(3).timeout
            check(float(replay.get("_controller").get("_playback_time_ms")) > 0,"Recorded replay advances through native Play control")
            await capture("replay-playing")
    await _delete_restore_journey()
    print("[RepairLab] VISUAL CHECKS COMPLETE")

func _delete_restore_journey() -> void:
    var heroes: Array = HeroManager.get_heroes()
    if heroes.size() < 2:
        return
    var hero_id: int = int(heroes.back().id)
    AppState.set_active_hero_id(hero_id)
    UIManager.navigate_to("Hero")
    var scene: Control = UIManager.get("_current_scene")
    var deadline := Time.get_ticks_msec()+60000
    while Time.get_ticks_msec()<deadline and int(scene.get("_current_hero").get("id",0))!=hero_id:
        await get_tree().create_timer(0.5).timeout
    await get_tree().create_timer(1).timeout
    await click_control(scene.get("_delete_hero_btn"))
    var confirmation: ConfirmationDialog = scene.get("_confirm_delete_dialog")
    check(confirmation.visible,"Native Delete opens selected hero confirmation")
    # App-level confirmation invokes the actual connected mutation handler.
    confirmation.confirmed.emit()
    confirmation.hide()
    deadline=Time.get_ticks_msec()+60000
    while Time.get_ticks_msec()<deadline and not HeroManager.find_hero(hero_id).is_empty():
        await get_tree().create_timer(0.5).timeout
    check(HeroManager.find_hero(hero_id).is_empty() and AppState.active_hero_id()!=hero_id,"Confirmed deletion removes selected hero and chooses fallback")
    UIManager.navigate_to("DeletedHeroes")
    var deleted: Control = UIManager.get("_current_scene")
    deadline=Time.get_ticks_msec()+60000
    while Time.get_ticks_msec()<deadline and deleted.get("_deleted_items").is_empty():
        await get_tree().create_timer(0.5).timeout
    await capture("deleted-hero")
    check(not deleted.get("_deleted_items").is_empty(),"Deleted view renders the server rich hero contract")
    await click_control(deleted.get("_restore_btn"))
    deadline=Time.get_ticks_msec()+60000
    while Time.get_ticks_msec()<deadline and HeroManager.find_hero(hero_id).is_empty():
        await get_tree().create_timer(0.5).timeout
    check(not HeroManager.find_hero(hero_id).is_empty(),"Native Restore updates active roster")
    await capture("restored-hero")

func _chat_checks() -> void:
    get_tree().root.get_node("Main").get("_result_notice").hide()
    var dock: Control = UIManager.global_chat_dock
    var binding: Node = dock.binding
    var chat_identity := dock.get_instance_id()
    # An explicit channel click selects the shared view once; page changes retain it.
    await click_control(dock._tabs[0])
    for locale in ["uk", "pl", "en"]:
        ClientSettings.set_display_settings(Vector2i(1366,768),"windowed")
        await get_tree().create_timer(0.5).timeout
        Words.set_locale(locale)
        UIManager.navigate_to("Warehouse")
        var scene: Control = UIManager.get("_current_scene")
        await wait_for_inventory(scene)
        var deadline := Time.get_ticks_msec() + 30000
        while Time.get_ticks_msec() < deadline and binding.get("_history_loading"):
            await get_tree().create_timer(0.25).timeout
        check(not binding.get("_history_loading") and dock.get_instance_id() == chat_identity,
            "Global chat history and view persist across Warehouse navigation in " + locale)
        var input: LineEdit = dock.input
        var message: String = "Isolated repair lab / " + locale + " / global chat / " + str(Time.get_ticks_msec())
        input.text = message
        input.text_changed.emit(input.text)
        deadline = Time.get_ticks_msec() + 15000
        while Time.get_ticks_msec() < deadline and dock.send.disabled:
            await get_tree().create_timer(0.25).timeout
        await click_control(dock.send)
        deadline = Time.get_ticks_msec() + 30000
        var rendered := 0
        while Time.get_ticks_msec() < deadline:
            rendered = 0
            for entry: Dictionary in binding.get("_entries"):
                if str(entry.get("text", "")) == message:
                    rendered += 1
            if rendered > 0 and input.text.is_empty():
                break
            await get_tree().create_timer(0.25).timeout
        check(rendered == 1 and input.text.is_empty(),
            "One native global Send produces one displayed message in " + locale)
        for resolution in [Vector2i(1366,768), Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.5).timeout
            var viewport_size := get_viewport().get_visible_rect().size
            var expected := Rect2(viewport_size - Vector2(372,252), Vector2(360,240))
            check(dock.get_global_rect().is_equal_approx(expected),
                "Global chat retains centralized geometry at " + str(resolution) + " in " + locale)
            await capture("reviewed-global-chat")
    print("[RepairLab] CHAT CHECKS COMPLETE")
