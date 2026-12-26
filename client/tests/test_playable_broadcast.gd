extends Node
## Headless UI fixture only. No HTTP, DB, new battle or graphical qualification.
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
const Language := preload("res://scripts/arena/ArenaText.gd")
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Registry := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")

class ReplayFixture extends "res://scenes/debug/CombatReplayScene.gd":
	func _bootstrap_replay_source() -> void:
		pass # Fixture injection below, never a persisted-replay HTTP request.

var _checks := 0
var _failures: Array[String] = []
var _observations: Array[Dictionary] = []

func _ready() -> void:
	_run.call_deferred()

func _check(value: bool, description: String) -> void:
	_checks += 1
	if not value:
		_failures.append(description)
		push_error(description)

func _package() -> Dictionary:
	var manifest: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://debug_fixtures/combat_replay/sample_manifest.json"))
	var events: Array = JSON.parse_string(FileAccess.get_file_as_string("res://debug_fixtures/combat_replay/sample_events.json"))
	# The historical sample predates arena checksums. Pin this new UI fixture
	# to the actual registered local definition instead of weakening the loader.
	var arena := Registry.new().load_local_arena_definition("arena_skirmish_v2")
	_check(bool(arena.get("ok", false)), "actual registered arena definition validates")
	for key: String in ["arena_id", "arena_version"]:
		manifest[key] = arena[key]
		manifest.initial_state[key] = arena[key]
	manifest["arena_checksum"] = arena.checksum
	manifest.initial_state["arena_checksum"] = arena.checksum
	for event: Dictionary in events:
		if str(event.get("event_type")) == "BATTLE_STARTED":
			event.payload["arena_id"] = arena.arena_id
			event.payload["arena_version"] = arena.arena_version
			event.payload["arena_checksum"] = arena.checksum
	# Explicit canonical UI fixture: replace three visual-only stamina events
	# with supported event shapes to exercise every highlight type. These are
	# not recorded outcomes from a newly executed or server-persisted battle.
	var kinds: Array[String] = ["KNOCKDOWN", "PARRY", "GUARD_BREAK"]
	var used := 0
	for index in range(events.size()):
		if used < kinds.size() and str(events[index].get("event_type")) == "STAMINA_SPENT":
			events[index] = events[index].duplicate(true)
			events[index]["event_type"] = kinds[used]
			events[index]["actor_combatant_id"] = "a0"
			events[index]["target_ids"] = ["b0"]
			events[index]["payload"] = {"target_id": "b0", "posture_after": 0, "downed_until_tick": int(events[index]["tick"]) + 1}
			used += 1
	_check(used == 3, "canonical UI fixture contains three supported additional marker shapes")
	return Loader.new().load_replay_package(manifest, events, [])

func _state(controller: Node) -> Dictionary:
	var snapshot: Dictionary = controller._build_state_snapshot()
	return {"combatants": snapshot.combatants.duplicate(true), "battle_state": snapshot.battle_state.duplicate(true), "event_index": snapshot.current_event_index}

func _inside(control: Control, bounds: Rect2) -> bool:
	var rect := control.get_global_rect()
	return rect.size.x > 0 and rect.size.y > 0 and bounds.grow(1).encloses(rect)

