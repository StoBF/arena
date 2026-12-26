extends "res://tests/local_arena_player.gd"
## Scripted controls on the real mounted scenes. No calls to room/queue handlers.
var output := OS.get_environment("ARENA_CAPTURE_DIR")
var side := OS.get_environment("ARENA_SIDE")
var action := OS.get_environment("ARENA_ACTION")
var steps: Array = []
var hero_ids: Array = []
var rid := 0
var battle := ""
var iteration := 0
var done := false
var last_check := 0
var frames: Array[int] = []
var previous_frame := 0
var watching := false
var previous_tick := -1
var slow_frames: Array = []
var submitted_at := 0
var drawn_at := 0

var transports: Array = []

func observed_node(n: Node) -> void:
    if n is HTTPRequest and n.get_script()==preload("res://scripts/ui/experience/PresentationHttpRequest.gd"):
        var http: HTTPRequest = n
        var sample := {"start_ms":Time.get_ticks_msec(),"timeout":http.timeout,"threaded":http.use_threads,"on":str(ui.get("_current_scene_name")) if is_instance_valid(ui) else ""}
        transports.append(sample)
        var ref := weakref(http) as WeakRef
        http.request_completed.connect(func(result: int, code: int, _headers: PackedStringArray, _bytes: PackedByteArray):
            sample["end_ms"]=Time.get_ticks_msec()
            sample["result"]=result
            sample["status"]=code
            var request: Node=ref.get_ref()
            if is_instance_valid(request):
                sample["callback"]=str(request.get("_context").get("callback",""))
            print("[BoardQA] ",JSON.stringify(sample))
        )

func _initialize() -> void:
    node_added.connect(observed_node)
    RenderingServer.frame_pre_draw.connect(func(): submitted_at=Time.get_ticks_msec())
    RenderingServer.frame_post_draw.connect(func(): drawn_at=Time.get_ticks_msec())
    super._initialize()

var reqs := {}
var last_trace := 0

func _process(_delta: float) -> bool:
    if is_instance_valid(network) and Time.get_ticks_msec()-last_trace>200:
        last_trace=Time.get_ticks_msec()
        for rid_now in network.get("_active_requests"):
            var q: Dictionary=network.get("_active_requests")[rid_now]
            if str(q.endpoint).begins_with("/heroes") or str(q.endpoint).begins_with("/battle/") or str(q.endpoint).begins_with("/combat-replays/"):
                var client: HTTPRequest=network.get_node_or_null("HTTPRequest_%s"%rid_now)
                if client:
                    var state=[client.get_http_client_status(),client.get_body_size(),client.get_downloaded_bytes()]
                    if reqs.get(rid_now)!=state:
                        reqs[rid_now]=state
                        print("[ArenaTransport] ",rid_now," ",str(q.endpoint).get_slice("?",0)," ",Time.get_ticks_msec()-int(q.started_msec)," ",state)
    if watching and is_instance_valid(ui) and scene_is("CombatReplay"):
        var now := Time.get_ticks_msec()
        var runtime: Node = page().get("_controller")
        var tick: int = int(runtime.get("_current_tick")) if is_instance_valid(runtime) else -1
        if previous_frame > 0:
            var delta := now - previous_frame
            frames.append(delta)
            if delta > 100:
                slow_frames.append({"ms":delta,"from":previous_tick,"to":tick,"end_us":Time.get_unix_time_from_system()*1000000,
                    "frame_start_to_pre_ms":submitted_at-previous_frame,"draw_ms":drawn_at-submitted_at,
                    "after_post_ms":now-drawn_at,"controller":runtime.get("_profile_last_frame") if runtime else {}})
        previous_tick = tick
        previous_frame=now
    if not failed and not done and Time.get_ticks_msec()-last_check > 1000:
        last_check = Time.get_ticks_msec()
        if FileAccess.file_exists(output.path_join("abort")):
            fail("peer ended or QA stopped")
    return false

func save(stage: String, data: Dictionary = {}) -> void:
    var row := {"stage":stage,"ms":Time.get_ticks_msec(),"scene":str(ui.get("_current_scene_name")) if is_instance_valid(ui) else "",
        "room":rid,"battle":battle,"iteration":iteration,"data":data}
    steps.append(row)
    print("[PlayQA] ", stage, " ", rid, " ", battle)
    var f := FileAccess.open(output.path_join(side+".json"),FileAccess.WRITE)
    f.store_string(JSON.stringify({"side":side,"scenario":mode,"action":action,"hero_ids":hero_ids,"steps":steps,"transports":transports,"success":done,
        "renderer":RenderingServer.get_video_adapter_name(),"window":[root.size.x,root.size.y]}, "  "))
    f.close()

func shot(label: String) -> void:
    await process_frame
    await RenderingServer.frame_post_draw
    var image := root.get_texture().get_image()
    var file := "%s-%d-%s.png" % [side,iteration,label]
    if image == null or image.save_png(output.path_join(file)) != OK:
        fail("Capture failed: "+label)
        return
    save("capture",{"label":label,"file":file,"size":[image.get_width(),image.get_height()]})

