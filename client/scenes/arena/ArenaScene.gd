extends Control

const CombatReplayLaunchResolverScript := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd")
const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")

enum ArenaState {
	MODE_SELECTION,
	ROOM_LIST,
	ROOM_VIEW,
	MATCH_IN_PROGRESS,
	RESULT_SCREEN
}

# UI Node References - Top Bar
@onready var _settings_btn: Button = %SettingsBtn
@onready var _auction_btn: Button = %AuctionBtn
@onready var _generate_btn: Button = %GenerateBtn
@onready var _arena_btn: Button = %ArenaBtn
@onready var _hero_btn: Button = %HeroBtn
@onready var _warehouse_btn: Button = %WarehouseBtn
@onready var _money_label: Label = %MoneyLabel
@onready var _logout_btn: Button = %LogoutBtn
@onready var _exit_btn: Button = %ExitBtn

# State Panels
@onready var _mode_selection_panel: VBoxContainer = %ModeSelectionPanel
@onready var _room_list_panel: VBoxContainer = %RoomListPanel
@onready var _room_view_panel: HBoxContainer = %RoomViewPanel
@onready var _match_panel: VBoxContainer = %MatchPanel
@onready var _result_panel: VBoxContainer = %ResultPanel

# Mode Selection
@onready var _one_vs_one_btn: Button = %OneVsOneBtn
@onready var _five_vs_five_btn: Button = %FiveVsFiveBtn
@onready var _raid_boss_btn: Button = %RaidBossBtn

# Room List
@onready var _room_list: ItemList = %RoomList
@onready var _create_room_btn: Button = %CreateRoomBtn
@onready var _join_room_btn: Button = %JoinRoomBtn
@onready var _refresh_rooms_btn: Button = %RefreshRoomsBtn
@onready var _back_to_mode_btn: Button = %BackToModeBtn

# Room View - Left Panel (Hero Selection)
@onready var _hero_list: ItemList = %HeroList
@onready var _selected_hero_label: Label = %SelectedHeroLabel

# Room View - Center Panel
@onready var _room_status_label: Label = %RoomStatusLabel
@onready var _player_preview: PanelContainer = %PlayerPreview
@onready var _player_portrait: ColorRect = %PlayerPortrait
@onready var _player_name_label: Label = %PlayerNameLabel
@onready var _vs_label: Label = %VSLabel
@onready var _opponent_preview: PanelContainer = %OpponentPreview
@onready var _opponent_portrait: ColorRect = %OpponentPortrait
@onready var _opponent_name_label: Label = %OpponentNameLabel
@onready var _ready_btn: Button = %ReadyBtn
@onready var _leave_room_btn: Button = %LeaveRoomBtn

# Room View - Right Panel
@onready var _room_id_label: Label = %RoomIdLabel
@onready var _room_status_detail_label: Label = %RoomStatusDetailLabel
@onready var _opponent_status_label: Label = %OpponentStatusLabel
@onready var _opponent_hero_label: Label = %OpponentHeroLabel
@onready var _chat_messages: RichTextLabel = %ChatMessages
@onready var _chat_input: LineEdit = %ChatInput
@onready var _room_tab_btn: Button = %RoomTabBtn

# Match Panel
@onready var _match_status: Label = %MatchStatus
@onready var _progress_bar: ProgressBar = %ProgressBar

# Result Panel
@onready var _result_title: Label = %ResultTitle
@onready var _result_details: Label = %ResultDetails
@onready var _open_replay_btn: Button = %OpenReplayBtn
@onready var _back_to_arena_btn: Button = %BackToArenaBtn

# State Variables
var _current_state: ArenaState = ArenaState.MODE_SELECTION
var _heroes: Array[Dictionary] = []
var _selected_hero_id: String = ""
var _selected_room_id: int = 0
var _current_room: Dictionary = {}
var _rooms: Array[Dictionary] = []
var _last_result_payload: Dictionary = {}
var _replay_launch_available: bool = false
var _backend_replay_available: bool = false
var _replay_unavailable_reason: String = "Replay availability has not been checked."
var _is_ready: bool = false
var _opponent_ready: bool = false
var _current_chat_channel: String = "general"
var _replay_launch_resolver: CombatReplayLaunchResolverScript = CombatReplayLaunchResolverScript.new()
var _match_check_timer: Timer = null
var _room_list_refresh_timer: Timer = null
var _room_refresh_timer: Timer = null
var _signals_connected: bool = false
var _room_ws: WebSocketPeer = null
var _room_ws_connected: bool = false
var _room_ws_room_id: int = 0
var _room_chat_seen_ids: Dictionary = {}
var _player_card_hero_visual: Node3D = null
var _opponent_card_hero_visual: Node3D = null
var _simulation_started_handled: bool = false
var _battle_complete_handled: bool = false
var _result_fetch_in_progress: bool = false
var _result_loaded: bool = false
var _state_rendered_once: bool = false
var _exit_requested: bool = false


func _ready() -> void:
	theme = ThemeController.grid_theme
	set_process(true)
	_connect_top_bar_pressed_handlers()
	_connect_bus()
	_setup_timers()
	_setup_hero_card_previews()
	await _refresh_user_and_money()
	HeroManager.load_heroes()
	_switch_chat_channel("general")
	_set_state(ArenaState.MODE_SELECTION)


func _connect_top_bar_pressed_handlers() -> void:
	if _signals_connected:
		return
	_signals_connected = true

	if _settings_btn and not _settings_btn.pressed.is_connected(_on_settings_pressed):
		_settings_btn.pressed.connect(_on_settings_pressed)
	if _auction_btn and not _auction_btn.pressed.is_connected(_on_auction_pressed):
		_auction_btn.pressed.connect(_on_auction_pressed)
	if _generate_btn and not _generate_btn.pressed.is_connected(_on_generate_pressed):
		_generate_btn.pressed.connect(_on_generate_pressed)
	if _arena_btn and not _arena_btn.pressed.is_connected(_on_arena_nav_pressed):
		_arena_btn.pressed.connect(_on_arena_nav_pressed)
	if _hero_btn and not _hero_btn.pressed.is_connected(_on_hero_pressed):
		_hero_btn.pressed.connect(_on_hero_pressed)
	if _warehouse_btn and not _warehouse_btn.pressed.is_connected(_on_warehouse_pressed):
		_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	if _logout_btn and not _logout_btn.pressed.is_connected(_on_logout_pressed):
		_logout_btn.pressed.connect(_on_logout_pressed)
	if _exit_btn and not _exit_btn.pressed.is_connected(_on_exit_pressed):
		_exit_btn.pressed.connect(_on_exit_pressed)
	if _exit_btn:
		_exit_btn.text = "Вийти"
		_exit_btn.tooltip_text = "Повернутись у кабінет гравця"


func _connect_bus() -> void:
	if HeroManager != null:
		if not HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
			HeroManager.heroes_loaded.connect(_on_heroes_loaded)
		if not HeroManager.hero_load_failed.is_connected(_on_heroes_failed):
			HeroManager.hero_load_failed.connect(_on_heroes_failed)
	if ChatManager != null and ChatManager.has_signal("message_received"):
		if not ChatManager.message_received.is_connected(_on_chat_message_received):
			ChatManager.message_received.connect(_on_chat_message_received)






func _setup_timers() -> void:
	# Match result polling timer
	_match_check_timer = Timer.new()
	_match_check_timer.wait_time = 2.0
	_match_check_timer.one_shot = false
	_match_check_timer.timeout.connect(_on_match_check_timer)
	add_child(_match_check_timer)

	# Room list auto-refresh timer (10 seconds)
	_room_list_refresh_timer = Timer.new()
	_room_list_refresh_timer.wait_time = 10.0
	_room_list_refresh_timer.one_shot = false
	_room_list_refresh_timer.timeout.connect(_on_room_list_refresh_timer)
	add_child(_room_list_refresh_timer)

	_room_refresh_timer = Timer.new()
	_room_refresh_timer.wait_time = 2.0
	_room_refresh_timer.one_shot = false
	_room_refresh_timer.timeout.connect(_on_room_refresh_timer)
	add_child(_room_refresh_timer)


func _on_room_list_refresh_timer() -> void:
	if _current_state == ArenaState.ROOM_LIST:
		print("[ARENA] Auto-refreshing room list...")
		_load_room_list()


func _on_room_refresh_timer() -> void:
	if _current_state != ArenaState.ROOM_VIEW:
		return
	if _selected_room_id <= 0:
		return
	if _room_ws == null:
		_connect_room_ws(_selected_room_id)
	_refresh_room_data()


func _set_state(new_state: ArenaState) -> void:
	if _current_state == new_state and _state_rendered_once:
		print("[ARENA] State transition suppressed: already %s" % _state_name(new_state))
		return
	print("[ARENA] State transition: %s -> %s" % [_state_name(_current_state), _state_name(new_state)])
	_current_state = new_state
	_state_rendered_once = true
	_render_state()


func _state_name(state: ArenaState) -> String:
	match state:
		ArenaState.MODE_SELECTION:
			return "MODE_SELECTION"
		ArenaState.ROOM_LIST:
			return "ROOM_LIST"
		ArenaState.ROOM_VIEW:
			return "ROOM_VIEW"
		ArenaState.MATCH_IN_PROGRESS:
			return "MATCH_IN_PROGRESS"
		ArenaState.RESULT_SCREEN:
			return "RESULT_SCREEN"
	return "UNKNOWN"


