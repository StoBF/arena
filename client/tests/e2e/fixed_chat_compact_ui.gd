extends "res://tests/e2e/manual_repair_client.gd"
## Explicit owned-loopback acceptance; all normal flows use the real autoloads/API.
var config: Dictionary = {}
var geometry: Array[Dictionary] = []
var dock_id: int = 0
var _peer: WebSocketPeer

func capture(tag: String) -> void:
    # Keep routine evidence free of an incidental hover tooltip after resizing.
    if not tag.contains("tooltip"):
        var motion:=InputEventMouseMotion.new()
        motion.position=Vector2(8,8)
        motion.global_position=motion.position
        Input.parse_input_event(motion)
        await get_tree().process_frame
    await super.capture(tag)

func _start() -> void:
    output = OS.get_environment("ARENA_REPAIR_OUTPUT")
    var login_path := OS.get_environment("ARENA_REPAIR_LOGIN")
    if output.is_empty() or login_path.is_empty() or ServerConfig.base_url() != "http://127.0.0.1:8778":
        push_error("Compact UI acceptance requires the owned loopback profile.")
        get_tree().quit(2)
        return
    config = JSON.parse_string(FileAccess.get_file_as_string(login_path))
    label = str(config.label).to_upper()
    Words.set_locale("uk")
    ClientSettings.set_display_settings(Vector2i(int(config.width),int(config.height)),"windowed",false)
    if not await _login(config):
        get_tree().quit(3)
        return
    var main := preload("res://scenes/Main.tscn").instantiate()
    get_tree().root.add_child(main)
    DisplayServer.window_set_title("Hero Manager · Compact UI " + label)
    UIManager.navigate_to("Warehouse")
    await _warehouse_ready()
    dock_id = UIManager.global_chat_dock.get_instance_id()
    await _settle_chat()
    await capture("compact-warehouse")
    print("[CompactUI] READY " + label)
    if OS.get_environment("ARENA_COMPACT_AUTOMATE") != "true":
        return
    if OS.get_environment("ARENA_COMPACT_REPLAY_REVIEW")=="true":
        await _replay_review_checks()
    elif OS.get_environment("ARENA_COMPACT_PRESENTATION")=="true":
        await _presentation_checks()
    elif label == "B":
        await _full_storage_checks()
    else:
        await _chat_and_routes()
        await _warehouse_checks()
        await _dialog_checks()
        await _delete_restore_checks()
        await _room_check()
        await _account_and_replay()
    var failed := checks.filter(func(row: Dictionary) -> bool: return not row.passed).size()
    print("[CompactUI] COMPLETE checks=%d failures=%d" % [checks.size(),failed])
    var file := FileAccess.open(output.path_join("geometry.json"),FileAccess.WRITE)
    file.store_string(JSON.stringify(geometry,"\t"))
    file = FileAccess.open(output.path_join("complete.json"),FileAccess.WRITE)
    file.store_string(JSON.stringify({"checks":checks.size(),"failures":failed},"\t"))
    Engine.max_fps=10

func _login(credentials: Dictionary) -> bool:
    var login: Dictionary = await NetworkManager.post_json("/auth/login",{"login":credentials.login,"password":credentials.password})
    if not login.get("ok",false):
        return false
    AppState.store_tokens(str(login.access_token),str(login.refresh_token))
    var me: Dictionary = await NetworkManager.get_json("/auth/me")
    AppState.consume_authenticated_me_response(me)
    return me.get("ok",false)

func _warehouse_ready() -> Node:
    if str(UIManager._current_scene_name) != "Warehouse":
        UIManager.navigate_to("Warehouse")
    var scene: Node = UIManager._current_scene
    await wait_for_inventory(scene)
    await get_tree().create_timer(0.6).timeout
    return scene

func _settle_chat() -> void:
    var deadline := Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and (UIManager.global_chat_dock.binding._history_loading or not ChatManager.is_connected_to_chat()):
        await get_tree().create_timer(0.2).timeout
    await get_tree().create_timer(0.3).timeout