func fail(reason: String) -> void:
    if failed:return
    failed = true
    save("failure",{"error":reason})
    push_error("[PlayQA] "+reason)
    if is_instance_valid(root):
        var img := root.get_texture().get_image()
        if img != null:img.save_png(output.path_join(side+"-failure.png"))
    quit(2)

func avail(n: Node) -> bool:
    return is_instance_valid(n) and n.is_visible_in_tree() and not n.disabled

func hud_control(key: String) -> Node:
    if page()==null:return null
    return page().find_child(key,true,false)

func press(button: BaseButton) -> bool:
    if not avail(button):
        fail("button unavailable")
        return false
    save("press",{"name":button.name,"rect":str(button.get_global_rect())})
    button.pressed.emit()
    return true

func hub_ready() -> void:
    if OS.get_environment("ARENA_CAPTURE_SIZE")=="1920x1080":
        root.get_node("ClientSettings").set_display_settings(Vector2i(1920,1080),"borderless")
        await process_frame
        root.size=Vector2i(1920,1080)
        await process_frame
    if OS.get_environment("ARENA_PROBE_VSYNC")=="off":
        DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
    save("hub",{"user_id":app.user_id(),"vsync":DisplayServer.window_get_vsync_mode()})
    await super.hub_ready()

func arena_opened() -> void:
    save("arena")
    if action=="resume":
        if not await until(func():return avail(hud_control("ArenaResumeBtn")),100000):
            fail("resume unavailable")
            return
        press(hud_control("ArenaResumeBtn"))
        if mode=="five_v_five":
            if not await until(func():return playback_ready() or (scene_is("Arena") and (avail(hud_control("ReadyBtn")) or page().get("_result_loaded"))),120000):
                fail("reconnected but could not confirm lineup")
                return
            if scene_is("Arena") and avail(hud_control("ReadyBtn")):
                rid = int(page().get("_selected_room_id"))
                await shot("preparation")
                if not page().get("_is_ready"):
                    press(hud_control("ReadyBtn"))
        await watch()
        return
    await super.arena_opened()
    await play_round()

func play_round() -> void:
    var count := 5 if mode=="five_v_five" else 1
    if not await until(func():
        var panel: Node=page().get("_lobby")
        return panel!=null and panel.is_visible_in_tree() and panel.hero_list.item_count>=count and avail(panel.approach) and not panel.busy,75000):
        fail("lobby roster or approach unavailable")
        return
    var lobby: Node=page().get("_lobby")
    var heroes: ItemList=lobby.hero_list
    hero_ids=[]
    var order: OptionButton=lobby.approach
    var selected:=1 if (side=="B")!=(iteration>0) else 0
    order.select(selected)
    order.item_selected.emit(selected)
    await process_frame
    for i in heroes.item_count:
        if heroes.is_item_disabled(i):continue
        heroes.select(i,count==1)
        if count==1:heroes.item_selected.emit(i)
        else:heroes.multi_selected.emit(i,true)
        hero_ids.append(int(heroes.get_item_metadata(i)))
        if hero_ids.size()==count:break
    if hero_ids.size()!=count:
        fail("not enough eligible heroes")
        return
    save("selected",{"heroes":hero_ids.duplicate(),"approach":order.get_item_metadata(selected)})
    await shot("selection")
    if count==1:
        if side=="B":await create_timer(2.0).timeout
        if not press(lobby.find_button):return
    else:
        if not press(page().get_node("%CreateRoomBtn")):return
    if not await until(func():return scene_is("Arena") and int(page().get("_selected_room_id"))>0,300000):
        fail("no room after admission")
        return
    rid=int(page().get("_selected_room_id"))
    save("room",{"status":str(page().get("_current_room").get("status"))})
    if count==5:
        if not await until(func():return avail(page().get_node("%ReadyBtn")) and page().get("_current_room").get("status")=="planning",200000):
            fail("Ready unavailable")
            return
        await shot("preparation")
        if action=="geometry":
            var toggle: Button = hud_control("ExpandTactics")
            if not avail(toggle):
                fail("missing tactics expansion")
                return
            toggle.button_pressed=true
            await process_frame
            await shot("orders")
            var ready: Button=page().get_node("%ReadyBtn")
            if not ready.is_visible_in_tree() or ready.get_global_rect().end.y>root.size.y:
                fail("Ready clipped under expanded orders")
                return
            toggle.button_pressed=false
            await process_frame
        if not press(page().get_node("%ReadyBtn")):return
    else:
        await shot("queue")
    await watch()

func playback_ready() -> bool:
    if not scene_is("CombatReplay"):return false
    var ctrl: Node=page().get("_controller")
    return is_instance_valid(ctrl) and ctrl.get("_replay_package").get("ok",false) and ctrl.get("_events").size()>0 and not is_instance_valid(hud_control("ReplayLoadingCover"))