func _render_state() -> void:
	# Hide all panels first
	if _mode_selection_panel:
		_mode_selection_panel.visible = false
	if _room_list_panel:
		_room_list_panel.visible = false
	if _room_view_panel:
		_room_view_panel.visible = false
	if _match_panel:
		_match_panel.visible = false
	if _result_panel:
		_result_panel.visible = false

	# Show active panel based on state
	match _current_state:
		ArenaState.MODE_SELECTION:
			_disconnect_room_ws()
			if _room_list_refresh_timer:
				_room_list_refresh_timer.stop()
			if _room_refresh_timer:
				_room_refresh_timer.stop()
			if _match_check_timer:
				_match_check_timer.stop()
			if _mode_selection_panel:
				_mode_selection_panel.visible = true

		ArenaState.ROOM_LIST:
			_disconnect_room_ws()
			if _room_refresh_timer:
				_room_refresh_timer.stop()
			if _match_check_timer:
				_match_check_timer.stop()
			if _room_list_panel:
				_room_list_panel.visible = true
			_load_room_list()
			if _room_list_refresh_timer:
				_room_list_refresh_timer.start()

		ArenaState.ROOM_VIEW:
			if _room_list_refresh_timer:
				_room_list_refresh_timer.stop()
			if _match_check_timer:
				_match_check_timer.stop()
			if _room_view_panel:
				_room_view_panel.visible = true
			if _room_refresh_timer:
				_room_refresh_timer.start()
			print("[TACTICAL_ROOM] Entering room view room_id=%d status=%s" % [_selected_room_id, _current_room_status()])
			_switch_chat_channel("room")
			_connect_room_ws(_selected_room_id)
			_render_room_view()
			_refresh_room_data()

		ArenaState.MATCH_IN_PROGRESS:
			if _room_list_refresh_timer:
				_room_list_refresh_timer.stop()
			if _room_refresh_timer:
				_room_refresh_timer.stop()
			if _match_panel:
				_match_panel.visible = true
			_connect_room_ws(_selected_room_id)
			if _match_check_timer:
				_match_check_timer.start()

		ArenaState.RESULT_SCREEN:
			if _match_check_timer:
				_match_check_timer.stop()
			if _room_list_refresh_timer:
				_room_list_refresh_timer.stop()
			if _room_refresh_timer:
				_room_refresh_timer.stop()
			_disconnect_room_ws()
			if _result_panel:
				_result_panel.visible = true


func _process(_delta: float) -> void:
	_poll_room_ws()


func _exit_tree() -> void:
	if _match_check_timer:
		_match_check_timer.stop()
	if _room_list_refresh_timer:
		_room_list_refresh_timer.stop()
	if _room_refresh_timer:
		_room_refresh_timer.stop()
	_disconnect_room_ws()




func _render_heroes_in_list(raw: Array, list_node: ItemList) -> void:
	if list_node == null:
		return

	list_node.clear()
	_heroes.clear()

	var typed: Array[Dictionary] = []
	for h in raw:
		if h is Dictionary:
			typed.append(h as Dictionary)

	_heroes = typed

	if _heroes.is_empty():
		list_node.add_item("No heroes available.")
		list_node.set_item_disabled(0, true)
		_update_selected_hero_details({})
		return

	for hero: Dictionary in _heroes:
		var row_text: String = _hero_picker_row_text(hero)
		list_node.add_item(row_text)
		var row_index: int = list_node.item_count - 1
		list_node.set_item_tooltip(row_index, _hero_picker_tooltip(hero))
		var available: bool = bool(hero.get("available_for_gameplay", true))
		if not available:
			list_node.set_item_disabled(row_index, true)
			list_node.set_item_custom_fg_color(row_index, Palette.TEXT_MUTED)
		elif str(hero.get("id", "")) == _selected_hero_id:
			list_node.set_item_custom_bg_color(row_index, Color(0.08, 0.2, 0.38, 0.9))
	_update_selected_hero_details(_find_hero(_selected_hero_id))


func _load_room_list() -> void:
	if _room_list == null:
		return

	_room_list.clear()
	_room_list.add_item("Loading rooms...")
	_room_list.set_item_disabled(0, true)

	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOMS_LIST + "?mode=one_v_one&limit=50&offset=0")
	if not res.get("ok", false):
		_room_list.clear()
		_room_list.add_item("Failed to load rooms")
		_room_list.set_item_disabled(0, true)
		return

	var items: Array = _as_array(res.get("items", []))
	_rooms.clear()
	for it in items:
		if it is Dictionary:
			_rooms.append(it as Dictionary)

	_render_room_list()


func _render_room_list() -> void:
	if _room_list == null:
		return

	_room_list.clear()

	if _rooms.is_empty():
		_room_list.add_item("No active rooms. Create one!")
		_room_list.set_item_disabled(0, true)
		return

	for room: Dictionary in _rooms:
		var room_id: int = int(room.get("id", 0))
		var status: String = str(room.get("status", "unknown"))
		var team_a: Array = _as_array(room.get("team_a_ids", [])) if room.has("team_a_ids") else []
		var team_b: Array = _as_array(room.get("team_b_ids", [])) if room.has("team_b_ids") else []
		var player_count: int = team_a.size() + team_b.size()
		var text := "Room #%d | %s | %d/2 players" % [room_id, status, player_count]
		_room_list.add_item(text)


func _render_room_view() -> void:
	# Load heroes for selection
	if _hero_list:
		var cached_heroes: Array = HeroManager.get_heroes()
		if cached_heroes.is_empty():
			_hero_list.clear()
			_hero_list.add_item("Loading hero roster...")
			_hero_list.set_item_disabled(0, true)
			HeroManager.load_heroes()
		else:
			_render_heroes_in_list(cached_heroes, _hero_list)

	# Update room info
	if _room_id_label:
		_room_id_label.text = "Room: #%d" % _selected_room_id

	_update_room_status_display()
	_update_player_preview()
	_update_opponent_preview()


func _update_room_status_display() -> void:
	if _room_status_label == null or _room_status_detail_label == null:
		return

	var room_status: String = _current_room_status()
	var team_a: Array = _as_array(_current_room.get("team_a_ids", []))
	var team_b: Array = _as_array(_current_room.get("team_b_ids", []))
	var has_opponent: bool = (team_a.size() + team_b.size()) >= 2

	if room_status == "completed":
		_room_status_label.text = "Battle complete."
		_room_status_detail_label.text = "Status: Completed"
	elif room_status == "simulating":
		_room_status_label.text = "Simulation in progress..."
		_room_status_detail_label.text = "Status: Simulating"
	elif room_status == "cancelled":
		_room_status_label.text = "Room cancelled."
		_room_status_detail_label.text = "Status: Cancelled"
	elif room_status == "waiting":
		_room_status_label.text = "Waiting for opponent"
		_room_status_detail_label.text = "Status: Waiting | Roster editable | Ready unavailable until planning starts"
	elif room_status != "planning":
		_room_status_label.text = "Room state: %s" % room_status
		_room_status_detail_label.text = "Status: %s" % room_status.capitalize()
	elif not has_opponent:
		_room_status_label.text = "Waiting for opponent"
		_room_status_detail_label.text = "Status: Planning pending opponent roster"
	elif not _is_ready:
		_room_status_label.text = "Planning: select hero and press READY"
		_room_status_detail_label.text = "Status: Planning | Roster editable until ready"
	elif not _opponent_ready:
		_room_status_label.text = "Waiting for opponent to be ready..."
		_room_status_detail_label.text = "Status: Planning | Your roster locked"
	else:
		_room_status_label.text = "Both ready! Starting battle..."
		_room_status_detail_label.text = "Status: Starting"

	_update_ready_button_state()


func _update_player_preview() -> void:
	if _player_name_label == null or _player_portrait == null:
		return

	if _selected_hero_id != "":
		var hero: Dictionary = _find_hero(_selected_hero_id)
		if not hero.is_empty():
			_player_name_label.text = str(hero.get("name", "Hero"))
			_player_portrait.color = Color(0.1, 0.4, 0.2, 1)
			_set_card_hero(_player_card_hero_visual, hero, "a", true)
		else:
			_player_name_label.text = "Select Hero"
			_player_portrait.color = Color(0.1, 0.2, 0.3, 1)
			_set_card_hero(_player_card_hero_visual, {}, "a", false)
	else:
		_player_name_label.text = "Select Hero"
		_player_portrait.color = Color(0.1, 0.2, 0.3, 1)
		_set_card_hero(_player_card_hero_visual, {}, "a", false)