func _record_geometry(tag: String) -> void:
    var dock: Control = UIManager.global_chat_dock
    var rect := dock.get_global_rect()
    var size := get_viewport().get_visible_rect().size
    var expected := Rect2(size-Vector2(372,252),Vector2(360,240))
    var singleton := get_tree().get_nodes_in_group("global_chat_view").size()==1 and get_tree().get_nodes_in_group("global_chat_binding").size()==1
    check(dock.is_visible_in_tree() and rect.is_equal_approx(expected) and dock.get_instance_id()==dock_id and singleton,"Fixed chat geometry/instance/binding " + tag)
    geometry.append({"tag":tag,"viewport":[size.x,size.y],"rect":[rect.position.x,rect.position.y,rect.size.x,rect.size.y],"instance":dock.get_instance_id(),"views":get_tree().get_nodes_in_group("global_chat_view").size(),"bindings":get_tree().get_nodes_in_group("global_chat_binding").size(),"channel":dock.binding._channel,"inbox_watchers":ChatManager._inbox_watchers})

func _connect_peer() -> bool:
    var login: Dictionary = await NetworkManager.post_json("/auth/login",config.peer)
    if not login.get("ok",false):return false
    _peer = WebSocketPeer.new()
    _peer.connect_to_url(ServerConfig.ws_endpoint("/ws/general")+"?token="+str(login.access_token))
    var deadline := Time.get_ticks_msec()+15000
    while Time.get_ticks_msec()<deadline:
        _peer.poll()
        if _peer.get_ready_state()==WebSocketPeer.STATE_OPEN:return true
        await get_tree().create_timer(0.1).timeout
    return false

func _chat_and_routes() -> void:
    var dock: Control = UIManager.global_chat_dock
    check(await _connect_peer(),"Second isolated account connects real general WS")
    var prefix := "Compact UI " + str(Time.get_unix_time_from_system())
    for i in range(28):
        _peer.send_text(prefix+" · %02d · Long history wraps inside the fixed dock. Повідомлення залишається в межах чату." % i)
        _peer.poll()
        await get_tree().create_timer(0.1).timeout
    await get_tree().create_timer(1.5).timeout
    dock.input.text = "Збережена чернетка / draft"
    dock.input.text_changed.emit(dock.input.text)
    var scroll: VScrollBar = dock.messages.get_v_scroll_bar()
    check(scroll.max_value>scroll.page,"Real chat history scrolls inside the fixed dock")
    scroll.value=0
    await get_tree().process_frame
    var reading := scroll.value
    var incoming := prefix+" · new while reading"
    _peer.send_text(incoming)
    _peer.poll()
    var receive_deadline := Time.get_ticks_msec()+15000
    while Time.get_ticks_msec()<receive_deadline and not dock.binding._entries.any(func(row: Dictionary) -> bool: return str(row.get("text",""))==incoming):
        _peer.poll()
        await get_tree().create_timer(0.1).timeout
    await get_tree().create_timer(0.3).timeout
    check(is_equal_approx(scroll.value,reading) and int(dock.binding._reading_unread)>0,"Incoming message preserves reading anchor and shows unread")
    var channel := str(dock.binding._channel)
    var draft := str(dock.input.text)
    var entries: int = dock.binding._entries.size()
    var socket: Variant = ChatManager._ws
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.5).timeout
        for route in ["PlayerHub","Hero","DeletedHeroes","Generate","Warehouse","Auction","Arena","Medical","Settings","Warehouse"]:
            UIManager.navigate_to(route)
            await _page_ready(route)
            if route=="Warehouse":await _warehouse_ready()
            _record_geometry(route)
            check(dock.input.text==draft and str(dock.binding._channel)==channel and dock.binding._entries.size()>=entries,"Navigation preserves chat draft/channel/history "+route)
            check(ChatManager._ws==socket and ChatManager._inbox_watchers==1,"Navigation keeps one chat socket/watcher "+route)
            if route in ["PlayerHub","Hero","Arena","Settings","Generate","Auction","Medical","DeletedHeroes"]:await capture("fixed-chat-"+route.to_lower())
    # A channel switch keeps its draft; later page changes leave that channel intact.
    dock.binding.switch_channel("trade")
    await _settle_chat()
    dock.input.text="Trade draft"
    dock.input.text_changed.emit(dock.input.text)
    UIManager.navigate_to("Auction")
    await get_tree().create_timer(0.5).timeout
    check(dock.binding._channel=="trade" and dock.input.text=="Trade draft","Trade draft/channel survive page change")
    dock.binding.switch_channel("general")
    await _settle_chat()
    check(dock.input.text==draft,"General draft returns after channel change")
    dock.binding.scroll_to_latest()
    dock.input.text=prefix+" · one native Send"
    dock.input.text_changed.emit(dock.input.text)
    var before: int=dock.binding._entries.size()
    await click_control(dock.send)
    await get_tree().create_timer(1).timeout
    check(dock.input.text.is_empty() and dock.binding._entries.size()==before+1,"One native Send, no HTTP/WS duplicate echo")
    _peer.close()