func _run() -> void:
	AppState.clear_tokens()
	AppState.set_user({})
	var replay := _package()
	_check(bool(replay.get("ok", false)), "production loader accepts canonical debug UI fixture")
	if not replay.get("ok", false):
		_finish()
		return
	var fixture_before := JSON.stringify(replay)
	for locale: String in ["en", "uk", "pl"]:
		Language.locale = locale
		for resolution: Vector2i in [Vector2i(1024, 768), Vector2i(1280, 720), Vector2i(1366, 768), Vector2i(1920, 1080)]:
			get_tree().root.size = resolution
			get_tree().root.content_scale_size = resolution
			var scene: Control = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
			scene.set_script(ReplayFixture)
			add_child(scene)
			scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
			# This test Node has no layout; the packed production scene receives
			# the real viewport size, as it does under Main's viewport Control.
			scene.size = Vector2(resolution)
			await get_tree().process_frame
			await get_tree().process_frame
			scene.inject_replay_package(replay)
			var controller: Node = scene._controller
			controller.set_process(false)
			var panel: Control = scene._debug_panel
			await get_tree().process_frame
			await get_tree().process_frame
			var prefix := "%s %dx%d" % [locale, resolution.x, resolution.y]
			_check(scene._arena_surface.get_node("ArenaSubtitle").text == Words.text("Persisted battle replay · recorded server events"), prefix + " explicitly labels recorded replay")
			_check(not panel._advanced and panel._next_event_btn.visible, prefix + " Step is visible by default")
			_check(panel._next_event_btn.text == Words.text("Step"), prefix + " Step localized")
			var initial := _state(controller)
			panel._next_event_btn.pressed.emit()
			_check(controller._applied_event_count == 1, prefix + " actual Step button applies exactly one event")
			controller.seek_to_event_index(replay.events.size() - 1)
			var final_state := _state(controller)
			controller.seek_to_event_index(2)
			controller.seek_to_event_index(replay.events.size() - 1)
			_check(_state(controller) == final_state, prefix + " backward/forward seek restores exact actors and battle state")
			panel._reset_btn.pressed.emit()
			_check(_state(controller) == initial, prefix + " real Restart button restores exact initial state")
			var seen: Dictionary = {}
			for index in range(1, panel._highlights.item_count):
				var recorded_index := int(panel._highlights.get_item_metadata(index))
				var kind := str(replay.events[recorded_index].event_type)
				panel._highlights.item_selected.emit(index)
				_check(controller._last_event_index == recorded_index and str(controller._last_event.event_type) == kind, prefix + " highlight seeks recorded index " + str(recorded_index))
				seen[kind] = true
			for kind: String in ["KNOCKDOWN", "PARRY", "GUARD_BREAK", "DEATH", "SKILL_CAST_START", "BATTLE_ENDED"]:
				_check(seen.has(kind), prefix + " marker uses fixture event type " + kind)
			var camera: OptionButton = panel.find_child("ReplayCameraPreset", true, false)
			_check(camera != null and camera.item_count == 3, prefix + " three camera presets available")
			var before_camera := _state(controller)
			for index in range(3):
				camera.item_selected.emit(index)
				_check(_state(controller) == before_camera, prefix + " camera preset preserves replay state " + str(index))
			_check(scene._broadcast_sponsors.size() == 3, prefix + " perimeter/wall/overlay surfaces exist")
			var codes: Array[String] = []
			for sponsor: Node in scene._broadcast_sponsors:
				codes.append(sponsor.placement_code)
				_check(sponsor.room_id.is_empty() and sponsor._payload.is_empty(), prefix + " neutral venue needs no authenticated API")
			_check(codes == ["arena_perimeter", "arena_wall", "replay_overlay"], prefix + " placement identities")
			var viewport := Rect2(Vector2.ZERO, Vector2(resolution))
			var sidebar: Control = scene.get_node("MainMargin/MainRow/SidebarPanel")
			_check(_inside(sidebar, viewport), prefix + " sidebar fits viewport")
			_check(_inside(scene._arena_surface, viewport), prefix + " arena fits viewport")
			var scroll: ScrollContainer = sidebar.find_child("ReplaySidebarScroll", true, false)
			for control: Control in [panel._play_pause_btn, panel._next_event_btn, panel._reset_btn, panel._timeline, panel._highlights, camera]:
				scroll.ensure_control_visible(control)
				await get_tree().process_frame
				_check(_inside(control, scroll.get_global_rect()) and _inside(control, viewport), prefix + " readable primary control " + control.name)
			_observations.append({"locale": locale, "width": resolution.x, "height": resolution.y, "events": replay.events.size(), "highlight_count": panel._highlights.item_count - 1, "sidebar_rect": str(sidebar.get_global_rect()), "arena_rect": str(scene._arena_surface.get_global_rect())})
			remove_child(scene)
			scene.queue_free()
			await get_tree().process_frame
	_check(JSON.stringify(replay) == fixture_before, "all locale/geometry/control actions preserve supplied replay package")
	_finish()

func _finish() -> void:
	var result := {"checks": _checks, "failures": _failures, "passed": _failures.is_empty(), "observations": _observations, "fixture_scope": "Explicit canonical debug UI fixture, not newly persisted server combat", "graphical_acceptance": false, "database_connections": 0, "http_requests_intended": 0}
	var output := OS.get_environment("ARENA_BROADCAST_TEST_OUTPUT")
	if not output.is_empty():
		var stream := FileAccess.open(output, FileAccess.WRITE)
		if stream != null:
			stream.store_string(JSON.stringify(result, "  "))
	print("[PlayableBroadcastUI] %d checks, %d failures" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)