func _update_opponent_preview() -> void:
	if _opponent_name_label == null or _opponent_portrait == null:
		return

	var room: Dictionary = _current_room
	var my_id: int = AppState.user_id()
	var team_a: Array = _as_array(room.get("team_a_ids", []))
	var team_b: Array = _as_array(room.get("team_b_ids", []))

	# Find opponent
	var opponent_id: int = 0
	var opponent_in_team_a: bool = false

	for uid in team_a:
		if int(uid) != my_id:
			opponent_id = int(uid)
			opponent_in_team_a = true
			break

	if opponent_id == 0:
		for uid in team_b:
			if int(uid) != my_id:
				opponent_id = int(uid)
				break

	if opponent_id == 0:
		_opponent_name_label.text = "Waiting..."
		_opponent_portrait.color = Color(0.2, 0.1, 0.1, 1)
		_set_card_hero(_opponent_card_hero_visual, {}, "b", false)
		_opponent_ready = false
		if _opponent_status_label:
			_opponent_status_label.text = "Not joined"
		if _opponent_hero_label:
			_opponent_hero_label.text = "Hero: -"
	else:
		_opponent_name_label.text = "Opponent #%d" % opponent_id
		_opponent_portrait.color = Color(0.4, 0.1, 0.1, 1)

		# Check opponent hero
		var opponent_hero_ids: Array
		var opponent_hero_previews: Array
		if opponent_in_team_a:
			opponent_hero_ids = _as_array(room.get("team_a_hero_ids", []))
			opponent_hero_previews = _as_array(room.get("team_a_heroes", []))
		else:
			opponent_hero_ids = _as_array(room.get("team_b_hero_ids", []))
			opponent_hero_previews = _as_array(room.get("team_b_heroes", []))

		_opponent_ready = _is_other_participant_ready(room, opponent_id)
		if _opponent_status_label:
			_opponent_status_label.text = "Ready" if _opponent_ready else "Joined"

		if not opponent_hero_previews.is_empty() and opponent_hero_previews[0] is Dictionary:
			var opponent_hero: Dictionary = opponent_hero_previews[0] as Dictionary
			if _opponent_hero_label:
				_opponent_hero_label.text = "Hero: %s | %s | Gen %d" % [
					_hero_name(opponent_hero),
					_hero_role(opponent_hero),
					_hero_generation(opponent_hero),
				]
			_set_card_hero(_opponent_card_hero_visual, opponent_hero, "b", true)
		elif opponent_hero_ids.size() > 0:
			if _opponent_hero_label:
				_opponent_hero_label.text = "Hero: Selected"
			_set_card_hero(
				_opponent_card_hero_visual,
				{
					"id": int(opponent_hero_ids[0]),
					"name": "Opponent Hero",
					"team_id": "b",
				},
				"b",
				true
			)
		else:
			if _opponent_hero_label:
				_opponent_hero_label.text = "Hero: Not selected"
			_set_card_hero(_opponent_card_hero_visual, {}, "b", false)

	_update_ready_button_state()


func _start_match() -> void:
	print("[TACTICAL_ROOM] Final UI state transition room_id=%d -> MATCH_IN_PROGRESS" % _selected_room_id)
	_set_state(ArenaState.MATCH_IN_PROGRESS)


func _on_match_check_timer() -> void:
	if _current_state != ArenaState.MATCH_IN_PROGRESS:
		return

	if _selected_room_id <= 0:
		return

	# Poll for match result
	_check_match_result()


func _check_match_result() -> void:
	_fetch_room_result("match_timer")


func _show_result_screen(result: Dictionary) -> void:
	_last_result_payload = result.duplicate(true)
	var viewer_team: String = str(result.get("viewer_team", _viewer_team_code(_current_room))).to_lower()
	var winner_team: String = str(result.get("winner_team", "")).to_lower()
	var viewer_outcome: String = str(result.get("viewer_outcome", "")).to_lower()
	var is_victory: bool = viewer_outcome == "victory"
	var rewards_text: String = JSON.stringify(result.get("rewards", {}))
	if viewer_outcome == "":
		if winner_team == "" or winner_team == "draw" or winner_team == "none":
			viewer_outcome = "draw"
		elif winner_team == viewer_team:
			viewer_outcome = "victory"
			is_victory = true
		else:
			viewer_outcome = "defeat"

	if _result_title:
		if viewer_outcome == "draw":
			_result_title.text = "DRAW"
		else:
			_result_title.text = "VICTORY!" if is_victory else "DEFEAT"

	if _result_details:
		if viewer_outcome == "draw":
			_result_details.text = "Battle ended in a draw.\nWinner team: %s\nRewards: %s" % [winner_team, rewards_text]
		elif is_victory:
			_result_details.text = "You won the tactical room battle.\nWinner team: %s\nRewards: %s" % [winner_team, rewards_text]
		else:
			_result_details.text = "You lost the tactical room battle.\nWinner team: %s\nRewards: %s" % [winner_team, rewards_text]

	var result_room_id: int = int(result.get("room_id", _selected_room_id))
	_set_open_replay_button_state(false, "Checking backend replay availability.")

	print("[TACTICAL_ROOM] Final UI state transition room_id=%d -> RESULT_SCREEN outcome=%s winner_team=%s" % [
		_selected_room_id,
		viewer_outcome,
		winner_team,
	])
	_set_state(ArenaState.RESULT_SCREEN)
	call_deferred("_refresh_replay_button_availability", result_room_id)






func _find_hero(hero_id: String) -> Dictionary:
	for hero: Dictionary in _heroes:
		if str(hero.get("id", "")) == hero_id:
			return hero
	return {}


func _selected_hero_is_available() -> bool:
	if _selected_hero_id == "":
		return false
	var hero: Dictionary = _find_hero(_selected_hero_id)
	return not hero.is_empty() and bool(hero.get("available_for_gameplay", true))


func _update_selected_hero_details(hero: Dictionary) -> void:
	if _selected_hero_label == null:
		return
	if hero.is_empty():
		_selected_hero_label.text = "No hero selected\nRoster editable while waiting.\nReady unlocks when planning starts."
		return
	_selected_hero_label.text = _hero_card_text(hero)


func _hero_picker_row_text(hero: Dictionary) -> String:
	var availability_prefix: String = "" if bool(hero.get("available_for_gameplay", true)) else "[Unavailable] "
	return "%s%s | %s | Gen %d\n%s | %s\n%s\nSkills: %s" % [
		availability_prefix,
		_hero_name(hero),
		_hero_role(hero),
		_hero_generation(hero),
		_hero_hp_text(hero),
		_hero_core_stats_teaser(hero),
		_hero_derived_stats_teaser(hero),
		_hero_skill_teasers(hero, 3),
	]


func _hero_picker_tooltip(hero: Dictionary) -> String:
	var lines: Array[String] = [
		_hero_card_text(hero),
	]
	var biography_teaser: String = str(hero.get("tactical_biography_teaser", "")).strip_edges()
	if biography_teaser != "":
		lines.append("Bio: %s" % biography_teaser)
	if not bool(hero.get("available_for_gameplay", true)):
		lines.append("Unavailable: dead, deleted, on auction, or not eligible for gameplay.")
	return "\n".join(lines)


func _hero_card_text(hero: Dictionary) -> String:
	return "%s\nRole: %s | Generation: %d\n%s\n%s\n%s\nSkills: %s" % [
		_hero_name(hero),
		_hero_role(hero),
		_hero_generation(hero),
		_hero_hp_text(hero),
		_hero_core_stats_teaser(hero),
		_hero_derived_stats_teaser(hero),
		_hero_skill_teasers(hero, 3),
	]


func _hero_name(hero: Dictionary) -> String:
	return str(hero.get("name", "Hero"))


func _hero_role(hero: Dictionary) -> String:
	var role: String = str(hero.get("primary_role", hero.get("role", "unknown"))).strip_edges()
	if role == "":
		return "Unknown"
	return role.replace("_", " ").capitalize()


func _hero_generation(hero: Dictionary) -> int:
	var generation_value: Variant = hero.get("hero_generation_level", hero.get("generation_level", hero.get("level", 1)))
	return max(1, _safe_int(generation_value, 1))


func _hero_hp_text(hero: Dictionary) -> String:
	var stats: Dictionary = _as_dictionary(hero.get("stats", {}))
	var derived: Dictionary = _as_dictionary(hero.get("derived_stats", {}))
	var current_hp: int = _safe_int(hero.get("current_hp", hero.get("hp", 0)), 0)
	var max_hp: int = _safe_int(hero.get("max_hp_override", 0), 0)
	if max_hp <= 0:
		max_hp = _safe_int(derived.get("max_hp", 0), 0)
	if max_hp <= 0:
		max_hp = _safe_int(stats.get("health", current_hp), current_hp)
	if current_hp <= 0:
		current_hp = max_hp
	return "HP %d/%d" % [max(0, current_hp), max(0, max_hp)]


func _hero_core_stats_teaser(hero: Dictionary) -> String:
	var stats: Dictionary = _as_dictionary(hero.get("stats", {}))
	var parts: Array[String] = []
	_append_stat_part(parts, stats, "health", "HLT")
	_append_stat_part(parts, stats, "stamina", "STA")
	_append_stat_part(parts, stats, "defense", "DEF")
	_append_stat_part(parts, stats, "speed", "SPD")
	_append_stat_part(parts, stats, "agility", "AGI")
	_append_stat_part(parts, stats, "willpower", "WIL")
	if parts.is_empty():
		return "Core: unavailable"
	return "Core: %s" % " ".join(parts)


func _hero_derived_stats_teaser(hero: Dictionary) -> String:
	var derived: Dictionary = _as_dictionary(hero.get("derived_stats", {}))
	if derived.is_empty():
		return "Derived: unavailable"
	var parts: Array[String] = []
	if derived.has("accuracy"):
		parts.append("ACC %d" % _safe_int(derived.get("accuracy", 0), 0))
	if derived.has("evasion"):
		parts.append("EVA %d" % _safe_int(derived.get("evasion", 0), 0))
	if derived.has("critical_chance"):
		parts.append("CRIT %s" % _percent_text(_safe_float(derived.get("critical_chance", 0.0), 0.0)))
	if derived.has("armor_efficiency"):
		parts.append("ARM %s" % _percent_text(_safe_float(derived.get("armor_efficiency", 0.0), 0.0)))
	return "Derived: %s" % (" ".join(parts) if not parts.is_empty() else "unavailable")