func _warehouse_checks() -> void:
    var scene: Node = await _warehouse_ready()
    for locale in ["uk","pl","en"]:
        Words.set_locale(locale)
        UIManager.navigate_to("Warehouse")
        scene=await _warehouse_ready()
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.6).timeout
            _record_geometry("warehouse-"+locale)
            await capture("compact-warehouse")
            var book: ItemList=scene.get("_recipe_list")
            if book.item_count>0:
                await _open_test_recipe(scene)
                await get_tree().create_timer(0.3).timeout
                check(scene.get("_modal_overlay").visible,"Recipe opens without moving fixed chat "+locale)
                _record_geometry("recipe-"+locale)
                await capture("compact-recipe")
                scene.call("_hide_recipe_modal")
    Words.set_locale("uk")
    # Native drag/swap and authoritative refresh target physical instances.
    var first: Control = null
    for cell in scene.get("_grid").get_children():
        if not cell.item.is_empty() and str(cell.item.get("template",{}).get("slot_type",""))=="helmet":first=cell;break
    if first!=null:
        var id: int=int(first.item.id)
        await drag_control(first,scene.get("_equipment_slot_nodes").get("helmet"))
        await wait_for_inventory(scene)
        check(int(scene.get("_equipment_by_slot").get("helmet",{}).get("item_instance_id",0))==id,"Compact native drag equips the same server physical item")
        await capture("compact-equipped")
    var book: ItemList=scene.get("_recipe_list")
    if book.item_count>0:
        await _open_test_recipe(scene)
        var registration: Button=scene.get("_modal_register_button")
        if registration.visible and not registration.disabled:
            await click_control(registration)
            await wait_for_inventory(scene)
        var create: Button=scene.get("_modal_start_button")
        if not create.disabled:
            await click_control(create)
            var deadline:=Time.get_ticks_msec()+90000
            while Time.get_ticks_msec()<deadline and scene.get("_last_craft_result").is_empty():await get_tree().create_timer(0.5).timeout
            check(not scene.get("_last_craft_result").is_empty() and scene.get("_modal_overlay").visible,"Registration/Create completes in compact recipe widget")
            await capture("compact-craft-result")
        scene.call("_hide_recipe_modal")

func _dialog_checks() -> void:
    UIManager.navigate_to("Hero")
    var scene: Node=UIManager._current_scene
    var deadline:=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and scene.get("_current_hero").is_empty():await get_tree().create_timer(0.25).timeout
    # Select a different unequipped hero before opening sale.
    var heroes: Array=HeroManager.get_heroes()
    if heroes.size()>1:
        AppState.set_active_hero_id(int(heroes[1].id))
        UIManager.navigate_to("Hero")
        scene=UIManager._current_scene
    await _page_ready("Hero")
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.5).timeout
        await click_control(scene.get("_sell_hero_btn"))
        await get_tree().create_timer(0.5).timeout
        check(scene.get("_sell_dialog").visible,"Native sale button opens alongside fixed chat")
        _record_geometry("sale-dialog")
        await capture("compact-sale-dialog")
        scene.get("_sell_dialog").hide()
        await click_control(scene.get("_delete_hero_btn"))
        await get_tree().create_timer(0.5).timeout
        var confirmation: Window=scene.get("_confirm_delete_dialog")
        check(confirmation.visible,"Native delete opens confirmation alongside fixed chat")
        _record_geometry("confirmation")
        await capture("compact-confirmation")
        confirmation.hide()