func watch() -> void:
    if not await until(playback_ready,950000):
        fail("authorized playback not reached")
        return
    var ctrl: Node=page().get("_controller")
    var pkg: Dictionary=ctrl.get("_replay_package")
    var manifest: Dictionary=pkg.get("manifest",{})
    var events: Array=ctrl.get("_events")
    var id:=str(manifest.get("battle_uuid",pkg.get("battle_uuid","")))
    var room:=int(manifest.get("room_id",0))
    if id.is_empty() or (rid>0 and room!=rid):
        fail("playback identity mismatch "+str(pkg.keys())+str(manifest.keys()))
        return
    rid=room
    battle=id
    var actors: Array=manifest.get("initial_state",{}).get("participants",[])
    save("playback",{"events":events.size(),"actors":actors.map(func(x):return x.hero_id),"autoplay":ctrl.get("_is_playing")})
    if not await until(func():return bool(ctrl.get("_is_playing")),4000):
        fail("autoplay disabled")
        return
    var target:=0
    var quality:=-1
    for i in events.size():
        var e: Dictionary=events[i]
        if e.event_type not in ["PERFECT_BLOCK","PARRY","BLOCK","DAMAGE"]:continue
        var cue: Dictionary=e.payload.get("arena_tactic",{})
        var score:=0
        if not cue.is_empty():score+=3
        if e.event_type in ["PERFECT_BLOCK","PARRY"]:score+=1
        if mode=="five_v_five" and cue.get("reason") in ["screen_ally","cover_threat","exploit_opening"]:score+=7
        if score>quality:
            target=i
            quality=score
    var item: Dictionary=events[target]
    var tick:=int(item.tick)
    ctrl.pause()
    var begin:=target
    while begin>0 and int(events[begin].tick)>tick-5:begin-=1
    ctrl.seek_to_event_index(begin)
    ctrl.play()
    if not await until(func():return int(ctrl.get("_last_event_index"))>=target,30000):
        fail("no contact rendered")
        return
    ctrl.pause()
    var last:=target
    while last+1<events.size() and int(events[last+1].tick)==tick:last+=1
    if int(ctrl.get("_current_tick"))!=tick:ctrl.seek_to_event_index(last)
    save("contact",{"tick":ctrl.get("_current_tick"),"seq":item.seq,"event_tick":tick,"kind":item.event_type,
        "reason":item.payload.get("arena_tactic",{}).get("reason",""),"index":ctrl.get("_last_event_index")})
    await shot("contact")
    ctrl.seek_to_event_index(0)
    ctrl.seek_to_event_index(last)
    if int(ctrl.get("_last_event_index"))!=last:
        fail("seek index mismatch")
        return
    save("seek",{"tick":ctrl.get("_current_tick"),"index":last})
    if (side=="A" or OS.get_environment("ARENA_PAIR_PLAY")=="yes") and mode=="one_v_one" and iteration==0:
        ctrl.seek_to_event_index(0)
        if OS.get_environment("ARENA_NORMAL_SPEED")!="yes":
            ctrl.set_replay_speed(3.0)
        save("natural_start", {"speed":ctrl.get("_replay_speed")})
        watching=true
        ctrl.play()
        if not await until(func():return scene_is("Arena"),180000):
            fail("natural end did not restore Arena")
            return
        watching=false
        frames.sort()
        if not frames.is_empty():
            save("natural_end",{"n":frames.size(),"p95_ms":frames[floori(frames.size()*.95)],"max_ms":frames[-1],"stalls":slow_frames})
    elif not press(page().get_node("%ExitReplayBtn")):return
    await result_view()

func result_view() -> void:
    if not await until(func():return scene_is("Arena") and page().get_node("%ResultPanel").is_visible_in_tree(),100000):
        fail("no server result")
        return
    var result: Dictionary=page().get("_last_result_payload")
    if int(result.get("room_id",-1))!=rid or str(result.get("execution",{}).get("battle_uuid",""))!=battle:
        fail("result mismatch")
        return
    save("result",{"receipt":hud_control("BattleResultSummary").text,"winner":result.get("winner_team"),"view":result.get("viewer_outcome"),"title":page().get_node("%ResultTitle").text})
    if not await until(func():return avail(page().get_node("%OpenReplayBtn")),78000):
        fail("no replay button")
        return
    await shot("result")
    if not press(page().get_node("%OpenReplayBtn")):return
    if not await until(playback_ready,125000):
        fail("repeat playback not ready")
        return
    var ctrl: Node=page().get("_controller")
    var replay: Dictionary=ctrl.get("_replay_package")
    if str(replay.get("manifest",{}).get("battle_uuid",""))!=battle:
        fail("different replay after reopen")
        return
    save("reopened",{"events":ctrl.get("_events").size()})
    await process_frame
    if not press(page().get_node("%ExitReplayBtn")):return
    if not await until(func():return scene_is("Arena") and page().get_node("%ResultPanel").is_visible_in_tree(),60000):
        fail("no result after reopen")
        return
    if action=="rematch" and iteration==0:
        if not press(page().get_node("%BackToArenaBtn")):return
        iteration+=1
        rid=0
        battle=""
        await process_frame
        await play_round()
        return
    done=true
    save("done")
    await process_frame
    root.close_requested.emit()