func _hero_skill_teasers(hero: Dictionary, limit: int) -> String:
	var raw_skills: Array = _as_array(hero.get("skills", []))
	var teasers: Array[String] = []
	for raw_skill in raw_skills:
		if not (raw_skill is Dictionary):
			continue
		var skill: Dictionary = raw_skill as Dictionary
		var catalog: Dictionary = _as_dictionary(skill.get("catalog", {}))
		var skill_name: String = str(catalog.get("display_name", skill.get("skill_code", "Skill"))).strip_edges()
		var details: Array[String] = []
		var power: int = _safe_int(skill.get("power_value", catalog.get("power_base", 0)), 0)
		var cooldown: float = _safe_float(skill.get("cooldown_value", catalog.get("cooldown_base", 0.0)), 0.0)
		var stamina_cost: int = _safe_int(skill.get("stamina_cost_value", catalog.get("stamina_cost_base", 0)), 0)
		if power > 0:
			details.append("P%d" % power)
		if stamina_cost > 0:
			details.append("STA %d" % stamina_cost)
		if cooldown > 0.0:
			details.append("CD %.0fs" % cooldown)
		teasers.append("%s (%s)" % [skill_name, ", ".join(details)] if not details.is_empty() else skill_name)
		if teasers.size() >= limit:
			break

	if teasers.is_empty():
		var skill_codes: Array = _as_array(hero.get("skill_codes", []))
		for raw_code in skill_codes:
			var code: String = str(raw_code).strip_edges()
			if code != "":
				teasers.append(code)
			if teasers.size() >= limit:
				break
	return ", ".join(teasers) if not teasers.is_empty() else "none"


func _append_stat_part(parts: Array[String], stats: Dictionary, key: String, label: String) -> void:
	if not stats.has(key):
		return
	parts.append("%s %d" % [label, _safe_int(stats.get(key, 0), 0)])


func _percent_text(value: float) -> String:
	var percent_value: float = value * 100.0 if absf(value) <= 1.0 else value
	return "%.1f%%" % percent_value


func _safe_int(value: Variant, fallback: int = 0) -> int:
	if value == null:
		return fallback
	if value is int:
		return int(value)
	if value is float:
		return int(value)
	if value is String:
		var text: String = (value as String).strip_edges()
		if text == "":
			return fallback
		if text.is_valid_int():
			return int(text)
		if text.is_valid_float():
			return int(float(text))
	return fallback


func _safe_float(value: Variant, fallback: float = 0.0) -> float:
	if value == null:
		return fallback
	if value is float:
		return float(value)
	if value is int:
		return float(value)
	if value is String:
		var text: String = (value as String).strip_edges()
		if text == "":
			return fallback
		if text.is_valid_float() or text.is_valid_int():
			return float(text)
	return fallback


func _as_dictionary(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value as Dictionary
	return {}


func _as_array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	return []






func _refresh_user_and_money() -> void:
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
	if _money_label:
		_money_label.text = "◈ %s" % AppState.balance()


func _switch_chat_channel(channel: String) -> void:
	_current_chat_channel = channel
	if _chat_messages:
		_chat_messages.clear()
		_chat_messages.append_text("[color=#77dfff]Channel:[/color] %s\n" % channel)
	if channel == "room":
		if _room_tab_btn:
			_room_tab_btn.button_pressed = true
		_load_room_chat_history(_selected_room_id)
		return
	if ChatManager != null and ChatManager.has_method("connect_channel"):
		ChatManager.connect_channel(channel)
	if ChatManager != null and ChatManager.has_method("load_history"):
		var history: Array = await ChatManager.load_history(channel)
		for msg in history:
			if msg is Dictionary:
				var d: Dictionary = msg as Dictionary
				_append_chat_line(str(d.get("username", "Pilot")), str(d.get("text", "")))


func _append_chat_line(author: String, msg: String) -> void:
	if _chat_messages:
		_chat_messages.append_text("[color=#b8c7ff]%s:[/color] %s\n" % [_bbcode_escape(author), _bbcode_escape(msg)])


func _load_room_chat_history(room_id: int) -> void:
	if room_id <= 0:
		_append_chat_line("System", "Room chat is available after entering a room.")
		return
	print("[TACTICAL_ROOM] Chat history request room_id=%d" % room_id)
	_room_chat_seen_ids.clear()
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_CHAT_HISTORY % room_id)
	if not response.get("ok", false):
		print("[TACTICAL_ROOM] Chat history failure room_id=%d status=%s error=%s" % [
			room_id,
			str(response.get("_status_code", "")),
			str(response.get("error", "unknown")),
		])
		_append_chat_line("System", "Room chat history unavailable.")
		return
	var items: Array = _as_array(response.get("items", []))
	print("[TACTICAL_ROOM] Chat history success room_id=%d count=%d" % [room_id, items.size()])
	for item in items:
		if item is Dictionary:
			_append_room_chat_message(item as Dictionary, "history")


func _append_room_chat_message(message: Dictionary, source: String) -> void:
	var message_id: int = int(message.get("id", message.get("message_id", 0)))
	if message_id > 0:
		if _room_chat_seen_ids.has(message_id):
			print("[TACTICAL_ROOM] Duplicate room chat ignored room_id=%d message_id=%d source=%s" % [
				int(message.get("room_id", _selected_room_id)),
				message_id,
				source,
			])
			return
		_room_chat_seen_ids[message_id] = true
	var author: String = str(message.get("sender_name", ""))
	if author.strip_edges() == "":
		author = "User #%d" % int(message.get("sender_user_id", message.get("sender_id", 0)))
	_append_chat_line(author, str(message.get("text", "")))


func _bbcode_escape(value: String) -> String:
	return value.replace("[", "[lb]").replace("]", "[rb]")


#
# Mode Selection Handlers
#

func _on_mode_1v1_selected() -> void:
	print("[ARENA] 1v1 mode selected")
	_set_state(ArenaState.ROOM_LIST)


func _on_mode_5v5_selected() -> void:
	print("[ARENA] 5v5 mode selected (stub)")
	# Stub for 5v5 - just show message
	if _mode_selection_panel:
		var label := Label.new()
		label.text = "5v5 Coming Soon!"
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_mode_selection_panel.add_child(label)
		await get_tree().create_timer(2.0).timeout
		label.queue_free()


func _on_mode_raid_selected() -> void:
	print("[ARENA] Raid Boss mode selected (stub)")
	# Stub for raid - just show message
	if _mode_selection_panel:
		var label := Label.new()
		label.text = "Raid Boss Coming Soon!"
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_mode_selection_panel.add_child(label)
		await get_tree().create_timer(2.0).timeout
		label.queue_free()


#
# Room List Handlers
#

func _on_room_selected(index: int) -> void:
	if index < 0 or index >= _rooms.size():
		return
	_selected_room_id = int(_rooms[index].get("id", 0))
	print("[ARENA] Selected room: %d" % _selected_room_id)


func _on_create_room_pressed() -> void:
	print("[ARENA] Creating room...")
	var res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_CREATE,
		{"mode": "one_v_one", "hero_ids": []}
	)
	if not res.get("ok", false):
		print("[ARENA] Failed to create room: %s" % res.get("error", "unknown"))
		return

	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res

	_selected_room_id = int(room.get("id", 0))
	_reset_room_completion_guards()
	_apply_room_snapshot(room, "create_room")
	print("[ARENA] Room created: %d" % _selected_room_id)
	match _current_room_status():
		"simulating":
			_transition_to_simulating("create_room_status_simulating")
		"completed":
			_battle_complete_handled = true
			_fetch_room_result("create_room_completed")
		_:
			_set_state(ArenaState.ROOM_VIEW)


func _on_join_room_pressed() -> void:
	if _selected_room_id <= 0:
		print("[ARENA] No room selected")
		return

	# Pre-join validation: check room exists and is waiting
	print("[ARENA] Validating room %d before join..." % _selected_room_id)
	var validation: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % _selected_room_id)

	if not validation.get("ok", false):
		var status_code: int = int(validation.get("_status_code", 0))
		if status_code == 404:
			print("[ARENA] Room %d no longer exists" % _selected_room_id)
			_show_room_error("Room is no longer available")
			_load_room_list()  # Refresh to remove stale room
			return
		else:
			print("[ARENA] Failed to validate room: %s" % validation.get("error", "unknown"))
			return

	var room_data: Dictionary = _as_dictionary(validation.get("room", {}))
	if room_data.is_empty():
		room_data = validation

	var room_status: String = str(room_data.get("status", ""))
	if room_status != "waiting":
		print("[ARENA] Room %d is not waiting (status: %s)" % [_selected_room_id, room_status])
		_show_room_error("Room is no longer available (status: %s)" % room_status)
		_load_room_list()  # Refresh to update status
		return

	# Join the room
	print("[ARENA] Joining room %d..." % _selected_room_id)
	var res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_JOIN % _selected_room_id,
		{}
	)
	if not res.get("ok", false):
		var join_status: int = int(res.get("_status_code", 0))
		var error_msg: String = str(res.get("error", "unknown"))
		print("[ARENA] Failed to join room: %s (status: %d)" % [error_msg, join_status])

		# Handle stale room (404) or other errors
		if join_status == 404:
			_show_room_error("Room is no longer available")
			_load_room_list()
		else:
			_show_room_error("Failed to join: %s" % error_msg)
		return

	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res

	_reset_room_completion_guards()
	_apply_room_snapshot(room, "join_room")
	print("[ARENA] Joined room %d" % _selected_room_id)
	match _current_room_status():
		"simulating":
			_transition_to_simulating("join_room_status_simulating")
		"completed":
			_battle_complete_handled = true
			_fetch_room_result("join_room_completed")
		_:
			_set_state(ArenaState.ROOM_VIEW)