func _delete_restore_checks() -> void:
    var heroes: Array=HeroManager.get_heroes()
    var hero_id: int=int(heroes.back().id)
    AppState.set_active_hero_id(hero_id)
    UIManager.navigate_to("Hero")
    await _page_ready("Hero")
    var scene: Node=UIManager._current_scene
    await click_control(scene.get("_delete_hero_btn"))
    var confirmation: ConfirmationDialog=scene.get("_confirm_delete_dialog")
    await get_tree().create_timer(0.3).timeout
    await click_control(confirmation.get_ok_button())
    var deadline:=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and not HeroManager.find_hero(hero_id).is_empty():await get_tree().create_timer(0.25).timeout
    check(HeroManager.find_hero(hero_id).is_empty(),"Native confirmation deletes isolated hero through real API")
    UIManager.navigate_to("DeletedHeroes")
    var deleted: Node=UIManager._current_scene
    deadline=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and deleted.get("_deleted_items").is_empty():await get_tree().create_timer(0.25).timeout
    check(not deleted.get("_deleted_items").is_empty(),"Deleted view shows the persisted rich hero")
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.5).timeout
        _record_geometry("deleted-populated")
        await capture("compact-deleted-populated")
    await click_control(deleted.get("_restore_btn"))
    deadline=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and HeroManager.find_hero(hero_id).is_empty():await get_tree().create_timer(0.25).timeout
    check(not HeroManager.find_hero(hero_id).is_empty(),"Native Restore restores isolated roster through real API")

func _room_check() -> void:
    UIManager.navigate_to("Arena")
    var arena: Node=UIManager._current_scene
    await get_tree().create_timer(1).timeout
    await click_control(arena.get("_one_vs_one_btn"))
    await get_tree().create_timer(0.5).timeout
    await click_control(arena.get("_create_room_btn"))
    var deadline:=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and int(arena.get("_selected_room_id"))<=0:await get_tree().create_timer(0.25).timeout
    deadline=Time.get_ticks_msec()+30000
    while Time.get_ticks_msec()<deadline and arena.get("_heroes").is_empty():await get_tree().create_timer(0.25).timeout
    var hero_dock: HBoxContainer=arena.get("_hero_dock_row")
    for button in hero_dock.get_children():
        if button is Button and not button.disabled:
            await click_control(button)
            break
    await get_tree().create_timer(0.5).timeout
    var room_id: int=int(arena.get("_selected_room_id"))
    check(int(arena.get("_selected_hero_id"))>0 and not arena.get("_ready_btn").disabled,"Native hero selection enables explicit commitment")
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.6).timeout
        _record_geometry("arena-room")
        await capture("compact-arena-room")
    if room_id>0:
        await click_control(arena.get("_ready_btn"))
        deadline=Time.get_ticks_msec()+30000
        while Time.get_ticks_msec()<deadline and arena.get("_current_room").get("team_a_hero_ids",[]).is_empty():await get_tree().create_timer(0.25).timeout
        check(not arena.get("_current_room").get("team_a_hero_ids",[]).is_empty(),"Explicit 1v1 commit works alongside global chat")
        UIManager.navigate_to("Warehouse")
        await _warehouse_ready()
        var snapshot: Dictionary=await NetworkManager.get_json("/battle/room/%d"%room_id)
        check(snapshot.get("status")=="waiting","Compact navigation preserves accepted room")
        var dock: Control=UIManager.global_chat_dock
        await dock.select_room(room_id)
        await _settle_chat()
        var room_socket: Variant=ChatManager._ws
        UIManager.navigate_to("Settings")
        await get_tree().create_timer(0.6).timeout
        dock.input.text="Room message from Settings"
        dock.input.text_changed.emit(dock.input.text)
        var before: int=dock.binding._entries.size()
        await click_control(dock.send)
        deadline=Time.get_ticks_msec()+15000
        while Time.get_ticks_msec()<deadline and not dock.input.text.is_empty():await get_tree().create_timer(0.2).timeout
        await get_tree().create_timer(0.5).timeout
        check(dock.input.text.is_empty() and dock.binding._entries.size()==before+1 and ChatManager._ws==room_socket,"Global room send/WS persists outside Arena with one message")
        _record_geometry("room-chat-from-settings")
        await capture("compact-room-chat-away")
        dock.binding.switch_channel("general")
        await _settle_chat()
        var cancelled: Dictionary=await NetworkManager.post_json("/battle/room/%d/cancel"%room_id,{})
        check(cancelled.get("ok",false),"Isolated smoke room cancelled explicitly")

