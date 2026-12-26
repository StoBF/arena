extends Node
class DelayedRoster extends "res://autoload/HeroManager.gd":
    signal release
    func _request_page(_offset: int) -> Dictionary:
        await release
        return {"ok":true,"total":2,"items":[{"id":1,"owner_id":71},{"id":2,"owner_id":71}]}
class LocalResults extends "res://autoload/ChatManager.gd":
    func _ready() -> void:
        set_process(false)

var failures: Array[String] = []
var checks := 0
func check(value: bool, message: String) -> void:
    checks += 1
    if not value:
        failures.append(message)
        push_error(message)
func _ready() -> void:
    call_deferred("_run")
func _run() -> void:
    AppState.set_user({"id":71})
    var roster := DelayedRoster.new()
    add_child(roster)
    roster._heroes=[{"id":1,"owner_id":71},{"id":2,"owner_id":71}]
    AppState.set_active_hero_id(1)
    roster.load_heroes()
    roster.apply_deleted_hero(1)
    roster.release.emit()
    await get_tree().process_frame
    check(roster.find_hero(1).is_empty() and AppState.active_hero_id()==2,"Delayed pre-delete roster cannot resurrect selected hero")
    roster.apply_deleted_hero(2)
    check(roster.get_heroes().is_empty() and AppState.active_hero_id()==0,"Deleting last hero clears selection")
    roster.apply_restored_hero({"id":2,"owner_id":71,"name":"Restored"})
    check(not roster.find_hero(2).is_empty() and AppState.active_hero_id()==2,"Restoration immediately restores cache and selection")
    var manager := LocalResults.new()
    add_child(manager)
    var old_audio := ClientSettings.result_sounds_enabled()
    var old_mute := AudioServer.is_bus_mute(0)
    AudioServer.set_bus_mute(0,false)
    ClientSettings.set_result_sounds_enabled(false)
    var message := {"text":"[url=untrusted]player text[/url]","system_metadata":{"kind":"battle_result","event_id":"unit-result-disabled","room_id":1,"outcome":"victory"}}
    check(manager._accept_system_message(message,true) and manager._result_audio==null,"Disabled result audio suppresses sound")
    ClientSettings.set_result_sounds_enabled(true)
    check(not manager._accept_system_message(message,true) and manager._result_audio==null,"Replayed old result stays silent after audio is enabled")
    message.system_metadata.event_id="unit-result-new"
    check(manager._accept_system_message(message,true) and manager._result_audio!=null,"New victory creates real result audio stream")
    var stream_id := manager._result_audio.stream.get_instance_id()
    check(not manager._accept_system_message(message,false) and manager._result_audio.stream.get_instance_id()==stream_id,"HTTP/WS duplicate neither repeats message nor restarts audio")
    AudioServer.set_bus_mute(0,true)
    message.system_metadata.event_id="unit-result-muted"
    manager._accept_system_message(message,true)
    check(manager._result_audio.stream.get_instance_id()==stream_id,"Master mute suppresses new result sound")
    AudioServer.set_bus_mute(0,old_mute)
    ClientSettings.set_result_sounds_enabled(old_audio)
    roster.queue_free()
    manager.queue_free()
    AppState.clear_tokens()
    await get_tree().process_frame
    print("[DurableResultsHeroRemovalTest] checks=%d failures=%d" % [checks,failures.size()])
    get_tree().quit(0 if failures.is_empty() else 1)