func _show_room_error(message: String) -> void:
	print("[ARENA ERROR] %s" % message)
	# Show error in room list UI
	if _room_list:
		_room_list.clear()
		_room_list.add_item("ERROR: %s" % message)
		_room_list.set_item_disabled(0, true)
		_room_list.set_item_custom_bg_color(0, Color(0.5, 0.1, 0.1, 0.5))

	# Auto-refresh after 2 seconds
	await get_tree().create_timer(2.0).timeout
	_load_room_list()


func _on_refresh_rooms_pressed() -> void:
	_load_room_list()


func _on_back_to_mode_pressed() -> void:
	_reset_room_flow_state()
	_rooms.clear()
	_set_state(ArenaState.MODE_SELECTION)


#
# Room View Handlers
#

func _on_hero_selected_in_room(index: int) -> void:
	if index < 0 or index >= _heroes.size():
		return
	if _is_ready:
		print("[ARENA] Hero selection ignored because current roster is ready-locked.")
		return
	var hero: Dictionary = _heroes[index]
	if not bool(hero.get("available_for_gameplay", true)):
		print("[ARENA] Hero selection ignored because hero is unavailable hero_id=%s" % str(hero.get("id", "")))
		return
	_selected_hero_id = str(hero.get("id", 0))
	print("[ARENA] Selected hero: %s" % _selected_hero_id)

	_update_selected_hero_details(hero)

	# Highlight selected hero
	for i in range(_hero_list.item_count):
		_hero_list.set_item_custom_bg_color(i, Color.TRANSPARENT)
	_hero_list.set_item_custom_bg_color(index, Color(0.08, 0.2, 0.38, 0.9))

	_update_player_preview()
	_update_room_status_display()


func _on_ready_pressed() -> void:
	var room_status: String = _current_room_status()
	if room_status != "planning":
		print("[TACTICAL_ROOM] Ready blocked room_id=%d status=%s" % [_selected_room_id, room_status])
		_update_room_status_display()
		return

	if not _selected_hero_is_available():
		print("[ARENA] Cannot ready - no available hero selected")
		_update_room_status_display()
		return

	if _selected_room_id <= 0:
		print("[ARENA] Cannot ready - not in room")
		return

	print("[TACTICAL_ROOM] Ready flow start room_id=%d hero_id=%s status=%s" % [
		_selected_room_id,
		_selected_hero_id,
		room_status,
	])

	# First set heroes
	var hero_res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_HEROES % _selected_room_id,
		{"hero_ids": [int(_selected_hero_id)]}
	)

	if not hero_res.get("ok", false):
		print("[ARENA] Failed to set heroes: %s" % hero_res.get("error", "unknown"))
		return

	var hero_room: Dictionary = _as_dictionary(hero_res.get("room", {}))
	if hero_room.is_empty():
		hero_room = hero_res
	if not hero_room.is_empty():
		_apply_room_snapshot(hero_room, "set_heroes")

	# Then set ready
	var ready_res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_READY % _selected_room_id,
		{}
	)

	if not ready_res.get("ok", false):
		print("[ARENA] Failed to ready: %s" % ready_res.get("error", "unknown"))
		return

	if ready_res.has("ready_a") and ready_res.has("ready_b"):
		_current_room["ready_a"] = ready_res.get("ready_a", [])
		_current_room["ready_b"] = ready_res.get("ready_b", [])
	_sync_readiness_from_room(_current_room)
	print("[TACTICAL_ROOM] Player ready acknowledged room_id=%d" % _selected_room_id)

	if _ready_btn:
		_ready_btn.text = "Ready locked"
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = "Your roster is locked. Waiting for opponent or simulation start."

	# Refresh room to check opponent status
	await _refresh_room_data()
	_update_room_status_display()


func _on_leave_room_pressed() -> void:
	if _selected_room_id <= 0:
		return

	print("[ARENA] Leaving room %d..." % _selected_room_id)
	await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_LEAVE % _selected_room_id, {})

	_reset_room_flow_state()
	_set_state(ArenaState.ROOM_LIST)


func _refresh_room_data() -> void:
	if _selected_room_id <= 0:
		return

	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % _selected_room_id)
	if not res.get("ok", false):
		print("[TACTICAL_ROOM] HTTP refresh failed room_id=%d error=%s status=%s" % [
			_selected_room_id,
			str(res.get("error", "")),
			str(res.get("_status_code", "")),
		])
		if int(res.get("_status_code", 0)) == 404:
			_handle_room_cancelled("http_refresh_404")
		return

	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res
	_apply_room_snapshot(room, "http_refresh")


#
# Result Screen Handlers
#

func _set_open_replay_button_state(replay_available: bool, reason: String) -> void:
	_replay_launch_available = replay_available
	_replay_unavailable_reason = reason
	if _open_replay_btn == null:
		return

	var debug_fallback_enabled: bool = _replay_launch_resolver.is_debug_fixture_fallback_enabled()
	var enabled: bool = replay_available or debug_fallback_enabled
	_open_replay_btn.disabled = not enabled
	if replay_available:
		_open_replay_btn.text = "Open Replay"
		_open_replay_btn.tooltip_text = reason
	elif debug_fallback_enabled:
		_open_replay_btn.text = "Open Replay (Fixture)"
		_open_replay_btn.tooltip_text = "%s Debug fixture fallback is explicitly enabled." % reason
	elif reason.begins_with("Checking"):
		_open_replay_btn.text = "Checking Replay"
		_open_replay_btn.tooltip_text = reason
	else:
		_open_replay_btn.text = "Replay Unavailable"
		_open_replay_btn.tooltip_text = reason


func _refresh_replay_button_availability(room_id: int) -> void:
	if room_id <= 0:
		_backend_replay_available = false
		_set_open_replay_button_state(false, "Replay data unavailable: invalid room id.")
		print("[TACTICAL_ROOM] Replay availability check skipped room_id=%d reason=invalid_room_id" % room_id)
		return
	if _last_result_payload.is_empty() or room_id != int(_last_result_payload.get("room_id", _selected_room_id)):
		print("[TACTICAL_ROOM] Replay availability check skipped room_id=%d reason=stale_result" % room_id)
		return
	if _result_contains_replay_payload(_last_result_payload):
		_backend_replay_available = false
		_set_open_replay_button_state(true, "Replay payload is present in the result response.")
		print("[TACTICAL_ROOM] Replay availability available room_id=%d source=result_payload" % room_id)
		return

	print("[TACTICAL_ROOM] Replay manifest availability request start room_id=%d" % room_id)
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_REPLAY_MANIFEST % room_id)
	if _last_result_payload.is_empty() or room_id != int(_last_result_payload.get("room_id", _selected_room_id)):
		print("[TACTICAL_ROOM] Replay availability response ignored room_id=%d reason=stale_result" % room_id)
		return
	if bool(response.get("ok", false)):
		var battle_uuid: String = str(response.get("battle_uuid", "")).strip_edges()
		_backend_replay_available = true
		_set_open_replay_button_state(true, "Backend replay manifest is available.")
		print("[TACTICAL_ROOM] Replay manifest availability success room_id=%d battle_uuid=%s data_source=backend.replay_endpoints" % [
			room_id,
			battle_uuid,
		])
		return

	_backend_replay_available = false
	var unavailable_reason: String = "Replay data unavailable for this battle."
	var detail_variant: Variant = response.get("detail", response.get("error", ""))
	if detail_variant is Dictionary:
		var detail: Dictionary = detail_variant as Dictionary
		unavailable_reason = str(detail.get("message", unavailable_reason))
		if detail.has("likely_reason"):
			unavailable_reason = "%s %s" % [unavailable_reason, str(detail.get("likely_reason", ""))]
	elif str(detail_variant).strip_edges() != "":
		unavailable_reason = str(detail_variant)
	_set_open_replay_button_state(false, unavailable_reason)
	print("[TACTICAL_ROOM] Replay manifest availability failure room_id=%d status=%s reason=%s debug_fixture_fallback_enabled=%s" % [
		room_id,
		str(response.get("_status_code", "")),
		unavailable_reason,
		str(_replay_launch_resolver.is_debug_fixture_fallback_enabled()).to_lower(),
	])


func _on_back_to_arena_pressed() -> void:
	_reset_room_flow_state()
	_set_state(ArenaState.MODE_SELECTION)