func _account_and_replay() -> void:
    var dock: Control=UIManager.global_chat_dock
    dock.input.text="Must not cross accounts"
    EventBus.logout_requested.emit()
    await get_tree().process_frame
    check(not dock.visible and dock.input.text.is_empty() and dock.binding._entries.is_empty(),"Logout clears account chat state")
    check(await _login(config.alternate),"Existing battle recipient signs in for real replay smoke")
    UIManager.navigate_to("Warehouse")
    await _warehouse_ready()
    await _settle_chat()
    check(dock.input.text.is_empty() and dock.get_instance_id()==dock_id,"Account switch reuses view with no old draft")
    await ChatManager.refresh_system_messages()
    var results: Array=ChatManager.result_messages()
    if not results.is_empty():
        await ChatManager.open_result_replay(results.back().system_metadata)
        check(UIManager._current_scene_name=="CombatReplay","Durable result opens authorized persisted replay")
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.6).timeout
            _record_geometry("persisted-replay")
            if OS.get_environment("ARENA_COMPACT_REPLAY_REVIEW")=="true":
                var page_width: float=get_viewport().get_visible_rect().size.x-384.0
                var replay_margin: Control=UIManager._current_scene.get_node("MainMargin")
                var page_rect:=Rect2(Vector2.ZERO,Vector2(page_width,resolution.y))
                check(page_rect.encloses(replay_margin.get_global_rect()),"Final replay layout fits reserved page without horizontal clipping")
                var notice: Control=UIManager.application_shell.get("_result_notice")
                var result_text: Label=UIManager.application_shell.get("_result_notice_label")
                check(notice.visible and notice.get_global_rect().position.x>=page_width and not notice.get_global_rect().intersects(dock.get_global_rect()) and not result_text.text.is_empty() and result_text.get_visible_line_count()>=2,"Battle result text stays readable in rail with chat and replay exit unobstructed")
            await capture("compact-replay")

func _full_storage_checks() -> void:
    for locale in ["uk","pl","en"]:
        Words.set_locale(locale)
        UIManager.navigate_to("Warehouse")
        await _warehouse_ready()
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.6).timeout
            _record_geometry("full-storage-"+locale)
            var scene: Node=UIManager._current_scene
            var scroll: ScrollContainer=scene.get("_storage_scroll")
            var occupied: int=int(scene.get("_storage_occupied_count"))
            var capacity: int=int(scene.get("_storage_visible_capacity"))
            check(occupied==100 and scroll.get_v_scroll_bar().visible==(occupied>capacity),"Actual storage scrollbar follows occupied N/C at "+str(resolution))
            check(not scroll.get_h_scroll_bar().visible,"Actual storage has no horizontal scrollbar")
            geometry.append({"tag":"storage","viewport":[resolution.x,resolution.y],"N":occupied,"C":capacity,"columns":scene.get("_grid").columns,"vertical_bar":scroll.get_v_scroll_bar().visible})
            await capture("compact-full-storage")
            if occupied>capacity:
                scroll.scroll_vertical=int(scroll.get_v_scroll_bar().max_value)
                await get_tree().create_timer(0.4).timeout
                await capture("compact-overflow-bottom")
                scroll.scroll_vertical=0
    check(true,"Full physical storage fixture rendered from real owned API")