func _on_open_replay_pressed() -> void:
	if _last_result_payload.is_empty():
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=no_result_payload" % _selected_room_id)
		return

	var room_id: int = int(_last_result_payload.get("room_id", _selected_room_id))
	if not UIManager.SCENE_MAP.has("CombatReplay"):
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=replay_scene_unregistered" % room_id)
		return
	if not _replay_launch_available and not _replay_launch_resolver.is_debug_fixture_fallback_enabled():
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=replay_unavailable detail=%s" % [
			room_id,
			_replay_unavailable_reason,
		])
		return

	if _open_replay_btn:
		_open_replay_btn.disabled = true

	var fallback_payload: Dictionary = _build_replay_launch_payload()
	var launch_payload: Dictionary = await _replay_launch_resolver.resolve_launch_payload(
		room_id,
		_last_result_payload,
		fallback_payload,
	)
	if launch_payload.is_empty():
		_backend_replay_available = false
		_set_open_replay_button_state(false, "Replay data unavailable for this battle. Check replay endpoint logs.")
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=launch_payload_empty" % room_id)
		return

	var data_source: String = str(launch_payload.get("data_source", "unknown"))
	print("[TACTICAL_ROOM] Replay launch requested room_id=%d" % room_id)
	print("[TACTICAL_ROOM] Replay data source chosen room_id=%d source=%s" % [room_id, data_source])
	if data_source == "debug_fixture_fallback":
		print("[TACTICAL_ROOM] Replay debug fallback reason room_id=%d reason=%s" % [
			room_id,
			str(launch_payload.get("debug_reason", "")),
		])
	elif launch_payload.has("fallback_reason"):
		print("[TACTICAL_ROOM] Replay launch fallback reason room_id=%d source=%s reason=%s" % [
			room_id,
			data_source,
			str(launch_payload.get("fallback_reason", "")),
		])

	AppState.set_replay_launch_payload(launch_payload)
	UIManager.navigate_to("CombatReplay")
	print("[TACTICAL_ROOM] Replay scene open requested room_id=%d" % room_id)


func _build_replay_launch_payload() -> Dictionary:
	var payload: Dictionary = {
		"room_id": int(_last_result_payload.get("room_id", _selected_room_id)),
		"winner_team": str(_last_result_payload.get("winner_team", "")),
		"result": _last_result_payload.duplicate(true),
	}

	var replay_package: Dictionary = _extract_replay_package_from_result(_last_result_payload)
	if not replay_package.is_empty():
		payload["data_source"] = "result.replay_package"
		payload["replay_package"] = replay_package
		return payload

	var replay_inputs: Dictionary = _extract_replay_inputs_from_result(_last_result_payload)
	if not replay_inputs.is_empty():
		payload["data_source"] = "result.replay_inputs"
		payload["replay_inputs"] = replay_inputs
		return payload

	if not _replay_launch_resolver.is_debug_fixture_fallback_enabled():
		return {}

	payload["data_source"] = "debug_fixture_fallback"
	payload["debug_reason"] = "No replay manifest/events payload is present in GET /battle/room/{room_id}/result."
	return payload


func _result_contains_replay_payload(result_payload: Dictionary) -> bool:
	return not _extract_replay_package_from_result(result_payload).is_empty() or not _extract_replay_inputs_from_result(result_payload).is_empty()


func _extract_replay_package_from_result(result_payload: Dictionary) -> Dictionary:
	var replay_package_candidate: Variant = result_payload.get("replay_package", {})
	if replay_package_candidate is Dictionary:
		var replay_package: Dictionary = replay_package_candidate as Dictionary
		if replay_package.has("manifest") and replay_package.has("events"):
			return replay_package.duplicate(true)

	var replay_candidate: Variant = result_payload.get("replay", {})
	if replay_candidate is Dictionary:
		var replay_dict: Dictionary = replay_candidate as Dictionary
		if replay_dict.has("manifest") and replay_dict.has("events"):
			return replay_dict.duplicate(true)

	return {}


func _extract_replay_inputs_from_result(result_payload: Dictionary) -> Dictionary:
	var replay_candidate: Variant = result_payload.get("replay", {})
	if replay_candidate is Dictionary:
		var replay_dict: Dictionary = replay_candidate as Dictionary
		if replay_dict.has("manifest") and replay_dict.has("events"):
			return {
				"manifest": replay_dict.get("manifest", {}),
				"events": replay_dict.get("events", []),
				"checkpoints": replay_dict.get("checkpoints", null),
			}

	var manifest_input: Variant = result_payload.get("replay_manifest", null)
	var events_input: Variant = result_payload.get("replay_events", null)
	if manifest_input == null or events_input == null:
		return {}
	return {
		"manifest": manifest_input,
		"events": events_input,
		"checkpoints": result_payload.get("replay_checkpoints", null),
	}


func _connect_room_ws(room_id: int) -> void:
	if room_id <= 0:
		return
	if _room_ws != null and _room_ws_room_id == room_id:
		var existing_state: int = _room_ws.get_ready_state()
		if existing_state != WebSocketPeer.STATE_CLOSED:
			print("[TACTICAL_ROOM] Room WS connect skipped room_id=%d reason=already_connected_or_connecting" % room_id)
			return
		_disconnect_room_ws()
	_disconnect_room_ws()

	var token: String = AppState.access_token()
	if token.strip_edges() == "":
		print("[TACTICAL_ROOM] Room WS connect skipped room_id=%d reason=no_token" % room_id)
		return

	var url: String = "%s%s?token=%s" % [ApiRoutes.WS_BASE_URL, ApiRoutes.BATTLE_ROOM_WS % room_id, token]
	print("[TACTICAL_ROOM] Room WS connect start room_id=%d path=%s" % [room_id, ApiRoutes.BATTLE_ROOM_WS % room_id])
	_room_ws = WebSocketPeer.new()
	_room_ws_room_id = room_id
	_room_ws_connected = false
	var err: int = _room_ws.connect_to_url(url)
	if err != OK:
		print("[TACTICAL_ROOM] Room WS connect failed room_id=%d err=%d" % [room_id, err])
		_room_ws = null
		_room_ws_room_id = 0


func _disconnect_room_ws() -> void:
	if _room_ws != null:
		print("[TACTICAL_ROOM] Room WS disconnected room_id=%d" % _room_ws_room_id)
		_room_ws.close()
		_room_ws = null
	_room_ws_connected = false
	_room_ws_room_id = 0


func _poll_room_ws() -> void:
	if _room_ws == null:
		return

	_room_ws.poll()
	var state: int = _room_ws.get_ready_state()
	match state:
		WebSocketPeer.STATE_OPEN:
			if not _room_ws_connected:
				_room_ws_connected = true
				print("[TACTICAL_ROOM] Room WS connected room_id=%d" % _room_ws_room_id)
			while _room_ws.get_available_packet_count() > 0:
				var packet: PackedByteArray = _room_ws.get_packet()
				var raw: String = packet.get_string_from_utf8()
				_handle_room_ws_message(raw)
		WebSocketPeer.STATE_CLOSED:
			if _room_ws_connected or _room_ws_room_id > 0:
				print("[TACTICAL_ROOM] Room WS disconnected room_id=%d" % _room_ws_room_id)
			_room_ws_connected = false
			_room_ws = null
			_room_ws_room_id = 0


func _handle_room_ws_message(raw: String) -> void:
	var json: JSON = JSON.new()
	if json.parse(raw) != OK or not (json.data is Dictionary):
		print("[TACTICAL_ROOM] Room WS packet parse failed room_id=%d raw=%s" % [_selected_room_id, raw])
		return

	var payload: Dictionary = json.data
	var event_type: String = str(payload.get("event", payload.get("type", "")))
	print("[TACTICAL_ROOM] Incoming room event room_id=%d event=%s payload=%s" % [
		_selected_room_id,
		event_type,
		JSON.stringify(payload),
	])
	_handle_room_ws_event(payload)


func _handle_room_ws_event(payload: Dictionary) -> void:
	var event_type: String = str(payload.get("event", "")).to_lower()
	match event_type:
		"planning_sync":
			var planning_data: Dictionary = _as_dictionary(payload.get("data", {}))
			_apply_planning_sync(planning_data)
		"planning_started":
			_apply_room_snapshot(payload, "ws_planning_started")
			_refresh_room_data()
		"player_ready":
			_apply_room_snapshot(payload, "ws_player_ready")
		"player_unready":
			_apply_room_snapshot(payload, "ws_player_unready")
		"simulation_started":
			if _simulation_started_handled:
				print("[TACTICAL_ROOM] Duplicate simulation_started ignored room_id=%d source=ws" % _selected_room_id)
				return
			_current_room["status"] = str(payload.get("status", "simulating"))
			_transition_to_simulating("ws_simulation_started")
		"battle_complete":
			if _battle_complete_handled:
				print("[TACTICAL_ROOM] Duplicate battle_complete ignored room_id=%d source=ws" % _selected_room_id)
				return
			_battle_complete_handled = true
			_current_room["status"] = str(payload.get("room_status", "completed"))
			_fetch_room_result("ws_battle_complete")
		"room_chat":
			print("[TACTICAL_ROOM] Chat WS event received room_id=%d message_id=%d" % [
				_selected_room_id,
				int(payload.get("id", payload.get("message_id", 0))),
			])
			if _current_chat_channel == "room":
				_append_room_chat_message(payload, "ws")
		"room_cancelled":
			_handle_room_cancelled("ws_room_cancelled")
		"player_joined", "roster_updated", "planning_locked", "plan_version_changed", "ready_stale":
			_refresh_room_data()
		_:
			print("[TACTICAL_ROOM] Unhandled room event room_id=%d event=%s" % [_selected_room_id, event_type])


func _apply_planning_sync(planning_data: Dictionary) -> void:
	if planning_data.is_empty():
		return
	_apply_room_snapshot(planning_data, "planning_sync")