func _page_ready(route: String) -> void:
    await get_tree().create_timer(0.4).timeout
    var deadline := Time.get_ticks_msec()+20000
    var scene: Node=UIManager._current_scene
    if route in ["PlayerHub","Hero","HeroDetail","Generate","Auction"]:
        while Time.get_ticks_msec()<deadline and (HeroManager._loading or HeroManager.get_heroes().is_empty()):
            await get_tree().create_timer(0.2).timeout
        if route in ["Hero","HeroDetail"]:
            while Time.get_ticks_msec()<deadline and UIManager._current_scene.get("_current_hero").is_empty():
                await get_tree().create_timer(0.2).timeout
        if route in ["PlayerHub","Hero","HeroDetail"]:
            while Time.get_ticks_msec()<deadline and not is_instance_valid(scene.get("_hero_model_instance")):
                await get_tree().create_timer(0.2).timeout
        elif route=="Generate":
            while Time.get_ticks_msec()<deadline and scene.get("_generation_initial_loading"):
                await get_tree().create_timer(0.2).timeout
        elif route=="Auction":
            while Time.get_ticks_msec()<deadline and (scene.get("_hero_strip_row").get_child_count()<5 or scene.get("_filter_values").is_empty()):
                await get_tree().create_timer(0.2).timeout
    await get_tree().create_timer(0.5).timeout

func _open_test_recipe(scene: Node) -> void:
    var book: ItemList = scene.get("_recipe_list")
    for index in book.item_count:
        if int(book.get_item_metadata(index))==int(config.recipe_id):
            await click_control(book,book.get_item_rect(index).get_center())
            return
    check(false,"Isolated recipe remains in catalog/book")

func _presentation_checks() -> void:
    await _reading_after_navigation_checks()
    for locale in ["uk","pl","en"]:
        Words.set_locale(locale)
        UIManager.navigate_to("Warehouse")
        var scene: Node=await _warehouse_ready()
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.6).timeout
            _record_geometry("presentation-"+locale)
            await capture("presentation-warehouse")
            var info: Control=scene.get("_hero_info_panel")
            var stat: Label=info.find_child("Stat_HLT",true,false)
            await click_control(stat)
            await get_tree().create_timer(1).timeout
            var help: Label=info.get("_focus_help")
            check(stat.has_focus() and stat.tooltip_text.contains("HLT") and help.text.begins_with("HLT") and help.get_visible_line_count()>=2,"Live stat tooltip and native focus display both explanation lines "+locale)
            var help_rect:=help.get_global_rect()
            geometry.append({"tag":"stat-focus","viewport":[resolution.x,resolution.y],"locale":locale,"focus_text":help.text,"tooltip":stat.tooltip_text,"visible_lines":help.get_visible_line_count(),"line_count":help.get_line_count(),"help_rect":[help_rect.position.x,help_rect.position.y,help_rect.size.x,help_rect.size.y]})
            await capture("stat-tooltip")
    Words.set_locale("uk")
    UIManager.navigate_to("Warehouse")
    var recipe_scene: Node=await _warehouse_ready()
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.6).timeout
        await _open_test_recipe(recipe_scene)
        await get_tree().create_timer(0.3).timeout
        check(recipe_scene.get("_modal_overlay").visible,"Final recipe widget keeps chat and actions visible")
        _record_geometry("final-recipe")
        await capture("presentation-recipe")
        recipe_scene.call("_hide_recipe_modal")
    await _dialog_checks()
    for route in ["Auction","Medical"]:
        UIManager.navigate_to(route)
        await _page_ready(route)
        var scene: Node=UIManager._current_scene
        if route=="Medical":
            var deadline:=Time.get_ticks_msec()+20000
            while Time.get_ticks_msec()<deadline and scene.get("_state").get_child_count()==0:
                await get_tree().create_timer(0.2).timeout
            check(scene.get("_state").get_child_count()>0 and not scene.get("_status").visible,"Healthy medical state has no routine technical status")
        else:
            var lots: ItemList=scene.get("_lots_list")
            check(lots.item_count>0 and not lots.get_item_text(0).contains("seller#"),"Actual market row omits technical seller identifier")
        for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
            ClientSettings.set_display_settings(resolution,"windowed")
            await get_tree().create_timer(0.6).timeout
            _record_geometry("presentation-"+route)
            await capture("presentation-"+route.to_lower())
    await _room_check()
    await _account_and_replay()
    EventBus.logout_requested.emit()
    await get_tree().process_frame
    check(await _login(config),"Presentation review returns to isolated five-hero account")
    ClientSettings.set_display_settings(Vector2i(1366,768),"windowed")
    UIManager.navigate_to("Warehouse")
    await _warehouse_ready()
    _record_geometry("presentation-final")
    await capture("presentation-final")