func _canonical_room_snapshot(payload: Dictionary) -> Dictionary:
	var normalized: Dictionary = _current_room.duplicate(true)
	if payload.is_empty():
		return normalized

	var room_payload: Dictionary = _as_dictionary(payload.get("room", {}))
	if not room_payload.is_empty():
		for key in room_payload.keys():
			normalized[key] = room_payload[key]
	else:
		for key in payload.keys():
			if key in ["event", "data", "flags", "timer", "teams", "readiness", "governance", "schema_version"]:
				continue
			normalized[key] = payload[key]

	if payload.has("status"):
		normalized["status"] = str(payload.get("status", normalized.get("status", "waiting")))
	if payload.has("room_status"):
		normalized["status"] = str(payload.get("room_status", normalized.get("status", "waiting")))
	if payload.has("room_id") and int(payload.get("room_id", 0)) > 0:
		normalized["id"] = int(payload.get("room_id", 0))
	if not room_payload.is_empty() and int(room_payload.get("id", 0)) > 0:
		normalized["id"] = int(room_payload.get("id", 0))

	var timer: Dictionary = _as_dictionary(payload.get("timer", {}))
	if not timer.is_empty():
		if timer.has("planning_ends_at"):
			normalized["planning_ends_at"] = timer.get("planning_ends_at", null)
		if timer.has("planning_seconds_remaining"):
			normalized["planning_seconds_remaining"] = timer.get("planning_seconds_remaining", null)
	if payload.has("planning_ends_at"):
		normalized["planning_ends_at"] = payload.get("planning_ends_at", null)
	if payload.has("planning_seconds_remaining"):
		normalized["planning_seconds_remaining"] = payload.get("planning_seconds_remaining", null)

	var teams: Dictionary = _as_dictionary(payload.get("teams", {}))
	if not teams.is_empty():
		normalized["team_a_ids"] = _as_array(teams.get("team_a_user_ids", normalized.get("team_a_ids", [])))
		normalized["team_b_ids"] = _as_array(teams.get("team_b_user_ids", normalized.get("team_b_ids", [])))

	var readiness: Dictionary = _as_dictionary(payload.get("readiness", {}))
	if not readiness.is_empty():
		normalized["ready_a"] = _as_array(readiness.get("ready_user_ids_team_a", normalized.get("ready_a", [])))
		normalized["ready_b"] = _as_array(readiness.get("ready_user_ids_team_b", normalized.get("ready_b", [])))
	if payload.has("ready_a"):
		normalized["ready_a"] = _as_array(payload.get("ready_a", []))
	if payload.has("ready_b"):
		normalized["ready_b"] = _as_array(payload.get("ready_b", []))

	_apply_planning_hero_lists_to_snapshot(payload, normalized)
	_apply_enriched_hero_lists_to_snapshot(normalized)
	return normalized


func _apply_planning_hero_lists_to_snapshot(payload: Dictionary, normalized: Dictionary) -> void:
	var allied_heroes: Array = _as_array(payload.get("allied_heroes", []))
	var enemy_heroes: Array = _as_array(payload.get("enemy_heroes", []))
	if allied_heroes.is_empty() and enemy_heroes.is_empty():
		return
	var viewer_team: String = str(payload.get("viewer_team", _viewer_team_code(normalized))).to_lower()
	var allied_ids: Array = _hero_ids_from_previews(allied_heroes)
	var enemy_ids: Array = _hero_ids_from_previews(enemy_heroes)
	normalized["allied_heroes"] = allied_heroes
	normalized["enemy_heroes"] = enemy_heroes
	if viewer_team == "a":
		normalized["team_a_hero_ids"] = allied_ids
		normalized["team_b_hero_ids"] = enemy_ids
		normalized["team_a_heroes"] = allied_heroes
		normalized["team_b_heroes"] = enemy_heroes
	elif viewer_team == "b":
		normalized["team_a_hero_ids"] = enemy_ids
		normalized["team_b_hero_ids"] = allied_ids
		normalized["team_a_heroes"] = enemy_heroes
		normalized["team_b_heroes"] = allied_heroes


func _apply_enriched_hero_lists_to_snapshot(normalized: Dictionary) -> void:
	var team_a_heroes: Array = _as_array(normalized.get("team_a_heroes", []))
	var team_b_heroes: Array = _as_array(normalized.get("team_b_heroes", []))
	if not team_a_heroes.is_empty() and _as_array(normalized.get("team_a_hero_ids", [])).is_empty():
		normalized["team_a_hero_ids"] = _hero_ids_from_previews(team_a_heroes)
	if not team_b_heroes.is_empty() and _as_array(normalized.get("team_b_hero_ids", [])).is_empty():
		normalized["team_b_hero_ids"] = _hero_ids_from_previews(team_b_heroes)


func _hero_ids_from_previews(heroes: Array) -> Array:
	var ids: Array = []
	for hero in heroes:
		if hero is Dictionary:
			var hero_id: int = int((hero as Dictionary).get("id", 0))
			if hero_id > 0:
				ids.append(hero_id)
	return ids


func _apply_room_snapshot(room: Dictionary, source: String) -> void:
	_current_room = _canonical_room_snapshot(room)
	if int(_current_room.get("id", 0)) > 0:
		_selected_room_id = int(_current_room.get("id", _selected_room_id))

	var room_status: String = _current_room_status()
	print("[TACTICAL_ROOM] HTTP/State room snapshot room_id=%d source=%s status=%s" % [
		_selected_room_id,
		source,
		room_status,
	])

	_sync_readiness_from_room(_current_room)

	if room_status == "simulating":
		_transition_to_simulating(source)
		return
	if room_status == "completed":
		if _battle_complete_handled and (_result_loaded or _result_fetch_in_progress):
			print("[TACTICAL_ROOM] Duplicate battle_complete ignored room_id=%d source=%s" % [_selected_room_id, source])
			return
		_battle_complete_handled = true
		_fetch_room_result("room_status_%s" % source)
		return
	if room_status == "cancelled":
		_handle_room_cancelled("room_status_%s" % source)
		return

	if _current_state == ArenaState.ROOM_VIEW:
		_render_room_view()


func _sync_readiness_from_room(room: Dictionary) -> void:
	var viewer_team: String = _viewer_team_code(room)
	var my_id: int = AppState.user_id()
	var ready_a: Array = _as_array(room.get("ready_a", []))
	var ready_b: Array = _as_array(room.get("ready_b", []))

	if viewer_team == "a":
		_is_ready = _array_has_user_id(ready_a, my_id)
	else:
		_is_ready = _array_has_user_id(ready_b, my_id)

	_opponent_ready = _find_opponent_ready(room)
	_update_ready_button_state()


func _transition_to_simulating(source: String) -> void:
	if _simulation_started_handled:
		print("[TACTICAL_ROOM] Duplicate simulation_started ignored room_id=%d source=%s" % [_selected_room_id, source])
		return
	_simulation_started_handled = true
	print("[TACTICAL_ROOM] Simulation started room_id=%d source=%s" % [_selected_room_id, source])
	if _match_status:
		_match_status.text = "Simulation in progress..."
	if _current_state != ArenaState.MATCH_IN_PROGRESS:
		_start_match()


func _fetch_room_result(trigger: String) -> void:
	if _selected_room_id <= 0:
		return
	if _result_loaded:
		print("[TACTICAL_ROOM] Duplicate result fetch suppressed room_id=%d trigger=%s reason=already_loaded" % [_selected_room_id, trigger])
		return
	if _result_fetch_in_progress:
		print("[TACTICAL_ROOM] Duplicate result fetch suppressed room_id=%d trigger=%s reason=in_progress" % [_selected_room_id, trigger])
		return
	_result_fetch_in_progress = true
	print("[TACTICAL_ROOM] Result fetch start room_id=%d trigger=%s" % [_selected_room_id, trigger])
	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_RESULT % _selected_room_id)
	if not res.get("ok", false):
		_result_fetch_in_progress = false
		print("[TACTICAL_ROOM] Result fetch failure room_id=%d trigger=%s status=%s error=%s" % [
			_selected_room_id,
			trigger,
			str(res.get("_status_code", "")),
			str(res.get("error", "")),
		])
		return

	var result_payload: Dictionary = _as_dictionary(res.get("result", {}))
	if result_payload.is_empty():
		result_payload = res
	_result_fetch_in_progress = false
	_result_loaded = true
	print("[TACTICAL_ROOM] Result fetch success room_id=%d trigger=%s outcome=%s" % [
		_selected_room_id,
		trigger,
		str(result_payload.get("viewer_outcome", "")),
	])
	_show_result_screen(result_payload)


func _handle_room_cancelled(trigger: String) -> void:
	print("[TACTICAL_ROOM] Room cancelled room_id=%d trigger=%s" % [_selected_room_id, trigger])
	_reset_room_flow_state()
	_set_state(ArenaState.ROOM_LIST)


func _reset_room_completion_guards() -> void:
	_simulation_started_handled = false
	_battle_complete_handled = false
	_result_fetch_in_progress = false
	_result_loaded = false


func _reset_room_flow_state() -> void:
	_disconnect_room_ws()
	if _match_check_timer:
		_match_check_timer.stop()
	if _room_refresh_timer:
		_room_refresh_timer.stop()
	_selected_room_id = 0
	_current_room = {}
	_last_result_payload = {}
	_replay_launch_available = false
	_backend_replay_available = false
	_replay_unavailable_reason = "Replay availability has not been checked."
	_reset_room_completion_guards()
	_selected_hero_id = ""
	_is_ready = false
	_opponent_ready = false
	_room_chat_seen_ids.clear()
	if _ready_btn:
		_ready_btn.text = "READY"
		_ready_btn.disabled = false
		_ready_btn.tooltip_text = ""
	if _open_replay_btn:
		_open_replay_btn.text = "Open Replay"
		_open_replay_btn.tooltip_text = ""
		_open_replay_btn.disabled = true