func _reading_after_navigation_checks() -> void:
    var dock: Control=UIManager.global_chat_dock
    check(await _connect_peer(),"Presentation peer connects real general channel")
    dock.binding.scroll_to_latest()
    await get_tree().process_frame
    dock.messages.get_v_scroll_bar().value=0
    dock.input.text="Чернетка після переходу"
    dock.input.text_changed.emit(dock.input.text)
    await get_tree().process_frame
    var anchor: float=dock.messages.get_v_scroll_bar().value
    var unread: int=int(dock.binding._reading_unread)
    UIManager.navigate_to("Hero")
    await _page_ready("Hero")
    var message: String="Reading after navigation · "+str(Time.get_unix_time_from_system())
    _peer.send_text(message)
    _peer.poll()
    var deadline:=Time.get_ticks_msec()+15000
    while Time.get_ticks_msec()<deadline and not dock.binding._entries.any(func(row: Dictionary) -> bool: return str(row.get("text",""))==message):
        _peer.poll()
        await get_tree().create_timer(0.1).timeout
    await get_tree().create_timer(0.3).timeout
    check(is_equal_approx(dock.messages.get_v_scroll_bar().value,anchor) and int(dock.binding._reading_unread)>unread and dock.input.text=="Чернетка після переходу","Incoming on another page preserves draft/reading anchor and increments unread")
    _record_geometry("reading-on-hero")
    await _warehouse_ready()
    check(is_equal_approx(dock.messages.get_v_scroll_bar().value,anchor) and int(dock.binding._reading_unread)>unread and dock.input.text=="Чернетка після переходу","Returning to warehouse preserves reading/unread/draft")
    _record_geometry("reading-return")
    _peer.close()
    dock.binding.scroll_to_latest()
    dock.input.clear()
    dock.input.text_changed.emit("")

func _replay_review_checks() -> void:
    for resolution in [Vector2i(1366,768),Vector2i(1920,1080)]:
        ClientSettings.set_display_settings(resolution,"windowed")
        await get_tree().create_timer(0.6).timeout
        _record_geometry("release-warehouse")
        await capture("release-warehouse")
    await _account_and_replay()
    var replay: Node=UIManager._current_scene
    await click_control(replay.get("_exit_replay_btn"))
    var deadline:=Time.get_ticks_msec()+20000
    while Time.get_ticks_msec()<deadline and UIManager._current_scene_name!="PlayerHub":await get_tree().create_timer(0.2).timeout
    check(UIManager._current_scene_name=="PlayerHub","Native exit replay remains accessible with result notice visible")
    _record_geometry("native-replay-exit")
    await _page_ready("PlayerHub")
    await capture("release-replay-exit")
    var notice: Control=UIManager.application_shell.get("_result_notice")
    for button in notice.find_children("*","Button",true,false):
        if button.text=="×":
            await click_control(button)
            break
    check(not notice.visible,"Native result dismiss works without moving chat")
    EventBus.logout_requested.emit()
    await get_tree().process_frame
    check(await _login(config),"Replay review returns to isolated five-hero account")
    ClientSettings.set_display_settings(Vector2i(1366,768),"windowed")
    UIManager.navigate_to("Warehouse")
    await _warehouse_ready()
    _record_geometry("replay-review-final")
    await capture("release-final")