func _update_ready_button_state() -> void:
	if _ready_btn == null:
		return
	var room_status: String = _current_room_status()
	if room_status == "waiting":
		_ready_btn.text = "Waiting for opponent"
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = "Roster is editable. Ready becomes available when the room enters planning."
		return
	if room_status != "planning":
		_ready_btn.text = "Ready unavailable"
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = "Ready is only available during planning."
		return
	if _is_ready:
		_ready_btn.text = "Ready locked"
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = "Your roster is locked. Waiting for opponent or simulation start."
		return
	if not _selected_hero_is_available():
		_ready_btn.text = "Select hero first"
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = "Pick one available hero before readying."
		return
	_ready_btn.text = "READY"
	_ready_btn.disabled = false
	_ready_btn.tooltip_text = "Submit selected roster and mark yourself ready."


func _current_room_status() -> String:
	return str(_current_room.get("status", "waiting")).to_lower()


func _viewer_team_code(room: Dictionary) -> String:
	var my_id: int = AppState.user_id()
	if _array_has_user_id(room.get("team_a_ids", []), my_id):
		return "a"
	if _array_has_user_id(room.get("team_b_ids", []), my_id):
		return "b"
	return ""


func _array_has_user_id(values: Array, user_id: int) -> bool:
	for value in values:
		if int(value) == user_id:
			return true
	return false


func _find_opponent_ready(room: Dictionary) -> bool:
	var my_id: int = AppState.user_id()
	for value in room.get("ready_a", []):
		if int(value) != my_id:
			return true
	for value in room.get("ready_b", []):
		if int(value) != my_id:
			return true
	return false


func _is_other_participant_ready(room: Dictionary, opponent_id: int) -> bool:
	return _array_has_user_id(room.get("ready_a", []), opponent_id) or _array_has_user_id(room.get("ready_b", []), opponent_id)


#
# Chat Handlers
#

func _on_general_tab() -> void:
	_switch_chat_channel("general")


func _on_room_tab() -> void:
	_switch_chat_channel("room")


func _on_trade_tab() -> void:
	_switch_chat_channel("trade")


func _on_private_tab() -> void:
	_switch_chat_channel("private")


func _on_send_chat() -> void:
	if _chat_input == null:
		return
	var text: String = _chat_input.text.strip_edges()
	if text == "":
		return
	if _current_chat_channel == "room":
		if _selected_room_id <= 0:
			_append_chat_line("System", "Enter a tactical room before sending room chat.")
			return
		print("[TACTICAL_ROOM] Chat send request room_id=%d" % _selected_room_id)
		var response: Dictionary = await NetworkManager.post_json(
			ApiRoutes.BATTLE_ROOM_CHAT_MESSAGE % _selected_room_id,
			{"text": text}
		)
		if not response.get("ok", false):
			print("[TACTICAL_ROOM] Chat send failure room_id=%d status=%s error=%s" % [
				_selected_room_id,
				str(response.get("_status_code", "")),
				str(response.get("error", "unknown")),
			])
			_append_chat_line("System", "Room chat send failed.")
			return
		_chat_input.text = ""
		print("[TACTICAL_ROOM] Chat message persisted room_id=%d message_id=%d" % [
			_selected_room_id,
			int(response.get("id", response.get("message_id", 0))),
		])
		_append_room_chat_message(response, "send_response")
		return
	_chat_input.text = ""
	_append_chat_line(AppState.display_name(), text)
	if ChatManager != null and ChatManager.has_method("send_message"):
		ChatManager.send_message(text)


func _on_chat_submitted(_text: String) -> void:
	_on_send_chat()


func _on_chat_message_received(channel: String, data: Dictionary) -> void:
	if channel != _current_chat_channel:
		return
	_append_chat_line(str(data.get("username", "Pilot")), str(data.get("text", "")))


#
# Hero Loading Handlers
#

func _on_heroes_loaded(heroes: Array) -> void:
	if _current_state == ArenaState.ROOM_VIEW:
		if _hero_list:
			_render_heroes_in_list(heroes, _hero_list)


func _on_heroes_failed(err: String) -> void:
	print("[ARENA] Hero load failed: %s" % err)


#
# Top Bar Navigation Handlers
#

func _on_settings_pressed() -> void:
	print("[ArenaScene] Settings pressed")


func _on_auction_pressed() -> void:
	UIManager.navigate_to("Auction")


func _on_generate_pressed() -> void:
	UIManager.navigate_to("Generate")


func _on_arena_nav_pressed() -> void:
	pass


func _on_hero_pressed() -> void:
	UIManager.navigate_to("Hero")


func _on_warehouse_pressed() -> void:
	print("[ArenaScene] Warehouse pressed")
	_disconnect_room_ws()
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	EventBus.logout_requested.emit()


func _on_exit_pressed() -> void:
	if _exit_requested:
		return
	_exit_requested = true
	print("[ARENA] Exit requested")
	if _exit_btn:
		_exit_btn.disabled = true

	await _cleanup_arena_for_playerhub_exit()
	print("[ARENA] Navigating to PlayerHub")
	UIManager.navigate_to("PlayerHub")


func _cleanup_arena_for_playerhub_exit() -> void:
	set_process(false)
	if _room_list_refresh_timer:
		_room_list_refresh_timer.stop()
	if _room_refresh_timer:
		_room_refresh_timer.stop()
	if _match_check_timer:
		_match_check_timer.stop()

	var room_id: int = _selected_room_id
	var room_status: String = _current_room_status()
	if room_id > 0 and room_status in ["waiting", "planning"]:
		var leave_result: Dictionary = await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_LEAVE % room_id, {})
		if not bool(leave_result.get("ok", false)):
			print("[ARENA] Leave room request failed or was ignored room_id=%d status=%s error=%s" % [
				room_id,
				room_status,
				str(leave_result.get("error", "")),
			])

	var had_room_ws: bool = _room_ws != null or _room_ws_room_id > 0 or _room_ws_connected
	_disconnect_room_ws()
	if had_room_ws:
		print("[ARENA] Room WS disconnected on exit")

	_selected_room_id = 0
	_current_room = {}
	_rooms.clear()
	_last_result_payload = {}
	_replay_launch_available = false
	_backend_replay_available = false
	_replay_unavailable_reason = "Replay availability has not been checked."
	_reset_room_completion_guards()
	_selected_hero_id = ""
	_is_ready = false
	_opponent_ready = false
	_room_chat_seen_ids.clear()


func _setup_hero_card_previews() -> void:
	_player_card_hero_visual = _create_card_hero_preview(_player_portrait, "PlayerHeroPreview", "a")
	_opponent_card_hero_visual = _create_card_hero_preview(_opponent_portrait, "OpponentHeroPreview", "b")


func _create_card_hero_preview(host: Control, preview_name: String, team_id: String) -> Node3D:
	if host == null:
		return null

	var viewport_container: SubViewportContainer = SubViewportContainer.new()
	viewport_container.name = "%sContainer" % preview_name
	viewport_container.mouse_filter = Control.MOUSE_FILTER_IGNORE
	viewport_container.stretch = true
	viewport_container.set_anchors_preset(Control.PRESET_FULL_RECT)
	viewport_container.offset_left = 0.0
	viewport_container.offset_top = 0.0
	viewport_container.offset_right = 0.0
	viewport_container.offset_bottom = 0.0
	host.add_child(viewport_container)

	var viewport: SubViewport = SubViewport.new()
	viewport.name = "%sViewport" % preview_name
	viewport.size = Vector2i(160, 120)
	viewport.own_world_3d = true
	viewport.transparent_bg = true
	viewport.handle_input_locally = false
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	viewport_container.add_child(viewport)

	var camera: Camera3D = Camera3D.new()
	camera.name = "PreviewCamera"
	camera.position = Vector3(0.0, 1.25, 3.0)
	camera.fov = 32.0
	camera.current = true
	viewport.add_child(camera)
	camera.look_at(Vector3(0.0, 0.85, 0.0), Vector3.UP)

	var key_light: DirectionalLight3D = DirectionalLight3D.new()
	key_light.name = "PreviewLight"
	key_light.light_energy = 1.35
	key_light.rotation_degrees = Vector3(-45.0, -25.0, 0.0)
	viewport.add_child(key_light)

	var fill_light: DirectionalLight3D = DirectionalLight3D.new()
	fill_light.name = "FillLight"
	fill_light.light_color = Color(0.45, 0.58, 0.76, 1.0)
	fill_light.light_energy = 0.45
	fill_light.rotation_degrees = Vector3(-20.0, 155.0, 0.0)
	viewport.add_child(fill_light)

	var root: Node3D = Node3D.new()
	root.name = "ModelRoot"
	viewport.add_child(root)

	var hero_visual: Node3D = Hero3DScene.instantiate() as Node3D
	if hero_visual == null:
		return null
	hero_visual.name = "Hero3D"
	root.add_child(hero_visual)
	if hero_visual.has_method("set_team_id"):
		hero_visual.call("set_team_id", team_id)
	if hero_visual.has_method("play_action"):
		hero_visual.call("play_action", "idle")
	hero_visual.visible = false
	return hero_visual


func _set_card_hero(
	hero_visual: Node3D,
	hero: Dictionary,
	team_id: String,
	visible: bool,
) -> void:
	if hero_visual == null or not is_instance_valid(hero_visual):
		return
	hero_visual.visible = visible
	if not visible:
		return
	var preview_hero: Dictionary = hero.duplicate(true)
	preview_hero["team_id"] = team_id
	if hero_visual.has_method("configure_from_hero"):
		hero_visual.call("configure_from_hero", preview_hero)
	if hero_visual.has_method("play_action"):
		hero_visual.call("play_action", "idle")
