extends Control

const Stats := preload("res://scripts/ui/components/StatPresentation.gd")

var _room_right_panel: PanelContainer
var _room_context: VBoxContainer
var _participation_picker: OptionButton
var _room_list_revision: int = 0
var _room_list_inflight: int = -1
var _ws_reconnect_at: int = 0
var _ws_reconnect_attempt: int = 0
var _room_versions: Dictionary = {}

const CombatReplayLaunchResolverScript := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd")
const BattleExecutionStatusScript := preload("res://scripts/combat_replay/BattleExecutionStatus.gd")
const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const RaidClientFlowScript := preload("res://scripts/raid/RaidClientFlow.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
const ChatPanelBindingScript := preload("res://scripts/ui/components/ChatPanelBinding.gd")
const ArenaText := preload("res://scripts/arena/ArenaText.gd")
const TacticMoments := preload("res://scripts/arena/ArenaTacticMoments.gd")
const WardenKitText := preload("res://scripts/arena/VaultWardenKitText.gd")
const ArenaLobbyScript := preload("res://scripts/arena/ArenaLobbyPanel.gd")
const ArenaPlanningScript := preload("res://scripts/arena/ArenaPlanningPanel.gd")
const SponsorPlacement := preload("res://scripts/ui/experience/SponsorPlacement.gd")
const ExperienceStyle := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ResultWords := preload("res://scripts/ui/experience/ExperienceText.gd")
const RewardPresentation := preload("res://scripts/arena/BattleRewardPresentation.gd")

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
var _chat_messages: RichTextLabel
var _chat_input: LineEdit
var _room_tab_btn: Button

# Match Panel
@onready var _match_status: Label = %MatchStatus
@onready var _progress_bar: ProgressBar = %ProgressBar

# Result Panel
@onready var _result_title: Label = %ResultTitle
@onready var _result_details: Label = %ResultDetails
@onready var _open_replay_btn: Button = %OpenReplayBtn
@onready var _back_to_arena_btn: Button = %BackToArenaBtn
var _return_hub_result_btn: Button = null
var _result_summary: Label
var _result_receipt_toggle: Button
var _result_receipt_scroll: ScrollContainer
var _result_replay_note: Label

# State Variables
var _current_state: ArenaState = ArenaState.MODE_SELECTION
var _heroes: Array[Dictionary] = []
# Fast owner-only admission data is not a full HeroRead cache. An empty
# authenticated roster is authoritative too (e.g. after a transfer).
var _arena_roster: Array[Dictionary] = []
var _arena_roster_known := false
var _options_serial := 0
var _options_pending := false
var _selected_hero_id: String = ""
var _selected_hero_ids: Array[int] = []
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
var _healing_timer: Timer = null
var _signals_connected: bool = false
var _room_ws: WebSocketPeer = null
var _room_ws_connected: bool = false
var _room_ws_room_id: int = 0
var _chat_binding: ChatPanelBindingScript
var _room_chat_sends: Dictionary = {}
var _room_chat_send_serial: int = 0
var _player_card_hero_visual: Node3D = null
var _opponent_card_hero_visual: Node3D = null
var _hero_dock_row: HBoxContainer = null
var _hero_info_panel: HeroInfoPanel = null
var _simulation_started_handled: bool = false
var _battle_complete_handled: bool = false
var _result_fetch_in_progress: bool = false
var _result_loaded: bool = false
var _result_request_revision := 0
var _account_request_revision := 0
var _result_account_text := ""
var _result_final_state_lines: Array = []
var _execution_status := BattleExecutionStatusScript.new()
var _execution_refresh_in_progress: bool = false
var _state_rendered_once: bool = false
var _exit_requested: bool = false
var _hero_submit_in_progress: bool = false
var _room_sync_unconfirmed := false
var _raid_flow: RaidClientFlowScript = null
var _raid_surface: VBoxContainer = null
var _raid_selected_identity_id: String = ""
var _raid_projection_room_id: String = ""
var _raid_projection_loading: bool = false
var _raid_projection_loaded: bool = false
var _raid_enabled := false
var _raid_active := false
var _raid_busy := false
var _raid_polling := false
var _raid_poll_timer: Timer
var _raid_scroll: ScrollContainer
var _lobby: ArenaLobbyScript
var _planning: ArenaPlanningScript
var _arena_feedback: Label
var _connection_label: Label
var _reconnect_button: Button
var _locale_picker: OptionButton
var _mode := "one_v_one"
var _ready_request_in_progress := false
var _room_request_in_progress := false
var _ready_recheck := false
var _uncertain_admission: Dictionary = {}
var _room_action_in_progress := false
var _authenticated_user := 0
var _prematch_sponsor: SponsorPlacement
var _result_sponsor: SponsorPlacement
var _event_sponsor: SponsorPlacement
var _raid_sponsor: SponsorPlacement
var _versus_summary: Label
var _preparation_board: VBoxContainer
var _preparation_scroll: ScrollContainer
var _tactics_toggle: Button
var _betting_panel: VBoxContainer
var _resume_button: Button
var _resume_id := 0
var _resume_completed := false
var _resume_serial := 0
var _view_serial := 0
var _return_battle := ""
var _playback_requested := false
var _replay_launch_busy := false
var _replay_retry: Button
var _replay_skip: Button
var _replay_leave: Button
var _moments: Array = []
var _moment_label: Label


func _ready() -> void:
	theme = ThemeController.grid_theme
	set_process(true)
	_connect_top_bar_pressed_handlers()
	_connect_bus()
	_setup_chat(ChatManager)
	_setup_timers()
	_setup_canonical_hero_selection_panel()
	_setup_room_layout()
	_setup_player_flow()
	# PreparationBoard replaces the old versus cards. Do not initialize two
	# private 3D worlds on every lobby open and every return from playback.
	_vs_label.get_parent().visibility_changed.connect(_ensure_visible_previews)
	_setup_broadcast_identity()
	_ensure_result_return_button()
	_raid_flow = RaidClientFlowScript.new()
	_raid_flow.state_changed.connect(_on_raid_state_changed)
	_raid_flow.flow_error.connect(_on_raid_flow_error)
	AppState.session_changed.connect(_raid_session_changed)
	ServerConfig.connection_changed.connect(_raid_session_changed)
	if _raid_boss_btn:
		_raid_boss_btn.disabled = not _raid_enabled
		_raid_boss_btn.tooltip_text = ArenaText.text("arena_raid_unavailable")
	_raid_poll_timer = Timer.new()
	_raid_poll_timer.wait_time = 1.0
	_raid_poll_timer.timeout.connect(_poll_canonical_raid)
	add_child(_raid_poll_timer)
	_raid_poll_timer.start()
	_refresh_raid_availability()
	_set_state(ArenaState.MODE_SELECTION)
	_localize_arena()
	_polish_neon_arena()
	_fetch_arena_options()
	var returning := ArenaText.take_result()
	if not returning.is_empty():
		_resume_room(int(returning.room_id), returning)
	elif NetworkManager.protected_session_available():
		_lobby.recover_navigation()
	var startup_user := AppState.user_id()
	var startup_token := AppState.session_epoch()
	await _refresh_user_and_money()
	if not is_inside_tree() or is_queued_for_deletion() or startup_user != AppState.user_id() or startup_token != AppState.session_epoch():
		return
	if not _arena_roster_known and not _options_pending:
		HeroManager.load_heroes()
	# A player may already have chosen a mode or entered a room during the GET.
	if _selected_room_id <= 0:
		await _restore_arena_room()


func _setup_player_flow() -> void:
	_authenticated_user = AppState.user_id()
	NetworkManager.session_recovery_changed.connect(_on_arena_auth_state)
	NetworkManager.connection_restored.connect(func() -> void: _ws_reconnect_at = 0)
	AppState.session_changed.connect(_arena_session_changed)
	ServerConfig.connection_changed.connect(_arena_server_changed)
	var top := HBoxContainer.new()
	top.name = "ArenaStatusBar"
	top.add_theme_constant_override("separation", 12)
	$MainLayout.add_child(top)
	$MainLayout.move_child(top, 1)
	_arena_feedback = Label.new()
	_arena_feedback.name = "ArenaFeedback"
	_arena_feedback.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_arena_feedback.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	top.add_child(_arena_feedback)
	_connection_label = Label.new()
	_connection_label.name = "ConnectionLabel"
	_connection_label.hide()
	top.add_child(_connection_label)
	_reconnect_button = Button.new()
	_reconnect_button.name = "ReconnectBtn"
	_reconnect_button.set_meta("arena_key", "arena_reconnect")
	_reconnect_button.pressed.connect(_reconnect_arena)
	top.add_child(_reconnect_button)
	_reconnect_button.hide()
	_locale_picker = OptionButton.new()
	_locale_picker.name = "ArenaLanguage"
	for label in ["English", "Українська", "Polski"]:
		_locale_picker.add_item(label)
		_locale_picker.set_item_metadata(_locale_picker.item_count - 1, ArenaText.LOCALES[_locale_picker.item_count - 1])
	_locale_picker.select(ArenaText.LOCALES.find(ArenaText.current_locale()))
	_locale_picker.item_selected.connect(_change_arena_language)
	top.add_child(_locale_picker)
	_resume_button = Button.new()
	_resume_button.name = "ArenaResumeBtn"
	_resume_button.hide()
	_resume_button.pressed.connect(func() -> void: _resume_room(_resume_id))
	top.add_child(_resume_button)
	_participation_picker = OptionButton.new()
	_participation_picker.name = "ActiveParticipations"
	_participation_picker.custom_minimum_size = Vector2(240, 44)
	_participation_picker.add_item(ArenaText.text("arena_my_rooms"))
	_participation_picker.item_selected.connect(func(index: int) -> void:
		if index > 0:
			var target: Dictionary = _participation_picker.get_item_metadata(index)
			_resume_room(int(target.get("id",0)))
	)
	top.add_child(_participation_picker)
	_lobby = ArenaLobbyScript.new()
	_room_list_panel.add_child(_lobby)
	_room_list_panel.move_child(_lobby, 1)
	_lobby.room_found.connect(_enter_matched_room)
	_lobby.resume_available.connect(_offer_resume)
	_lobby.feedback.connect(_show_arena_feedback)
	_planning = ArenaPlanningScript.new()
	var center: VBoxContainer = _room_status_label.get_parent()
	var scroll := ScrollContainer.new()
	scroll.name = "TacticalOrdersScroll"
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	center.add_child(scroll)
	center.move_child(scroll, 1)
	_planning.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_planning)
	_planning.edit_state_changed.connect(_on_order_edit_state)
	_planning.feedback.connect(_show_arena_feedback)
	_planning.snapshot_received.connect(_on_canonical_planning)
	# The existing previews remain available; planning receives the main space.
	_vs_label.get_parent().visible = false
	var back := Button.new()
	back.name = "CloseRoomView"
	back.set_meta("arena_key", "arena_close_view")
	back.text = ArenaText.text("arena_close_view")
	back.pressed.connect(_close_room_view)
	_ready_btn.get_parent().add_child(back)
	center.alignment = BoxContainer.ALIGNMENT_BEGIN
	_setup_preparation_board(center, scroll)
	var playback_actions := HBoxContainer.new()
	playback_actions.alignment = BoxContainer.ALIGNMENT_CENTER
	_match_panel.add_child(playback_actions)
	_replay_retry = _playback_action(playback_actions, "ArenaRetryReplay", "arena_reconnect", _open_recording.bind(true))
	_replay_skip = _playback_action(playback_actions, "ArenaSkipReplay", "arena_view_result", _skip_to_result)
	_replay_leave = _playback_action(playback_actions, "ArenaLeavePlayback", "arena_close_view", _close_room_view)
	_replay_leave.show()


func _playback_action(parent: Control, button_name: String, key: String, action: Callable) -> Button:
	var button := Button.new()
	button.name = button_name
	button.set_meta("arena_key", key)
	button.text = ArenaText.text(key)
	button.pressed.connect(action)
	button.hide()
	parent.add_child(button)
	return button


func _view_context() -> Array:
	return [AppState.user_id(), AppState.session_epoch(), ServerConfig.base_url(), _view_serial]


func _same_view(context: Array) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and not _exit_requested and context == _view_context()


func _fetch_arena_options() -> void:
	if _options_pending or not NetworkManager.protected_session_available():
		return
	var context := _view_context()
	_options_serial += 1
	var serial := _options_serial
	_options_pending = true
	var data: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ARENA_OPTIONS)
	if serial != _options_serial:
		return
	_options_pending = false
	if not _same_view(context):
		return
	if data.get("ok",false):
		_lobby.configure_approach(data)
		if _apply_arena_roster(data):
			return
	elif int(data.get("_status_code",0)) in [401,403]:
		return
	if not _arena_roster_known:
		HeroManager.load_heroes()
	elif not data.get("ok", false):
		_show_arena_feedback("arena_connection_retry")


func _apply_arena_roster(data: Dictionary) -> bool:
	if not data.get("ok",false) or not data.get("roster") is Array or AppState.user_id() <= 0:
		return false
	var rows: Array[Dictionary] = []
	var seen := {}
	for item in data.roster:
		if not item is Dictionary or int(item.get("owner_id",0)) != AppState.user_id():
			continue
		var id := int(item.get("id",0))
		if id <= 0 or seen.has(id) or int(item.get("owner_epoch",0)) <= 0 or not item.get("available_for_gameplay") is bool:
			continue
		seen[id] = true
		rows.append(item.duplicate(true))
	_arena_roster = rows
	_arena_roster_known = true
	_lobby.show_heroes(_arena_roster)
	_update_admission_buttons()
	if _current_state == ArenaState.ROOM_VIEW:
		_render_heroes_in_list(_arena_roster, _hero_list)
		_refresh_preparation_board()
		_update_ready_button_state()
	_wait_for_healing()
	return true


func _wait_for_healing() -> void:
	# A treatment ends without any action here, so ask again right after its end.
	# Once a minute covers a treatment sped up elsewhere and a computer that slept.
	# A lesson takes about half a minute and its end is not known in advance.
	var wait := INF
	for hero in _arena_roster:
		var activity := str(hero.get("activity", ""))
		if activity == "healing":
			var left: Variant = hero.get("healing_remaining_sec")
			wait = minf(wait, 60.0 if left == null else clampf(float(left) + 2.0, 5.0, 60.0))
		elif activity == "practice":
			wait = minf(wait, 10.0)
		elif HeroHp.partial(hero):
			# HP returns by itself; the player chooses heroes by what is shown here.
			var hp_left: Variant = hero.hp_recovery.get("seconds_to_full")
			if hp_left != null: wait = minf(wait, clampf(float(hp_left) + 1.0, 5.0, 60.0))
	if is_inf(wait):
		_healing_timer.stop()
	else:
		_healing_timer.start(wait)


func _on_healing_timer() -> void:
	if not _arena_roster.any(func(hero: Dictionary) -> bool: return str(hero.get("activity", "")) in ["healing", "practice"] or HeroHp.partial(hero)):
		return
	_healing_timer.start(10.0) # Replaced by the answer; kept when there is none.
	if NetworkManager.polling_allowed():
		_fetch_arena_options()


func _arena_heroes() -> Array:
	return _arena_roster if _arena_roster_known else HeroManager.get_heroes()


func _update_admission_buttons() -> void:
	if not _arena_roster_known:
		return
	var available := _arena_roster.any(func(hero: Dictionary) -> bool:
		return hero.get("available_for_gameplay",false) == true)
	for button in [_create_room_btn,_join_room_btn]:
		button.disabled = not available
		button.tooltip_text = "" if available else ArenaText.text("arena_hero_busy")


func _offer_resume(room: Dictionary) -> void:
	var room_id := int(room.get("id", 0))
	if room_id <= 0 or _viewer_team_code(room).is_empty() or _current_state not in [ArenaState.MODE_SELECTION,ArenaState.ROOM_LIST]:
		return
	if _lobby.busy or _lobby._submitted:
		return
	_resume_id = room_id
	_resume_completed = str(room.get("status", "")) == "completed"
	_resume_button.text = ArenaText.text("arena_watch_latest" if _resume_completed else "arena_resume", {"room": room_id})
	_resume_button.show()


func _resume_room(room_id: int, returning := {}) -> void:
	if room_id <= 0 or _room_action_in_progress:
		return
	_show_arena_feedback("")
	_resume_serial += 1
	var serial := _resume_serial
	var context := _view_context()
	_room_action_in_progress = true
	_resume_button.disabled = true
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % room_id)
	if not _same_view(context) or serial != _resume_serial:
		return
	_room_action_in_progress = false
	_resume_button.disabled = false
	var room: Dictionary = _as_dictionary(response.get("room", response))
	if not response.get("ok",false) or int(room.get("id",0)) != room_id or _viewer_team_code(room).is_empty():
		_show_arena_feedback(ArenaText.refusal(response, "arena_room_busy"))
		await _restore_arena_room()
		return
	if not returning.is_empty():
		var actual := str(_as_dictionary(room.get("execution")).get("battle_uuid", ""))
		if not actual.is_empty() and actual != str(returning.battle_uuid):
			_show_arena_feedback("arena_room_busy")
			return
	_reset_room_flow_state(false)
	_return_battle = str(returning.get("battle_uuid", ""))
	_moments = returning.get("moments", [])
	_enter_matched_room(room)


func _setup_preparation_board(center: VBoxContainer, tactics_scroll: ScrollContainer) -> void:
	# Only the middle pane can scroll. Keep the header and consent row out
	# of both scrollers, including when a long localized order is selected.
	_preparation_scroll = ScrollContainer.new()
	_preparation_scroll.name = "PreparationScroll"
	_preparation_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_preparation_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	center.add_child(_preparation_scroll)
	center.move_child(_preparation_scroll, 1)
	_preparation_board = load("res://scripts/arena/PreparationBoard.gd").new()
	_preparation_board.name = "PreparationBoard"
	_preparation_board.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_preparation_scroll.add_child(_preparation_board)
	_preparation_board.hero_selected.connect(_on_hero_dock_selected)
	_room_view_panel.get_node("LeftPanel").hide()
	_room_right_panel.hide()
	_tactics_toggle = Button.new()
	_tactics_toggle.name = "ExpandTactics"
	_tactics_toggle.toggle_mode = true
	_tactics_toggle.text = _ui_copy("Tactical orders ▾", "Тактичні накази ▾", "Rozkazy taktyczne ▾")
	_tactics_toggle.toggled.connect(func(_open: bool) -> void: _fit_preparation_panes())
	center.add_child(_tactics_toggle)
	center.move_child(_tactics_toggle, 2)
	tactics_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	tactics_scroll.follow_focus = true
	tactics_scroll.hide()
	center.add_theme_constant_override("separation", 6)
	var context_box: VBoxContainer = _room_right_panel.get_node("RightMargin/RightVBox")
	for child in context_box.get_children(): child.hide()
	_betting_panel = load("res://scripts/arena/BettingPanel.gd").new()
	context_box.add_child(_betting_panel)
	_betting_panel.watch_room.connect(_watch_scheduled_room)
	_room_right_panel.show()
	var board_actions: BoxContainer = _ready_btn.get_parent()
	for button in board_actions.get_children():
		if button is Button: button.custom_minimum_size = Vector2(0,40)


func _fit_preparation_panes() -> void:
	if not is_instance_valid(_preparation_scroll) or not is_instance_valid(_tactics_toggle):
		return
	var compact := size.y <= 720
	var expanded := not _is_automatic_duel() and _tactics_toggle.button_pressed
	_preparation_scroll.visible = not expanded
	_planning.get_parent().visible = expanded
	_tactics_toggle.visible = not _is_automatic_duel()
	_tactics_toggle.text = _ui_copy("Back to lineup ▴","До складу команд ▴","Wróć do składów ▴") if expanded else _ui_copy("Tactical orders ▾","Тактичні накази ▾","Rozkazy taktyczne ▾")
	if is_instance_valid(_versus_summary):
		_versus_summary.visible = not compact and not expanded
	_preparation_board.set_compact(compact)


func _refresh_preparation_board() -> void:
	if _preparation_board == null: return
	var room := _current_room.duplicate(true)
	room["pending"] = _hero_submit_in_progress or _ready_request_in_progress
	room["sync_unconfirmed"] = _room_sync_unconfirmed
	# In a duel the choice stays local until confirmed. The board must show it.
	if _is_automatic_duel() and _viewer_team_hero_ids(_current_room).is_empty():
		room["chosen_hero_id"] = _safe_int(_selected_hero_id, 0)
	_preparation_board.render(room, _arena_heroes(), AppState.user_id(), _mode)
	_fit_preparation_panes()
	var mode_label := ArenaText.text("arena_mode_five" if _mode == "five_v_five" else "arena_mode_one")
	var arena_label := str(_current_room.get("execution",{}).get("arena_key",_current_room.get("arena_id",_ui_copy("Server-selected arena", "Арена сервера", "Arena wybrana przez serwer"))))
	_room_status_label.text = "#%d / %s / %s" % [_selected_room_id, mode_label, arena_label]


func _watch_scheduled_room(room_id: int) -> void:
	if _room_action_in_progress: return
	_room_action_in_progress = true
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % room_id)
	_room_action_in_progress = false
	if not response.get("ok",false):
		_show_arena_feedback("arena_connection_retry")
		return
	_reset_room_flow_state(false)
	_selected_room_id = room_id
	_current_room = _canonical_room_snapshot(response)
	_mode = str(_current_room.get("mode","one_v_one"))
	_set_state(ArenaState.ROOM_VIEW)


func _on_order_edit_state(_dirty: bool, _saving: bool) -> void:
	_update_ready_button_state()


func _setup_broadcast_identity() -> void:
	$BG.color = ExperienceStyle.BG
	for node: Node in find_children("*", "PanelContainer", true, false):
		(node as PanelContainer).add_theme_stylebox_override("panel", ExperienceStyle.panel())
	var brand := ExperienceStyle.label("ARENA // HERO MANAGER", 18, ExperienceStyle.GOLD)
	brand.name = "ArenaLegacyBrand"
	_mode_selection_panel.add_child(brand)
	_mode_selection_panel.move_child(brand, 0)
	_versus_summary = ExperienceStyle.label("", 15, ExperienceStyle.CYAN)
	_versus_summary.name = "VersusSummary"
	var center: VBoxContainer = _room_status_label.get_parent()
	center.add_child(_versus_summary)
	center.move_child(_versus_summary, 1)
	_prematch_sponsor = SponsorPlacement.new()
	_prematch_sponsor.compact = true
	_prematch_sponsor.configure("match", "prematch_card")
	center.add_child(_prematch_sponsor)
	center.move_child(_prematch_sponsor, 2)
	_result_sponsor = SponsorPlacement.new()
	_result_sponsor.configure("match", "result_credit")
	_result_panel.add_child(_result_sponsor)
	_event_sponsor = SponsorPlacement.new()
	_event_sponsor.configure("match", "event_banner")
	_match_panel.add_child(_event_sponsor)
	_compact_room_content()


func _ui_copy(en: String, uk: String, pl: String) -> String:
	match ArenaText.current_locale():
		"uk": return uk
		"pl": return pl
	return en


func _arena_mode_captions() -> Array:
	return [
		_ui_copy("DUEL · 1 × 1\nSignal Ring", "ДУЕЛЬ · 1 × 1\nСигнальне кільце", "POJEDYNEK · 1 × 1\nPierścień Sygnałowy"),
		_ui_copy("SQUAD BATTLE · 5 × 5\nRelay Station", "КОМАНДНИЙ БІЙ · 5 × 5\nРелейна станція", "WALKA DRUŻYN · 5 × 5\nStacja Przekaźnikowa"),
		_ui_copy("RAID · BOSS ARENA\nVault Warden’s Lair", "РЕЙД · АРЕНА БОСА\nЛігво Вартового", "RAJD · ARENA BOSSA\nLeże Strażnika Skarbca"),
	]


func _update_arena_mode_labels() -> void:
	var captions := _arena_mode_captions()
	var buttons := [_one_vs_one_btn, _five_vs_five_btn, _raid_boss_btn]
	for index in buttons.size():
		var button: Button = buttons[index]
		if button != null:
			button.text = captions[index] + "\n\n"
	_one_vs_one_btn.tooltip_text = _ui_copy("Compact orbital deck with mirrored low cover.", "Компактна орбітальна палуба з дзеркальними укриттями.", "Kompaktowy pokład orbitalny z lustrzanymi przeszkodami.")
	_five_vs_five_btn.tooltip_text = _ui_copy("Industrial relay hall with a broad center and side routes.", "Промислова станція з широким центром та бічними проходами.", "Hala przekaźnikowa z szerokim środkiem i bocznymi przejściami.")


func _polish_neon_arena() -> void:
	var brand := find_child("ArenaLegacyBrand", true, false) as Control
	if brand != null and is_instance_valid(UIManager.application_shell):
		brand.hide()
	var title := _mode_selection_panel.get_node("ModeTitle") as Label
	title.text = _ui_copy("CHOOSE YOUR BATTLE", "ОБЕРІТЬ ФОРМАТ БОЮ", "WYBIERZ FORMAT WALKI")
	title.add_theme_font_size_override("font_size", 28)
	title.add_theme_color_override("font_color", Palette.CYAN)
	_mode_selection_panel.add_theme_constant_override("separation", 20)
	var captions := _arena_mode_captions()
	var buttons := [_one_vs_one_btn, _five_vs_five_btn, _raid_boss_btn]
	var preview_ids := ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"]
	for index in buttons.size():
		var button: Button = buttons[index]
		button.text = captions[index]
		button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		button.custom_minimum_size = Vector2(0, 148)
		button.add_theme_font_size_override("font_size", 20)
		var preview := Control.new()
		preview.set_script(preload("res://scripts/arena/ArenaMapPreview.gd"))
		preview.name = "ArenaMapPreview"
		preview.mouse_filter = Control.MOUSE_FILTER_IGNORE
		button.add_child(preview)
		preview.set_anchors_preset(Control.PRESET_CENTER_BOTTOM)
		preview.offset_left = -70
		preview.offset_right = 70
		preview.offset_top = -68
		preview.offset_bottom = -8
		preview.call("configure", preview_ids[index])
	_one_vs_one_btn.theme_type_variation = "NeonPrimaryButton"
	_update_arena_mode_labels()
	var hint := ExperienceStyle.label(_ui_copy(
		"Choose a format. Assemble your squad, plan your orders, then confirm readiness together.",
		"Оберіть формат. Підготуйте загін, задайте накази й разом підтвердьте готовність.",
		"Wybierz format. Przygotuj drużynę, wydaj rozkazy i wspólnie potwierdź gotowość."), 16, Palette.TEXT_SECONDARY)
	hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hint.name = "ArenaModeHint"
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_mode_selection_panel.add_child(hint)
	if _match_status != null:
		_match_status.add_theme_font_size_override("font_size", 24)
		_match_status.add_theme_color_override("font_color", Palette.CYAN)
	_result_panel.add_theme_constant_override("separation", 12)
	var center := CenterContainer.new()
	center.name = "BattleResultCenter"
	center.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_result_panel.add_child(center)
	_result_panel.move_child(center, 0)
	var card := PanelContainer.new()
	card.name = "BattleResultCard"
	card.custom_minimum_size.x = 690
	card.add_theme_stylebox_override("panel", ExperienceStyle.panel(Palette.CYAN_DIM))
	center.add_child(card)
	var body := VBoxContainer.new()
	body.add_theme_constant_override("separation", 16)
	card.add_child(body)
	_result_title.reparent(body)
	_result_title.add_theme_font_size_override("font_size", 28)
	_result_title.add_theme_color_override("font_color", Palette.CYAN)
	_result_summary = ExperienceStyle.label("", 17, Palette.TEXT_PRIMARY)
	_result_summary.name = "BattleResultSummary"
	_result_summary.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_result_summary.custom_minimum_size.y = 88
	body.add_child(_result_summary)
	_moment_label = ExperienceStyle.label("", 14, Palette.CYAN)
	_moment_label.name = "ArenaTacticalMoments"
	_moment_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_moment_label.hide()
	body.add_child(_moment_label)
	_result_replay_note = ExperienceStyle.label("", 14, Palette.TEXT_SECONDARY)
	_result_replay_note.name = "BattleReplayNote"
	_result_replay_note.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_result_replay_note.hide()
	body.add_child(_result_replay_note)
	var actions := _open_replay_btn.get_parent() as HBoxContainer
	actions.reparent(body)
	actions.add_theme_constant_override("separation", 8)
	for node in actions.get_children():
		if node is Button:
			node.custom_minimum_size = Vector2(0, 48)
			node.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			node.add_theme_font_size_override("font_size", 15)
	_open_replay_btn.theme_type_variation = "NeonPrimaryButton"
	_back_to_arena_btn.text = ArenaText.text("arena_play_again")
	_result_receipt_toggle = Button.new()
	_result_receipt_toggle.name = "BattleReceiptToggle"
	_result_receipt_toggle.text = _ui_copy("Battle details / receipt", "Деталі бою / квитанція", "Szczegóły bitwy / potwierdzenie")
	_result_receipt_toggle.theme_type_variation = "CompactButton"
	_result_receipt_toggle.toggle_mode = true
	_result_receipt_toggle.toggled.connect(func(expanded: bool) -> void:
		_result_receipt_scroll.visible = expanded
		_result_details.visible = expanded
		_fit_result_receipt.call_deferred()
	)
	body.add_child(_result_receipt_toggle)
	_result_receipt_scroll = ScrollContainer.new()
	_result_receipt_scroll.name = "BattleReceiptScroll"
	_result_receipt_scroll.custom_minimum_size.y = 160
	_result_receipt_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_result_receipt_scroll.hide()
	body.add_child(_result_receipt_scroll)
	_result_details.reparent(_result_receipt_scroll)
	_result_details.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_result_details.hide()
	_result_details.custom_minimum_size.x = 0
	_result_details.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_result_details.resized.connect(_fit_result_receipt)


func _fit_result_receipt() -> void:
	if _result_details == null or not _result_details.is_visible_in_tree():
		return
	var font := _result_details.get_theme_font("font")
	var height := ceilf(font.get_height(_result_details.get_theme_font_size("font_size")) * maxi(1, _result_details.get_line_count()))
	if not is_equal_approx(_result_details.custom_minimum_size.y, height):
		_result_details.custom_minimum_size.y = height


func _sync_broadcast_identity() -> void:
	for sponsor: SponsorPlacement in [_prematch_sponsor, _result_sponsor, _event_sponsor]:
		if sponsor != null:
			sponsor.configure("match", sponsor.placement_code, str(_selected_room_id))
	if _versus_summary != null:
		var own_name := _hero_name(_find_hero(_selected_hero_id)) if _selected_hero_id != "" else ArenaText.text("arena_choose_hero")
		var opponent_name := _opponent_hero_label.text if _opponent_hero_label != null else ArenaText.text("arena_wait_opponent")
		_versus_summary.text = "%s   /   VS   /   %s" % [own_name, opponent_name]

func _on_canonical_planning(value: Dictionary) -> void:
	_apply_room_snapshot(value, "canonical_planning")


func _show_arena_feedback(key: String, values: Dictionary = {}) -> void:
	if _arena_feedback != null:
		_arena_feedback.text = ArenaText.text(key, values)
		_arena_feedback.set_meta("feedback_key", key)
		_arena_feedback.visible = key != "" and key != "arena_http_sync"


func _change_arena_language(index: int) -> void:
	ArenaText.set_locale(ArenaText.LOCALES[index])
	_localize_arena()


func _localize_arena() -> void:
	var labels := {"SettingsBtn": "arena_nav_settings", "AuctionBtn": "arena_nav_auction", "GenerateBtn": "arena_nav_generate", "ArenaBtn": "arena_nav_arena", "HeroBtn": "arena_nav_heroes", "WarehouseBtn": "arena_nav_inventory", "LogoutBtn": "arena_nav_logout", "ExitBtn": "arena_nav_hub", "OneVsOneBtn": "arena_mode_one", "FiveVsFiveBtn": "arena_mode_five", "RaidBossBtn": "arena_mode_raid", "CreateRoomBtn": "arena_create_room", "JoinRoomBtn": "arena_join_room", "RefreshRoomsBtn": "arena_refresh", "BackToModeBtn": "arena_back_to_mode", "LeaveRoomBtn": "arena_leave_room", "OpenReplayBtn": "arena_replay", "BackToArenaBtn": "arena_back_arena"}
	for node_name in labels:
		var node: Node = _find_arena_control(node_name)
		if node != null:
			node.text = ArenaText.text(labels[node_name])
	_update_arena_mode_labels()
	for node in find_children("*", "Label", true, false):
		var static_labels := {"ModeTitle": "arena_choose_mode", "RoomListTitle": "arena_available_rooms", "RoomIdHeader": "arena_room", "StatusHeader": "arena_status", "PlayersHeader": "arena_players", "YourHeroTitle": "arena_select_heroes", "CanonicalHeroDockTitle": "arena_select_heroes"}
		if static_labels.has(str(node.name)):
			node.text = ArenaText.text(static_labels[str(node.name)])
	for item in {"RoomInfoTitle": "arena_room", "OpponentInfoTitle": "arena_opponent", "MatchTitle": "arena_battle_starting"}:
		var label: Node = _find_arena_control(item)
		if label != null:
			label.text = ArenaText.text({"RoomInfoTitle": "arena_room", "OpponentInfoTitle": "arena_opponent", "MatchTitle": "arena_battle_starting"}[item])
	for node in find_children("*", "Button", true, false):
		if node.has_meta("arena_key"):
			node.text = ArenaText.text(node.get_meta("arena_key"))
	_raid_boss_btn.tooltip_text = ArenaText.text("raid_local_note" if _raid_enabled else "arena_raid_unavailable")
	if _lobby != null:
		_lobby.refresh_text()
	if _planning != null:
		_planning.refresh_text()
	if _betting_panel != null: _betting_panel.refresh_text()
	if _locale_picker != null: _locale_picker.select(ArenaText.LOCALES.find(ArenaText.current_locale()))
	if _participation_picker != null and _participation_picker.item_count > 0:
		_participation_picker.set_item_text(0,ArenaText.text("arena_my_rooms"))
	_update_ready_button_state()
	if _execution_status.has_status():
		_render_execution_status("locale_change")
	elif not _current_room.is_empty():
		_update_room_status_display()
		_update_opponent_preview()
	if _result_loaded and _current_state == ArenaState.RESULT_SCREEN:
		_show_result_screen(_last_result_payload)
	if _raid_active and _raid_flow != null:
		_on_raid_state_changed(_raid_flow.state_name(), _raid_flow.snapshot)


func _arena_session_changed(user_id: int) -> void:
	if user_id != _authenticated_user:
		_authenticated_user = user_id
		_arena_server_changed()


func _arena_server_changed() -> void:
	_room_versions.clear()
	_rooms.clear()
	_heroes.clear()
	_arena_roster.clear()
	_arena_roster_known = false
	_options_serial += 1
	_options_pending = false
	_reset_room_flow_state()
	_lobby.reset()
	_resume_id = 0
	_resume_button.hide()
	_participation_picker.clear()
	_participation_picker.add_item(ArenaText.text("arena_my_rooms"))
	_set_state(ArenaState.MODE_SELECTION)


func _restore_arena_room() -> void:
	var user: int = AppState.user_id()
	if user <= 0 or not NetworkManager.protected_session_available() or _room_action_in_progress:
		return
	_resume_serial += 1
	var serial := _resume_serial
	var context := _view_context()
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_PARTICIPATIONS)
	if serial != _resume_serial or not _same_view(context) or not response.get("ok", false):
		return
	_display_participations(response.get("items", []))
	if _current_state not in [ArenaState.MODE_SELECTION,ArenaState.ROOM_LIST] or _lobby.busy or _lobby._submitted:
		return
	var remembered := ArenaText.remembered_room(user)
	for index in range(1, _participation_picker.item_count):
		var active: Dictionary = _participation_picker.get_item_metadata(index)
		if int(active.id) == remembered:
			_offer_resume(active)
			return
	if remembered > 0:
		var recovered: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % remembered)
		if serial != _resume_serial or not _same_view(context) or remembered != ArenaText.remembered_room(user):
			return
		var exact := _as_dictionary(recovered.get("room",recovered))
		if recovered.get("ok",false) and int(exact.get("id",0)) == remembered and str(exact.get("status", "")) == "completed" and not _viewer_team_code(exact).is_empty():
			_offer_resume(exact)
			return
	if _participation_picker.item_count > 1:
		_offer_resume(_participation_picker.get_item_metadata(1))
	elif _current_state in [ArenaState.MODE_SELECTION,ArenaState.ROOM_LIST]:
		var last: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_LATEST)
		if serial == _resume_serial and _same_view(context) and last.get("ok", false) and remembered == ArenaText.remembered_room(user):
			_offer_resume(last)


func _close_room_view() -> void:
	# Keep the server room available for manual resume. Already admitted
	# heroes cannot be reused while a new options GET is in flight.
	if _execution_status.has_status() and not _execution_status.snapshot().get("terminal",false):
		var committed := _viewer_team_hero_ids(_current_room)
		for hero in _arena_roster:
			if _array_has_int(committed, int(hero.id)):
				hero["available_for_gameplay"] = false
				hero["activity"] = "room"
				hero["activity_room_id"] = _selected_room_id
		_update_admission_buttons()
	_disconnect_room_ws()
	_reset_room_flow_state(false)
	_set_state(ArenaState.ROOM_LIST)
	_fetch_arena_options()
	_restore_arena_room()


func _reconnect_arena() -> void:
	_show_arena_feedback("arena_reconnecting")
	if _current_state == ArenaState.ROOM_LIST and not _uncertain_admission.is_empty():
		await _check_admission()
		return
	if _selected_room_id > 0:
		_disconnect_room_ws()
		_connect_room_ws(_selected_room_id)
		await _refresh_room_data()
		if _execution_status.has_status():
			await _refresh_execution_status()
	else:
		await _restore_arena_room()
		if _selected_room_id <= 0 and _lobby != null:
			await _lobby.reconcile()


func _enter_matched_room(payload: Dictionary) -> void:
	var room: Dictionary = _as_dictionary(payload.get("room", payload))
	var room_id := int(room.get("id", 0))
	if room_id <= 0:
		return
	_uncertain_admission = {}
	_reconnect_button.hide()
	_show_arena_feedback("")
	if _selected_room_id != room_id:
		_reset_room_completion_guards()
	_mode = str(room.get("mode", _mode))
	_playback_requested = _return_battle.is_empty()
	_resume_button.hide()
	_lobby.detach()
	_selected_room_id = room_id
	ArenaText.remember_room(AppState.user_id(), room_id)
	_apply_room_snapshot(payload, "arena_matchmaking")
	if _selected_room_id != room_id:
		return
	if _current_room_status() in ["waiting", "planning"] and not _execution_status.has_status():
		_set_state(ArenaState.ROOM_VIEW)
	elif _current_room_status() == "completed" and not _result_loaded:
		_set_state(ArenaState.MATCH_IN_PROGRESS)
	if _current_state == ArenaState.ROOM_VIEW:
		_show_arena_feedback("arena_duel_opened" if _is_automatic_duel() else "arena_opponent_found")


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
		_exit_btn.text = "Back to PlayerHub"
		_exit_btn.tooltip_text = "Return to the player cabinet."


func _connect_bus() -> void:
	if HeroManager != null:
		if not HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
			HeroManager.heroes_loaded.connect(_on_heroes_loaded)
		if not HeroManager.hero_load_failed.is_connected(_on_heroes_failed):
			HeroManager.hero_load_failed.connect(_on_heroes_failed)






func _setup_timers() -> void:
	# Match result polling timer
	_match_check_timer = Timer.new()
	_match_check_timer.wait_time = 2.0
	_match_check_timer.one_shot = false
	_match_check_timer.timeout.connect(_on_match_check_timer)
	add_child(_match_check_timer)

	# Room list auto-refresh timer (10 seconds)
	_room_list_refresh_timer = Timer.new()
	_room_list_refresh_timer.wait_time = 20.0
	_room_list_refresh_timer.one_shot = false
	_room_list_refresh_timer.timeout.connect(_on_room_list_refresh_timer)
	add_child(_room_list_refresh_timer)

	_room_refresh_timer = Timer.new()
	_room_refresh_timer.wait_time = 2.0
	_room_refresh_timer.one_shot = false
	_room_refresh_timer.timeout.connect(_on_room_refresh_timer)
	add_child(_room_refresh_timer)

	_healing_timer = Timer.new()
	_healing_timer.one_shot = true
	_healing_timer.timeout.connect(_on_healing_timer)
	add_child(_healing_timer)


func _setup_canonical_hero_selection_panel() -> void:
	var left_box: VBoxContainer = $MainLayout/ArenaStatePanel/RoomViewPanel/LeftPanel/LeftMargin/LeftVBox as VBoxContainer
	if left_box == null:
		return
	if _hero_list != null:
		_hero_list.visible = false

	var dock_title := Label.new()
	dock_title.name = "CanonicalHeroDockTitle"
	dock_title.text = "HERO DOCK"
	dock_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	dock_title.add_theme_font_size_override("font_size", 11)
	dock_title.add_theme_color_override("font_color", Palette.CYAN)
	left_box.add_child(dock_title)

	var scroll := ScrollContainer.new()
	scroll.name = "CanonicalHeroDockScroll"
	scroll.custom_minimum_size = Vector2(0.0, 96.0)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	left_box.add_child(scroll)
	left_box.move_child(dock_title, 1)
	left_box.move_child(scroll, 2)

	_hero_dock_row = HBoxContainer.new()
	_hero_dock_row.name = "CanonicalHeroDock"
	_hero_dock_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_hero_dock_row)

	var selected_box: VBoxContainer = null
	if _selected_hero_label != null:
		selected_box = _selected_hero_label.get_parent() as VBoxContainer
	if selected_box != null:
		_selected_hero_label.visible = false
		selected_box.get_parent().get_parent().size_flags_vertical = Control.SIZE_EXPAND_FILL
		var details_scroll := ScrollContainer.new()
		details_scroll.name = "HeroDetailsScroll"
		details_scroll.custom_minimum_size.y = 180
		details_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
		details_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
		selected_box.add_child(details_scroll)
		_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
		_hero_info_panel.name = "CanonicalHeroInfoPanel"
		_hero_info_panel.source_scene = "Arena"
		_hero_info_panel.custom_minimum_size.y = 180
		_hero_info_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		details_scroll.add_child(_hero_info_panel)
		for label in _hero_info_panel.get_children():
			if label is Label:
				label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	print("[Arena] canonical hero layout applied")


func _setup_room_layout() -> void:
	_room_right_panel = _room_view_panel.get_node("RightPanel") as PanelContainer
	var shell: Control = UIManager.application_shell
	if is_instance_valid(shell) and shell.has_method("attach_page_context"):
		_room_context = VBoxContainer.new()
		_room_context.name = "ArenaRoomContext"
		_room_context.hide()
		_room_right_panel.reparent(_room_context)
		_room_right_panel.custom_minimum_size = Vector2.ZERO
		_room_right_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_room_right_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
		shell.attach_page_context(_room_context)
	resized.connect(_update_room_layout)
	_update_room_layout()


func _update_room_layout() -> void:
	var compact: bool = size.x < 1280
	_room_view_panel.get_node("LeftPanel").custom_minimum_size.x = 260 if compact else 300
	if is_instance_valid(_room_right_panel) and not is_instance_valid(_room_context):
		_room_right_panel.custom_minimum_size.x = 300 if compact else 340
	# The application reserves the context rail. Two previews and the complete
	# action row fit beside the hero information at the target page width.
	var stack_center: bool = size.x < 900 if is_instance_valid(_room_context) else compact
	var previews: BoxContainer = _vs_label.get_parent()
	previews.vertical = stack_center
	var actions: BoxContainer = _ready_btn.get_parent()
	actions.vertical = stack_center
	_fit_preparation_panes()
	for preview in [_player_preview, _opponent_preview]:
		preview.custom_minimum_size.y = 180 if compact else 220


func _on_room_list_refresh_timer() -> void:
	if _current_state == ArenaState.ROOM_LIST and NetworkManager.polling_allowed() and _room_list_inflight != _room_list_revision and not _room_action_in_progress and not _lobby.waiting and not _lobby.busy:
		print("[ARENA] Auto-refreshing room list...")
		_load_room_list()


func _on_room_refresh_timer() -> void:
	if _current_state != ArenaState.ROOM_VIEW or not NetworkManager.polling_allowed():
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
			if _lobby != null:
				_lobby.set_mode(_mode)
				_lobby.show_heroes(_arena_heroes())
				_lobby.reconcile()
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
			_connect_room_ws(_selected_room_id)
			_render_room_view()
			_refresh_room_data()

		ArenaState.MATCH_IN_PROGRESS:
			_show_arena_feedback("")
			var completed: bool = _current_room_status() == "completed" or _execution_status.snapshot().get("terminal",false) == true
			_match_status.text = ArenaText.text("arena_fetch_playback" if completed and _playback_requested else "arena_execution_waiting")
			if completed:
				_match_panel.get_node("MatchTitle").text = _ui_copy("Recorded battle","Запис бою","Nagranie walki") if _playback_requested else _ui_copy("Battle result","Результат бою","Wynik walki")
				if not _playback_requested:
					_match_status.text = _ui_copy("Loading the result…","Завантажуємо результат…","Pobieranie wyniku…")
			else:
				_match_panel.get_node("MatchTitle").text = ArenaText.text("arena_battle_starting")
			_progress_bar.indeterminate = true
			_progress_bar.show_percentage = false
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
	_sync_broadcast_identity()
	if is_instance_valid(_room_context):
		_room_context.visible = true


func _process(_delta: float) -> void:
	if is_instance_valid(_room_context):
		_room_context.visible = true
	if not NetworkManager.protected_session_available():
		return
	_poll_room_ws()
	if _current_state == ArenaState.ROOM_VIEW:
		_sync_broadcast_identity()
	if _connection_label != null:
		_connection_label.hide() # Routine transport diagnostics belong in the developer log.


func _exit_tree() -> void:
	if is_instance_valid(_room_context):
		var shell: Control = UIManager.application_shell
		if is_instance_valid(shell) and shell.has_method("detach_page_context"):
			shell.detach_page_context(_room_context)
		else:
			_room_context.queue_free()
	if is_instance_valid(UIManager.global_chat_dock):
		UIManager.global_chat_dock.detach_room_provider(self)
	if _match_check_timer:
		_match_check_timer.stop()
	if _room_list_refresh_timer:
		_room_list_refresh_timer.stop()
	if _room_refresh_timer:
		_room_refresh_timer.stop()
	_disconnect_room_ws()
	_room_chat_sends.clear()




func _render_heroes_in_list(raw: Array, list_node: ItemList) -> void:
	if list_node == null:
		return

	list_node.clear()
	_heroes.clear()

	var typed: Array[Dictionary] = []
	var hero_ids: Array[int] = []
	for h in raw:
		if h is Dictionary:
			var hero: Dictionary = h as Dictionary
			if int(hero.get("owner_id", 0)) != AppState.user_id():
				continue
			var hero_id: int = _safe_int(hero.get("id", hero.get("hero_id", 0)), 0)
			if hero_id <= 0:
				continue
			typed.append(hero)
			hero_ids.append(hero_id)

	_heroes = typed
	if _safe_int(_selected_hero_id, 0) > 0 and _find_hero(_selected_hero_id).is_empty():
		_selected_hero_id = ""
		_selected_hero_ids.clear()
	elif _is_automatic_duel() and not _hero_submit_in_progress and _viewer_team_hero_ids(_current_room).is_empty() and _safe_int(_selected_hero_id, 0) > 0 and not _hero_is_available_for_selection(_find_hero(_selected_hero_id)):
		# The server reports that the unconfirmed choice became busy elsewhere.
		_selected_hero_id = ""
		_selected_hero_ids.clear()
	print("[ARENA] available heroes loaded count=%d ids=%s" % [_heroes.size(), str(hero_ids)])
	if _hero_dock_row != null and _hero_list != null:
		_hero_list.visible = false
	if _hero_dock_row != null:
		HeroDockScript.render_into(
			_hero_dock_row,
			_heroes,
			_safe_int(_selected_hero_id, 0),
			"Arena",
			Callable(self, "_on_hero_dock_selected"),
			6,
			not _is_ready,
			"No available heroes"
		)
		HeroDockScript.refresh_active_ids(_hero_dock_row, _selected_hero_ids)

		if _heroes.is_empty():
			_update_selected_hero_details({})
			return
		_update_selected_hero_details(_find_hero(_selected_hero_id))
		return

	list_node.visible = true
	if _heroes.is_empty():
		list_node.add_item("No available heroes")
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
	if _room_list == null or not NetworkManager.protected_session_available():
		return

	_room_list_revision += 1
	var revision: int = _room_list_revision
	var context := _view_context()
	var requested_mode: String = _mode
	_room_list_inflight = revision
	if _room_list.item_count == 0:
		_room_list.add_item(ArenaText.text("arena_loading_rooms"))
		_room_list.set_item_disabled(0, true)

	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOMS_LIST + "?mode=%s&limit=50&offset=0" % _mode)
	if _room_list_inflight == revision:
		_room_list_inflight = -1
	if revision != _room_list_revision or requested_mode != _mode or not _same_view(context) or _current_state != ArenaState.ROOM_LIST:
		return
	if not res.get("ok", false):
		_room_list.clear()
		_room_list.add_item(ArenaText.text("arena_connection_retry"))
		_room_list.set_item_disabled(0, true)
		return

	var items: Array = _as_array(res.get("items", []))
	_rooms.clear()
	for it in items:
		if it is Dictionary and str(it.get("status","")) == "waiting" and _viewer_team_code(it).is_empty() and _as_array(it.get("team_b_ids", [])).is_empty():
			_rooms.append(it as Dictionary)

	_render_room_list()


func _render_room_list() -> void:
	if _room_list == null:
		return

	_room_list.clear()

	if _rooms.is_empty():
		_room_list.add_item(ArenaText.text("arena_empty_rooms"))
		_room_list.set_item_disabled(0, true)
		return

	for room: Dictionary in _rooms:
		var room_id: int = int(room.get("id", 0))
		var status: String = str(room.get("status", "unknown"))
		var team_a: Array = _as_array(room.get("team_a_ids", [])) if room.has("team_a_ids") else []
		var team_b: Array = _as_array(room.get("team_b_ids", [])) if room.has("team_b_ids") else []
		var player_count: int = team_a.size() + team_b.size()
		var text := "%s #%d · %s · %d" % [ArenaText.text("arena_room"), room_id, ArenaText.text("arena_room_" + status), player_count]
		if str(room.get("mode", "")) == "one_v_one" and _as_array(room.get("team_a_hero_ids", [])).is_empty():
			text += " · " + ArenaText.text("arena_creator_choosing")
		_room_list.add_item(text)
		if room_id == _selected_room_id:
			_room_list.select(_room_list.item_count - 1)


func _is_automatic_duel() -> bool:
	return str(_current_room.get("mode", _mode)) in ["one_v_one", "1v1"]


func _render_room_view() -> void:
	_vs_label.get_parent().visible = false
	for portrait in [_player_portrait, _opponent_portrait]:
		portrait.custom_minimum_size = Vector2(170, 260)
		portrait.size_flags_vertical = Control.SIZE_EXPAND_FILL
	# Load heroes for selection
	if _hero_list:
		var cached_heroes: Array = _arena_heroes()
		if cached_heroes.is_empty() and not _arena_roster_known:
			_hero_list.clear()
			_hero_list.add_item(ArenaText.text("arena_loading_heroes"))
			_hero_list.set_item_disabled(0, true)
			if not _options_pending:
				_fetch_arena_options()
		else:
			_render_heroes_in_list(cached_heroes, _hero_list)

	# Update room info
	if _room_id_label:
		_room_id_label.text = ArenaText.text("arena_room") + " #%d" % _selected_room_id

	_update_room_status_display()
	_update_player_preview()
	_update_opponent_preview()
	_refresh_preparation_board()


func _update_room_status_display() -> void:
	if _room_status_label == null or _room_status_detail_label == null:
		return

	var room_status: String = _current_room_status()
	if _is_automatic_duel() and room_status in ["waiting", "planning"]:
		var committed: bool = not _viewer_team_hero_ids(_current_room).is_empty()
		_room_status_label.text = ArenaText.text("arena_duel_queued" if room_status == "planning" else "arena_duel_waiting" if committed else "arena_duel_preview")
		_room_status_detail_label.text = ArenaText.text("arena_duel_persistent" if committed else "arena_duel_commit_hint")
		_update_ready_button_state()
		return
	var team_a: Array = _as_array(_current_room.get("team_a_ids", []))
	var team_b: Array = _as_array(_current_room.get("team_b_ids", []))
	var has_opponent: bool = (team_a.size() + team_b.size()) >= 2

	if room_status == "planning" and _current_room.has("execution_admission_error"):
		_room_status_label.text = ArenaText.text("arena_ready_rejected")
		_room_status_detail_label.text = ArenaText.text("arena_retry_ready")
	elif room_status == "completed":
		_room_status_label.text = ArenaText.text("arena_execution_complete")
		_room_status_detail_label.text = ArenaText.text("arena_execution_complete")
	elif room_status == "simulating":
		_room_status_label.text = ArenaText.text("arena_execution_running")
		_room_status_detail_label.text = ArenaText.text("arena_execution_running")
	elif room_status == "cancelled":
		_room_status_label.text = ArenaText.text("arena_room_cancelled")
		_room_status_detail_label.text = ArenaText.text("arena_room_cancelled")
	elif room_status == "waiting":
		_room_status_label.text = ArenaText.text("arena_wait_opponent")
		_room_status_detail_label.text = ArenaText.text("arena_ready_when_planning")
	elif room_status != "planning":
		_room_status_label.text = ArenaText.text("arena_execution_waiting")
		_room_status_detail_label.text = ArenaText.text("arena_execution_waiting")
	elif not has_opponent:
		_room_status_label.text = ArenaText.text("arena_wait_opponent")
		_room_status_detail_label.text = ArenaText.text("arena_wait_opponent")
	elif _planning_seconds_remaining() > 0 and _planning_seconds_remaining() <= 30 and not _selected_roster_is_valid_for_room():
		_room_status_label.text = ArenaText.text("arena_select_first")
		_room_status_detail_label.text = ArenaText.text("arena_planning_time", {"time": str(_planning_seconds_remaining())})
	elif not _is_ready:
		_room_status_label.text = ArenaText.text("arena_tactical_orders")
		_room_status_detail_label.text = ArenaText.text("arena_plan_editable")
	elif not _opponent_ready:
		_room_status_label.text = ArenaText.text("arena_ready_locked")
		_room_status_detail_label.text = ArenaText.text("arena_plan_frozen")
	else:
		_room_status_label.text = ArenaText.text("arena_battle_starting")
		_room_status_detail_label.text = ArenaText.text("arena_battle_starting")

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
		_opponent_name_label.text = ArenaText.text("arena_wait_opponent")
		_opponent_portrait.color = Color(0.2, 0.1, 0.1, 1)
		_set_card_hero(_opponent_card_hero_visual, {}, "b", false)
		_opponent_ready = false
		if _opponent_status_label:
			_opponent_status_label.text = ArenaText.text("arena_wait_opponent")
		if _opponent_hero_label:
			_opponent_hero_label.text = "—"
	else:
		_opponent_name_label.text = ArenaText.text("arena_opponent") + " #%d" % opponent_id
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
			_opponent_status_label.text = ArenaText.text("arena_ready_locked" if _opponent_ready else "arena_plan_editable")

		if not opponent_hero_previews.is_empty() and opponent_hero_previews[0] is Dictionary:
			var opponent_hero: Dictionary = opponent_hero_previews[0] as Dictionary
			if _opponent_hero_label:
				_opponent_hero_label.text = _hero_name(opponent_hero)
			_set_card_hero(_opponent_card_hero_visual, opponent_hero, "b", true)
		elif opponent_hero_ids.size() > 0:
			if _opponent_hero_label:
				_opponent_hero_label.text = ArenaText.text("arena_opponent")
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
				_opponent_hero_label.text = ArenaText.text("arena_choose_hero")
			_set_card_hero(_opponent_card_hero_visual, {}, "b", false)

	_update_ready_button_state()


func _start_match() -> void:
	print("[TACTICAL_ROOM] Final UI state transition room_id=%d -> MATCH_IN_PROGRESS" % _selected_room_id)
	_set_state(ArenaState.MATCH_IN_PROGRESS)


func _on_match_check_timer() -> void:
	if _current_state != ArenaState.MATCH_IN_PROGRESS or NetworkManager.connection_pause():
		return

	if _selected_room_id <= 0:
		return
	if _room_ws == null:
		_connect_room_ws(_selected_room_id)

	# Poll for match result
	_check_match_result()


func _check_match_result() -> void:
	if _execution_status.has_status():
		_refresh_execution_status()
		return
	_fetch_room_result("match_timer")


func _show_result_screen(result: Dictionary) -> void:
	_show_arena_feedback("")
	_last_result_payload = result.duplicate(true)
	_result_account_text = ""
	_result_final_state_lines.clear()
	var viewer_team: String = str(result.get("viewer_team", _viewer_team_code(_current_room))).to_lower()
	var winner_team: String = str(result.get("winner_team", "")).to_lower()
	var viewer_outcome: String = str(result.get("viewer_outcome", "")).to_lower()
	var is_victory: bool = viewer_outcome == "victory"
	if _execution_status.technical_cancelled():
		viewer_outcome = "technical_cancelled"
		is_victory = false
	if viewer_outcome == "":
		if winner_team == "" or winner_team == "draw" or winner_team == "none":
			viewer_outcome = "draw"
		elif winner_team == viewer_team:
			viewer_outcome = "victory"
			is_victory = true
		else:
			viewer_outcome = "defeat"

	if _result_title:
		if _execution_status.technical_cancelled():
			_result_title.text = ArenaText.text("arena_result_interrupted")
		elif viewer_outcome == "draw":
			_result_title.text = ArenaText.text("arena_result_draw")
		else:
			_result_title.text = ArenaText.text("arena_result_victory" if is_victory else "arena_result_defeat")

	_render_result_details(result, [])

	var result_room_id: int = int(result.get("room_id", _selected_room_id))
	_set_open_replay_button_state(false, "Checking backend replay availability.")
	_ensure_result_return_button()
	if _return_hub_result_btn != null:
		_return_hub_result_btn.disabled = false

	print("[TACTICAL_ROOM] Final UI state transition room_id=%d -> RESULT_SCREEN outcome=%s winner_team=%s" % [
		_selected_room_id,
		viewer_outcome,
		winner_team,
	])
	_set_state(ArenaState.RESULT_SCREEN)
	call_deferred("_refresh_replay_button_availability", result_room_id)
	call_deferred("_refresh_user_and_money")


func _render_result_details(result: Dictionary, final_state_lines: Array) -> void:
	if _result_details == null:
		return
	if is_instance_valid(_moment_label):
		_moment_label.text = TacticMoments.describe(_moments)
		_moment_label.visible = not _moment_label.text.is_empty() and not _execution_status.technical_cancelled()
	_result_final_state_lines = final_state_lines.duplicate()
	if _execution_status.technical_cancelled():
		final_state_lines = []
		_result_final_state_lines.clear()
	var viewer_team := str(result.get("viewer_team", _viewer_team_code(_current_room))).to_lower()
	var winner_team := str(result.get("winner_team", "")).to_lower()
	var outcome := str(result.get("viewer_outcome", "")).to_lower()
	if outcome.is_empty():
		outcome = "draw" if winner_team in ["", "draw", "none"] else ("victory" if winner_team == viewer_team else "defeat")
	var detail_lines: Array[String] = []
	if _execution_status.technical_cancelled():
		detail_lines.append(ArenaText.text("arena_result_no_rewards"))
		if _execution_status.snapshot().get("replay_available", false):
			detail_lines.append(ArenaText.text("arena_result_partial_replay"))
	else:
		detail_lines.append(ArenaText.text("arena_result_" + outcome + "_detail"))
	detail_lines.append(RewardPresentation.summary(result, AppState.user_id(), _result_battle_uuid()))
	if not _execution_status.technical_cancelled():
		var combat_xp := preload("res://scripts/ui/components/LessonWords.gd").combat_receipt(result.get("combat_xp"))
		if not combat_xp.is_empty():
			detail_lines.append(combat_xp)
	if not _result_account_text.is_empty():
		detail_lines.append(_result_account_text)
	if not final_state_lines.is_empty():
		detail_lines.append(ResultWords.text("result_final_state") + ":")
		for raw_line in final_state_lines:
			detail_lines.append(str(raw_line))
	_result_details.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_result_details.add_theme_font_size_override("font_size", 14)
	_result_details.text = "\n".join(detail_lines)
	_fit_result_receipt.call_deferred()
	if _result_summary != null:
		if _execution_status.technical_cancelled():
			_result_title.add_theme_color_override("font_color", Palette.GOLD)
			var code: Variant = _execution_status.snapshot().get("error_code")
			if code is String and code == "EXECUTION_SOURCE_MISMATCH":
				_result_summary.text = _ui_copy(
					"The server was updated during this battle, so the battle was cancelled. There is no winner. Your heroes are free again and all bets were returned. You can start a new battle.",
					"Сервер оновили під час цього бою, тому бій скасовано. Переможця немає. Ваші герої знову вільні, усі ставки повернено. Можна починати новий бій.",
					"Serwer został zaktualizowany podczas tej bitwy, dlatego ją anulowano. Nie ma zwycięzcy. Twoi bohaterowie są znów wolni, a wszystkie zakłady zwrócono. Możesz rozpocząć nową bitwę.")
			else:
				_result_summary.text = _ui_copy(
					"The server could not finish this battle. No winner or rewards were assigned. Check your heroes, then return to the arena to try again.",
					"Сервер не зміг завершити цей бій. Переможця й нагород не визначено. Перевірте стан героїв і поверніться на Арену, щоб повторити спробу.",
					"Serwer nie mógł zakończyć bitwy. Nie przyznano zwycięstwa ani nagród. Sprawdź bohaterów i wróć na arenę, aby spróbować ponownie.")
			if code is String and not code.is_empty():
				_result_details.text += "\n" + _ui_copy("Diagnostic code: ", "Код діагностики: ", "Kod diagnostyczny: ") + code
		else:
			_result_title.add_theme_color_override("font_color", Palette.CYAN)
			var credit := RewardPresentation.credit(result, AppState.user_id(), _result_battle_uuid())
			_result_summary.text = ArenaText.text("arena_result_" + outcome + "_detail")
			if not credit.is_empty():
				_result_summary.text += "\n" + credit
			_result_summary.text += "\n" + _ui_copy("Watch the replay or prepare your squad for the next battle.", "Перегляньте повтор або підготуйте загін до наступного бою.", "Obejrzyj powtórkę lub przygotuj drużynę do kolejnej bitwy.")


func _result_origin() -> String:
	return ServerConfig.base_url()


func _result_battle_uuid() -> String:
	if _execution_status.has_status():
		return str(_execution_status.snapshot().get("battle_uuid", ""))
	return str(_last_result_payload.get("battle_uuid", ""))


func _result_context() -> Dictionary:
	return {"user_id": AppState.user_id(), "token": str(AppState.session_epoch()), "origin": _result_origin(), "room_id": _selected_room_id, "revision": _result_request_revision, "battle_uuid": _result_battle_uuid()}


func _same_result_context(context: Dictionary) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and int(context.user_id) == AppState.user_id() and str(context.token) == str(AppState.session_epoch()) and str(context.origin) == _result_origin() and int(context.room_id) == _selected_room_id and int(context.revision) == _result_request_revision and str(context.battle_uuid) == _result_battle_uuid()


func _result_get(endpoint: String) -> Dictionary:
	return await NetworkManager.get_json(endpoint)


func _refresh_result_final_state_summary(room_id: int, battle_uuid: String) -> void:
	# A verified recovery checkpoint is not the battle's final combat state.
	if _execution_status.technical_cancelled():
		return
	if room_id <= 0 or battle_uuid.strip_edges() == "":
		return
	var context := _result_context()
	var response: Dictionary = await _result_get(ApiRoutes.COMBAT_REPLAY_CHECKPOINTS % battle_uuid)
	if not _same_result_context(context) or str(context.battle_uuid) != battle_uuid:
		return
	if not bool(response.get("ok", false)):
		print("[TACTICAL_ROOM] Result final state fetch failed room_id=%d battle_uuid=%s status=%s error=%s" % [
			room_id,
			battle_uuid,
			str(response.get("_status_code", "")),
			str(response.get("error", "")),
		])
		return
	var final_state_lines: Array[String] = _final_state_lines_from_checkpoints(_as_array(response.get("checkpoints", [])))
	if final_state_lines.is_empty():
		print("[TACTICAL_ROOM] Result final state unavailable room_id=%d battle_uuid=%s reason=no_final_checkpoint_states" % [
			room_id,
			battle_uuid,
		])
		return
	if _last_result_payload.is_empty() or room_id != int(_last_result_payload.get("room_id", _selected_room_id)):
		print("[TACTICAL_ROOM] Result final state ignored room_id=%d reason=stale_result" % room_id)
		return
	_render_result_details(_last_result_payload, final_state_lines)
	print("[TACTICAL_ROOM] Result final states displayed room_id=%d battle_uuid=%s count=%d" % [
		room_id,
		battle_uuid,
		final_state_lines.size(),
	])


func _final_state_lines_from_checkpoints(checkpoints: Array) -> Array[String]:
	var final_checkpoint: Dictionary = {}
	for raw_checkpoint in checkpoints:
		var checkpoint: Dictionary = _as_dictionary(raw_checkpoint)
		if checkpoint.is_empty():
			continue
		var metadata: Dictionary = _as_dictionary(checkpoint.get("metadata", {}))
		if str(metadata.get("checkpoint_kind", "")).to_lower() == "final":
			final_checkpoint = checkpoint
	if final_checkpoint.is_empty() and not checkpoints.is_empty():
		final_checkpoint = _as_dictionary(checkpoints[checkpoints.size() - 1])
	var states: Array = _as_array(final_checkpoint.get("combatant_states", []))
	var lines: Array[String] = []
	for raw_state in states:
		var state: Dictionary = _as_dictionary(raw_state)
		if state.is_empty():
			continue
		var team_id: String = str(state.get("team_id", "?")).to_upper()
		var hero_id: int = _safe_int(state.get("hero_id", 0), 0)
		var combatant_id: String = str(state.get("combatant_id", "")).strip_edges()
		var hp: int = _safe_int(state.get("hp", state.get("current_hp", 0)), 0)
		# Final checkpoints may omit the maximum. Current HP and primary health
		# are not authoritative maxima; show unknown rather than inventing one.
		var max_hp: int = _safe_int(state.get("max_hp", 0), 0)
		var max_hp_text: String = str(max_hp) if max_hp > 0 else "—"
		var runtime_state: String = str(state.get("state", state.get("runtime_state", ""))).to_lower()
		var death_state: String = ResultWords.text("result_defeated" if runtime_state == "dead" or hp <= 0 else "result_alive")
		var label: String = ResultWords.text("result_hero") % hero_id if hero_id > 0 else combatant_id
		lines.append(ResultWords.text("result_state_line") % [
			team_id,
			label,
			max(0, hp),
			max_hp_text,
			death_state,
		])
	return lines






func _find_hero(hero_id: Variant) -> Dictionary:
	return _find_available_hero_by_id(hero_id)


func _find_available_hero_by_id(hero_id: Variant) -> Dictionary:
	var requested_id: int = _safe_int(hero_id, 0)
	if requested_id <= 0:
		return {}
	if _arena_roster_known:
		return _find_hero_in_collection(_arena_roster, requested_id)
	var cached_hero: Dictionary = _find_hero_in_collection(_heroes, requested_id)
	if not cached_hero.is_empty():
		return cached_hero
	if HeroManager != null and HeroManager.has_method("get_heroes"):
		var manager_heroes: Array = HeroManager.get_heroes()
		var manager_hero: Dictionary = _find_hero_in_collection(manager_heroes, requested_id)
		if not manager_hero.is_empty():
			if _find_hero_in_collection(_heroes, requested_id).is_empty():
				_heroes.append(manager_hero)
			return manager_hero
	return {}


func _find_hero_in_collection(collection: Array, requested_id: int) -> Dictionary:
	for raw_hero in collection:
		if not (raw_hero is Dictionary):
			continue
		var hero: Dictionary = raw_hero as Dictionary
		var available_id: int = _safe_int(hero.get("id", hero.get("hero_id", 0)), 0)
		if available_id == requested_id:
			return hero
	return {}


func _available_hero_ids_debug() -> Array[int]:
	var ids: Array[int] = []
	for hero: Dictionary in _heroes:
		ids.append(_safe_int(hero.get("id", hero.get("hero_id", 0)), 0))
	return ids


func _available_hero_id_types_debug() -> Array[String]:
	var types: Array[String] = []
	for hero: Dictionary in _heroes:
		var raw_id: Variant = hero.get("id", hero.get("hero_id", null))
		types.append(_variant_type_name(raw_id))
	return types


func _variant_type_name(value: Variant) -> String:
	match typeof(value):
		TYPE_NIL:
			return "nil"
		TYPE_BOOL:
			return "bool"
		TYPE_INT:
			return "int"
		TYPE_FLOAT:
			return "float"
		TYPE_STRING:
			return "string"
		TYPE_DICTIONARY:
			return "dictionary"
		TYPE_ARRAY:
			return "array"
		_:
			return "type_%d" % typeof(value)


func _selected_hero_is_available() -> bool:
	var ids: Array[int] = _selected_room_hero_ids()
	if ids.is_empty():
		return false
	for hero_id in ids:
		var hero: Dictionary = _find_hero(str(hero_id))
		if hero.is_empty() or not _hero_is_available_for_selection(hero):
			return false
	return true


func _hero_is_available_for_selection(hero: Dictionary) -> bool:
	if int(hero.get("owner_id", 0)) != AppState.user_id():
		return false
	if hero.get("activity") == "room":
		return _selected_room_id > 0 and int(hero.get("activity_room_id",0)) == _selected_room_id and _array_has_int(_viewer_team_hero_ids(_current_room), int(hero.get("id",0)))
	var value: Variant = hero.get("available_for_gameplay", hero.get("available", true))
	if value is bool:
		return bool(value)
	if value is int:
		return int(value) != 0
	if value is float:
		return float(value) != 0.0
	if value is String:
		var text: String = (value as String).strip_edges().to_lower()
		if text in ["false", "no", "0", "unavailable"]:
			return false
	return true


func _update_selected_hero_details(hero: Dictionary) -> void:
	if _hero_info_panel != null:
		if hero.is_empty():
			_hero_info_panel.clear()
		else:
			_hero_info_panel.combat_mode = _mode
			_hero_info_panel.render(hero, {}, [], false)
		return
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
	return Stats.role(hero.get("primary_role", hero.get("role")))


func _hero_generation(hero: Dictionary) -> int:
	var generation_value: Variant = hero.get("hero_generation_level", hero.get("generation_level", hero.get("level", 1)))
	return max(1, _safe_int(generation_value, 1))


func _hero_hp_text(hero: Dictionary) -> String:
	return Stats.hp_text(hero)


func _hero_core_stats_teaser(hero: Dictionary) -> String:
	return Stats.primary_text(hero)


func _hero_derived_stats_teaser(hero: Dictionary) -> String:
	return HeroInfoPanelScript.combat_stats_text(hero)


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
	_account_request_revision += 1
	var account_revision := _account_request_revision
	var context := _result_context()
	var me: Dictionary = await _result_get(ApiRoutes.AUTH_ME)
	if account_revision != _account_request_revision or not _same_result_context(context):
		return
	if me.get("ok", false) and int(me.get("id", 0)) == int(context.user_id):
		AppState.consume_authenticated_me_response(me)
		_result_account_text = ResultWords.text("reward_current_account") % [AppState.balance(), str(me.get("reserved", "0"))]
	else:
		_result_account_text = ResultWords.text("reward_account_unavailable")
	if _money_label:
		_money_label.text = "\u25c8 %s" % AppState.balance()
	if not _last_result_payload.is_empty():
		_render_result_details(_last_result_payload, _result_final_state_lines)


func _setup_chat(_manager: Node) -> void:
	var dock: Control = UIManager.global_chat_dock
	if not is_instance_valid(dock):
		return
	_chat_binding = dock.binding
	_chat_messages = dock.messages
	_chat_input = dock.input
	_room_tab_btn = dock.room_tab
	dock.attach_room_provider(self)
	_current_chat_channel = _chat_binding._channel


func _on_chat_channel_changed(channel: String) -> void:
	_current_chat_channel = channel
	if channel == "room" and _selected_room_id > 0 and is_instance_valid(UIManager.global_chat_dock):
		UIManager.global_chat_dock._last_room_id = _selected_room_id
	if is_instance_valid(_room_tab_btn):
		_room_tab_btn.set_pressed_no_signal(channel == "room")


func _switch_chat_channel(channel: String) -> void:
	if not is_instance_valid(_chat_binding):
		return
	if channel == "room":
		var revision: int = _chat_binding.show_room(_selected_room_id)
		_chat_binding.set_room_sending(_room_chat_sends.has(_selected_room_id))
		if _selected_room_id > 0 and revision >= 0:
			_load_room_chat_history(_selected_room_id, revision)
	else:
		_chat_binding.switch_channel(channel)


func _append_chat_line(author: String, msg: String) -> void:
	if is_instance_valid(_chat_binding):
		_chat_binding.append_message({"nickname": author, "text": msg})


func _request_room_chat_history(room_id: int) -> Dictionary:
	return await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_CHAT_HISTORY % room_id)


func _load_room_chat_history(room_id: int, revision: int) -> void:
	print("[TACTICAL_ROOM] Chat history request room_id=%d" % room_id)
	var response: Dictionary = await _request_room_chat_history(room_id)
	if not is_inside_tree() or is_queued_for_deletion() or _selected_room_id != room_id:
		return
	var history: Array = []
	for item in _as_array(response.get("items", [])):
		if item is Dictionary and int(item.get("room_id", room_id)) == room_id:
			history.append(_room_chat_message(item))
	var error: String = ""
	if not response.get("ok", false):
		print("[TACTICAL_ROOM] Chat history failure room_id=%d status=%s error=%s" % [
			room_id,
			str(response.get("_status_code", "")),
			str(response.get("error", "unknown")),
		])
		error = preload("res://scripts/ui/components/ChatPresentationText.gd").text("room_history_unavailable")
	_chat_binding.finish_history(revision, history, error)


func _append_room_chat_message(message: Dictionary, _source: String) -> void:
	if _selected_room_id <= 0 or int(message.get("room_id", _selected_room_id)) != _selected_room_id:
		return
	_chat_binding.receive_message("room", _room_chat_message(message))


func _room_chat_message(message: Dictionary) -> Dictionary:
	return {
		"id": int(message.get("id", message.get("message_id", 0))),
		"sender_id": int(message.get("sender_user_id", message.get("sender_id", 0))),
		"room_id": int(message.get("room_id", _selected_room_id)),
		"nickname": message.get("sender_name", ""),
		"text": message.get("text", ""),
		"created_at": message.get("created_at", ""),
	}


func _clear_room_chat() -> void:
	_room_chat_sends.clear()
	if is_instance_valid(UIManager.global_chat_dock):
		UIManager.global_chat_dock._last_room_id = 0
	if is_instance_valid(_chat_binding):
		_chat_binding.forget_rooms()


#
# Mode Selection Handlers
#

func _on_mode_1v1_selected() -> void:
	_hide_canonical_raid()
	print("[ARENA] 1v1 mode selected")
	_mode = "one_v_one"
	_set_state(ArenaState.ROOM_LIST)


func _on_mode_5v5_selected() -> void:
	_hide_canonical_raid()
	_mode = "five_v_five"
	_set_state(ArenaState.ROOM_LIST)
	_show_arena_feedback("arena_manual_five")


func _refresh_raid_availability() -> void:
	if AppState.user_id() <= 0:
		return
	var request_user := AppState.user_id()
	var request_token := AppState.access_token()
	var request_origin := ServerConfig.base_url()
	var response: Dictionary = await _raid_flow._guarded_get(ApiRoutes.RAID_V2_CATALOG)
	if not is_inside_tree() or request_user != AppState.user_id() or request_token != AppState.access_token() or request_origin != ServerConfig.base_url():
		return
	_raid_enabled = response.get("ok", false) and response.get("feature_enabled") == true and str(response.get("local_profile", "")) == "mvp_raid_nonfatal_v1"
	_raid_boss_btn.disabled = not _raid_enabled
	_raid_boss_btn.tooltip_text = ArenaText.text("raid_local_note" if _raid_enabled else "arena_raid_unavailable")


func _raid_session_changed(_user_id := 0) -> void:
	if not is_inside_tree():
		return
	if _raid_flow != null:
		_raid_flow.state_changed.disconnect(_on_raid_state_changed)
		_raid_flow.flow_error.disconnect(_on_raid_flow_error)
	_raid_flow = RaidClientFlowScript.new()
	_raid_flow.state_changed.connect(_on_raid_state_changed)
	_raid_flow.flow_error.connect(_on_raid_flow_error)
	_raid_enabled = false
	_raid_busy = false
	_raid_polling = false
	_raid_projection_loaded = false
	_raid_projection_loading = false
	_raid_projection_room_id = ""
	_raid_boss_btn.disabled = true
	_hide_canonical_raid()
	if _raid_surface != null:
		_clear_raid_surface()
	_refresh_raid_availability()


func _on_mode_raid_selected() -> void:
	if not _raid_enabled or _raid_flow == null or _raid_busy:
		_show_arena_feedback("arena_raid_unavailable")
		return
	_raid_active = true
	_refresh_kept_hp()
	var backdrop := get_node_or_null("OrbitalBackdrop")
	if backdrop != null:
		backdrop.set_route("Raid")
	_set_state(ArenaState.MODE_SELECTION)
	_mode_selection_panel.get_node("ModeButtons").hide()
	_mode_selection_panel.get_node("ModeTitle").hide()
	_ensure_raid_surface()
	_raid_scroll.show()
	_raid_busy = true
	_render_raid_message(ArenaText.text("raid_loading"))
	var saved := _raid_flow.saved_room_id()
	if not saved.is_empty():
		await _raid_flow.reconnect(saved)
	else:
		await _raid_flow.load_catalog()
		if _raid_active and _raid_flow.last_error.is_empty():
			await _raid_flow.load_calendar()
			var catalog := _raid_flow.catalog.duplicate(true)
			catalog.calendar = _raid_flow.calendar
			_render_raid_catalog(catalog)
	_raid_busy = false
	_sync_raid_buttons()


## The raid lobby offers heroes from the hero list, which is not read again after a battle.
func _heroes_with_hp() -> Array:
	return HeroManager.get_heroes().map(func(hero: Variant) -> Variant:
		var kept := HeroHp.of(_find_hero_in_collection(_arena_roster, int(hero.get("id", 0)))) if hero is Dictionary else {}
		return hero if kept.is_empty() else hero.merged({"hp_recovery": kept, "current_hp": kept.get("current_hp")}, true))


func _refresh_kept_hp() -> void:
	if _arena_roster.any(func(hero: Dictionary) -> bool: return not HeroHp.of(hero).is_empty()):
		_fetch_arena_options()


func _hide_canonical_raid() -> void:
	_raid_active = false
	var backdrop := get_node_or_null("OrbitalBackdrop")
	if backdrop != null:
		backdrop.set_route("Arena")
	if _raid_scroll != null:
		_raid_scroll.hide()
	if _mode_selection_panel != null:
		_mode_selection_panel.get_node("ModeButtons").show()
		_mode_selection_panel.get_node("ModeTitle").show()


func _on_raid_state_changed(next_state: String, value: Dictionary) -> void:
	if not _raid_active:
		return
	match next_state:
		"CATALOG":
			if value.has("bosses"):
				_render_raid_catalog(value)
		"BOSS_DETAILS": _render_raid_boss_details(value)
		"ROOM_LIST": _render_raid_room_list(value)
		"ROOM_LOBBY", "LOCKED", "STARTING", "IN_COMBAT": _render_raid_room_state(next_state, value)
		"PROCESSING_RESULT": _render_raid_message(ArenaText.text("raid_processing"))
		"RESULT": _render_raid_result(value)
		"REPLAY_AVAILABLE": pass # The normal replay button performs the navigation.
		"ERROR": _render_raid_message(ArenaText.text("raid_error", {"code": str(value.get("code", "SERVER_ERROR"))}))


func _on_raid_flow_error(code: String, _message: String) -> void:
	print("[ARENA][RAID] error code=%s" % code)


func _ensure_raid_surface() -> VBoxContainer:
	if _raid_surface != null and is_instance_valid(_raid_surface):
		return _raid_surface
	_raid_scroll = ScrollContainer.new()
	_raid_scroll.name = "CanonicalRaidScroll"
	_raid_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_raid_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_raid_scroll.custom_minimum_size.y = 180
	_mode_selection_panel.add_child(_raid_scroll)
	_raid_surface = VBoxContainer.new()
	_raid_surface.name = "CanonicalRaidSurface"
	_raid_surface.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_raid_surface.add_theme_constant_override("separation", 8)
	_raid_scroll.add_child(_raid_surface)
	return _raid_surface


func _clear_raid_surface(keep_sponsor := false) -> void:
	var surface := _ensure_raid_surface()
	for child: Node in surface.get_children():
		if child == _raid_sponsor:
			if not keep_sponsor:
				_raid_sponsor.hide()
				_raid_sponsor.configure_raid("", "raid_room_card")
			continue
		surface.remove_child(child)
		child.queue_free()


func _configure_raid_sponsor(room_id: String, code: String, battle_uuid := "") -> void:
	if _raid_sponsor == null or not is_instance_valid(_raid_sponsor):
		_raid_sponsor = SponsorPlacement.new()
		_raid_sponsor.compact = true
		_ensure_raid_surface().add_child(_raid_sponsor)
	_raid_sponsor.configure_raid(room_id, code, battle_uuid)
	_raid_sponsor.visible = SponsorPlacement.canonical_raid_uuid(room_id)
	_raid_surface.move_child(_raid_sponsor, 0)


func _raid_label(text: String) -> Label:
	var label := Label.new()
	label.text = text
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ensure_raid_surface().add_child(label)
	return label


func _raid_button(key: String, node_name: String, handler: Callable, disabled := false) -> Button:
	var button := Button.new()
	button.name = node_name
	button.text = ArenaText.text(key)
	button.set_meta("arena_key", key)
	button.set_meta("raid_disabled", disabled)
	button.custom_minimum_size.y = 36
	button.disabled = disabled or _raid_busy
	button.pressed.connect(handler)
	_ensure_raid_surface().add_child(button)
	return button


func _sync_raid_buttons() -> void:
	if _raid_surface == null:
		return
	for node: Node in _raid_surface.find_children("*", "Button", true, false):
		node.disabled = _raid_busy or bool(node.get_meta("raid_disabled", false))


func _raid_common_buttons() -> void:
	_raid_pending_create_control()
	_raid_button("raid_browse", "RaidBrowseRooms", _on_browse_canonical_raid_rooms)
	_raid_button("raid_back", "RaidBackCatalog", _on_raid_catalog_pressed)


func _raid_pending_create_control() -> void:
	var pending := _raid_flow._pending_create()
	if pending.is_empty():
		return
	_raid_label(ArenaText.text("raid_create_unconfirmed"))
	_raid_button("raid_create_retry", "RaidRetryCreate", _on_retry_canonical_raid_creation, pending.has("corrupt"))


func _on_retry_canonical_raid_creation() -> void:
	await _raid_command("retry_pending_create", [])


func _raid_current_status(boss: Dictionary) -> String:
	var current := str(boss.get("current_incarnation_id", ""))
	var state := str(boss.get("current_incarnation_state", ""))
	if current.is_empty():
		return ArenaText.text("raid_closed")
	if state == "ALIVE":
		return ArenaText.text("raid_current_available", {"incarnation": current})
	var deadline := "" if boss.get("current_respawn_at") == null else str(boss.get("current_respawn_at"))
	return ArenaText.text("raid_current_wait", {"state": state, "deadline": deadline}) if not deadline.is_empty() else ArenaText.text("raid_closed")


func _render_raid_message(message: String) -> void:
	_clear_raid_surface()
	_raid_label(message)
	if not _raid_flow.room.is_empty():
		_raid_button("raid_refresh", "RaidRefreshRoom", _on_refresh_canonical_raid_room.bind(str(_raid_flow.room.get("id", ""))))
	_raid_common_buttons()


func _on_raid_catalog_pressed() -> void:
	if _raid_busy:
		return
	_raid_busy = true
	await _raid_flow.load_catalog()
	if _raid_active:
		await _raid_flow.load_calendar()
		var payload := _raid_flow.catalog.duplicate(true)
		payload.calendar = _raid_flow.calendar
		_render_raid_catalog(payload)
	_raid_busy = false
	_sync_raid_buttons()


func _render_raid_catalog(payload: Dictionary) -> void:
	_clear_raid_surface()
	_raid_label(ArenaText.text("raid_title"))
	_raid_label(ArenaText.text("raid_local_note"))
	var bosses: Array = payload.get("bosses", []) if payload.get("bosses", []) is Array else []
	for raw: Variant in bosses:
		if not raw is Dictionary:
			continue
		var boss: Dictionary = raw
		_raid_label(str(boss.get("display_name", boss.get("canonical_code", ""))))
		_raid_label(_raid_current_status(boss))
		_raid_button("raid_details", "RaidBossDetails_" + str(boss.get("id", "")), _on_raid_boss_details.bind(str(boss.get("id", ""))))
	if bosses.is_empty():
		_raid_label(ArenaText.text("raid_closed"))
	_raid_button("raid_browse", "RaidBrowseRooms", _on_browse_canonical_raid_rooms)
	var saved := _raid_flow.saved_room_id()
	if not saved.is_empty():
		_raid_button("raid_resume", "RaidResumeRoom", _on_join_canonical_raid_room.bind(saved))
	var other := _raid_flow.other_completed_room_id()
	if not other.is_empty():
		_raid_button("raid_previous_result", "RaidOtherSavedResult", _on_join_canonical_raid_room.bind(other))
	_raid_pending_create_control()


func _on_raid_boss_details(identity_id: String) -> void:
	if identity_id.is_empty() or _raid_busy:
		return
	_raid_selected_identity_id = identity_id
	_raid_busy = true
	_sync_raid_buttons()
	await _raid_flow.select_boss(identity_id)
	_raid_busy = false
	_sync_raid_buttons()


func _raid_localized(value: Variant) -> String:
	if value is Dictionary:
		return str(value.get(ArenaText.current_locale(), value.get("en", "")))
	return "" if value == null else str(value)


func _render_raid_boss_details(details: Dictionary) -> void:
	_clear_raid_surface()
	var boss := _as_dictionary(details.get("boss", {}))
	_raid_label(str(boss.get("display_name", "")))
	_raid_label(ArenaText.text("raid_local_note"))
	_raid_label(_raid_current_status(boss))
	var policy := _as_dictionary(boss.get("policy_snapshot", {}))
	var selected := _raid_alive_incarnation(details)
	var is_warden_r2 := WardenKitText.is_matching_revision(selected, boss)
	var frozen_policy := _as_dictionary(_as_dictionary(selected.get("boss_state_snapshot", {})).get("boss_definition", {}))
	# An identity can outlive a content revision. Never present its older
	# description or statistics as the selected r2 incarnation's definition.
	var presentation_policy := frozen_policy if is_warden_r2 else policy
	var description := _raid_localized(presentation_policy.get("description_localized", presentation_policy.get("description", "")) if is_warden_r2 else details.get("description", policy.get("description_localized", policy.get("description", boss.get("description", "")))))
	if not description.is_empty():
		_raid_label(description)
	_raid_label(ArenaText.text("raid_boss_info", {"level": str(boss.get("current_level", "?")), "capacity": str(boss.get("max_heroes", 5))}))
	if is_warden_r2:
		_render_warden_kit()
	var parameters := _as_dictionary(presentation_policy.get("boss_combatant", {} if is_warden_r2 else selected.get("boss_state_snapshot", {})))
	if not parameters.is_empty():
		var values := {}
		for key: String in ["max_hp", "starting_stamina", "attack_power", "armor_efficiency", "basic_attack_interval_ticks", "move_speed_cm_per_tick"]:
			if parameters.has(key):
				values[key] = parameters[key]
		_raid_label(ArenaText.text("raid_parameters") + " " + JSON.stringify(values))
	var loot: Array = details.get("loot_preview", []) if details.get("loot_preview", []) is Array else []
	_raid_label(ArenaText.text("raid_loot"))
	for raw: Variant in loot:
		if raw is Dictionary:
			_raid_label(ArenaText.text("raid_loot_item", {"name": str(raw.get("display_name", raw.get("item_name", ""))), "quantity": str(raw.get("quantity", raw.get("base_amount", ""))), "chance": str(float(raw.get("chance", 0)) * 100.0)}))
	var contribution := _as_dictionary(policy.get("contribution_policy", {}))
	_raid_label(ArenaText.text("raid_loot_eligibility", {"share": str(float(contribution.get("minimum_share", 0)) * 100.0)}))
	_raid_label(ArenaText.text("raid_autonomous"))
	_raid_button("raid_create", "RaidCreateRoom", _on_create_canonical_raid_room, selected.is_empty() or not _raid_flow._pending_create().is_empty())
	if selected.is_empty():
		_raid_label(ArenaText.text("raid_closed"))
	_raid_common_buttons()


func _render_warden_kit() -> void:
	_raid_label(WardenKitText.text("title"))
	for group: Array in [["attacks", ["stone_fist", "vault_breaker", "stone_sweep", "fault_slam"]], ["traits", ["stone_plates", "exposed_core", "colossus_mass"]]]:
		_raid_label(WardenKitText.text(str(group[0])))
		for key: String in group[1]:
			var label := _raid_label("• " + WardenKitText.text(key))
			label.name = "WardenKit_" + key
			label.mouse_filter = Control.MOUSE_FILTER_STOP
			label.tooltip_text = WardenKitText.text(key + "_tip")
	_raid_label(WardenKitText.text("phases") + ": " + ", ".join([WardenKitText.text("sealed_guardian"), WardenKitText.text("cracked_shell"), WardenKitText.text("unstable_core")]))


func _raid_alive_incarnation(details: Dictionary) -> Dictionary:
	var current := str(_as_dictionary(details.get("boss", {})).get("current_incarnation_id", ""))
	if current.is_empty():
		return {}
	for raw: Variant in _as_array(details.get("incarnations", [])):
		if raw is Dictionary and str(raw.get("id", "")) == current and str(raw.get("state", "")) == "ALIVE":
			return raw
	return {}


func _on_browse_canonical_raid_rooms() -> void:
	if _raid_busy:
		return
	_raid_busy = true
	_sync_raid_buttons()
	await _raid_flow.list_rooms({"state": "PREPARING"})
	_raid_busy = false
	_sync_raid_buttons()


func _render_raid_room_list(payload: Dictionary) -> void:
	_clear_raid_surface()
	_raid_label(ArenaText.text("raid_rooms"))
	var rooms: Array = payload.get("items", []) if payload.get("items", []) is Array else []
	for raw: Variant in rooms:
		if raw is Dictionary:
			_raid_label(ArenaText.text("raid_room_info", {"room": str(raw.get("id", "")), "state": str(raw.get("state", "")), "queue": str(raw.get("queue_status", ""))}))
			_raid_button("raid_join", "RaidJoinRoom_" + str(raw.get("id", "")), _on_join_canonical_raid_room.bind(str(raw.get("id", ""))))
	if rooms.is_empty():
		_raid_label(ArenaText.text("raid_no_rooms"))
	_raid_button("raid_back", "RaidBackCatalog", _on_raid_catalog_pressed)


func _on_join_canonical_raid_room(room_id: String) -> void:
	if _raid_busy or room_id.is_empty():
		return
	_raid_busy = true
	_sync_raid_buttons()
	await _raid_flow.reconnect(room_id)
	_raid_busy = false
	_sync_raid_buttons()


func _raid_participants(room_snapshot: Dictionary) -> Array:
	return _as_array(room_snapshot.get("participants", [])).filter(func(raw: Variant): return raw is Dictionary and str(raw.get("participant_state", "ACTIVE")) == "ACTIVE")


func _render_raid_room_state(_next_state: String, room_snapshot: Dictionary) -> void:
	_clear_raid_surface(true)
	var room_id := str(room_snapshot.get("id", ""))
	_configure_raid_sponsor(room_id, "raid_room_card")
	var state := str(room_snapshot.get("state", "PREPARING"))
	var participants := _raid_participants(room_snapshot)
	var raid_board: VBoxContainer = load("res://scripts/arena/PreparationBoard.gd").new()
	raid_board.name = "RaidPreparationBoard"
	_ensure_raid_surface().add_child(raid_board)
	var raid_heroes: Array = []
	var raid_ids: Array = []
	var owners: Array = []
	var ready_owners: Array = []
	for participant: Dictionary in participants:
		var hero_id := int(participant.get("hero_id",0))
		var hero: Dictionary = participant.get("hero",HeroManager.find_hero(hero_id)).duplicate(true)
		hero.merge({"id":hero_id,"owner_id":int(participant.get("user_id",0)),"name":str(hero.get("name",participant.get("hero_name","#%d"%hero_id)))},true)
		raid_heroes.append(hero)
		raid_ids.append(hero_id)
		if int(participant.get("user_id",0)) not in owners: owners.append(int(participant.get("user_id",0)))
	for owner: Variant in owners:
		if participants.all(func(row: Dictionary): return int(row.get("user_id",0)) != int(owner) or bool(row.get("is_ready",false))): ready_owners.append(owner)
	var boss: Dictionary = room_snapshot.get("boss",{}).duplicate(true)
	boss.merge({"id":2147483000,"owner_id":0,"name":str(boss.get("name",ArenaText.text("arena_mode_raid")))},true)
	var board_room := {"team_a_ids":[0],"team_b_ids":owners,"team_a_hero_ids":[2147483000],"team_b_hero_ids":raid_ids,
		"team_a_heroes":[boss],"team_b_heroes":raid_heroes,"team_a_capacity":1,"ready_a":[0],"ready_b":ready_owners,
		"status":"planning" if state == "PREPARING" else "simulating","pending":_raid_busy,
		"hp_notice":state in ["LOCKED","READY_COUNTDOWN"]}
	if room_snapshot.get("execution") is Dictionary: board_room["execution"] = room_snapshot.execution
	if room_snapshot.has("execution_admission_error"): board_room["execution_admission_error"] = room_snapshot.execution_admission_error
	raid_board.render(board_room,_heroes_with_hp(),AppState.user_id(),"raid")
	raid_board.hero_selected.connect(func(hero_id: int) -> void:
		if state == "PREPARING" and hero_id not in raid_ids: _on_reserve_canonical_raid_hero(room_id,hero_id)
	)
	var captions := {"PREPARING":_ui_copy("Preparation","Підготовка","Przygotowanie"),"LOCKED":_ui_copy("Roster locked","Склад зафіксовано","Skład zablokowany"),"READY_COUNTDOWN":_ui_copy("Confirm readiness","Підтвердьте готовність","Potwierdź gotowość"),"STARTING":_ui_copy("Scheduled","Заплановано","Zaplanowano"),"IN_COMBAT":_ui_copy("Simulating","Симуляція","Symulacja")}
	var room_header := _raid_label("#%s / %s / %s / %d/5"%[room_id.left(8),_ui_copy("Raid","Рейд","Rajd"),str(captions.get(state,state)),participants.size()])
	room_header.tooltip_text = room_id
	_raid_surface.move_child(room_header,0)
	for participant: Dictionary in participants:
		var own := int(participant.get("user_id", 0)) == AppState.user_id()
		var hero_id := int(participant.get("hero_id", 0))
		var hero_name := str(HeroManager.find_hero(hero_id).get("name", participant.get("hero_name", "#%d" % hero_id)))
		if own and state == "PREPARING":
			var leave := _raid_button("raid_leave", "RaidLeaveHero_%d" % hero_id, _on_leave_canonical_raid_hero.bind(room_id, hero_id))
			leave.text = hero_name.left(14)+" / "+leave.text
			leave.tooltip_text = hero_name
		if own and state in ["LOCKED", "READY_COUNTDOWN"]:
			var confirmed := bool(participant.get("is_ready", false))
			var version := int(participant.get("readiness_state_version", 0))
			var lock_id := str(room_snapshot.get("lock_id", ""))
			var ready := _raid_button("raid_ready", "RaidReadyHero_%d" % hero_id, _on_ready_canonical_raid_room.bind(room_id, hero_id, not confirmed, version, lock_id), version < 1 or lock_id.is_empty())
			if confirmed:
				ready.text = _ui_copy("Withdraw", "Відкликати", "Wycofaj")
			ready.text = hero_name.left(14)+" / "+ready.text
			ready.tooltip_text = hero_name
	if state == "PREPARING":
		for raw: Variant in _heroes_with_hp():
			if not raw is Dictionary:
				continue
			var hero: Dictionary = raw
			var hero_id := int(hero.get("id", 0))
			var already := participants.any(func(row: Dictionary): return int(row.hero_id) == hero_id)
			if hero_id <= 0 or already:
				continue
			var reserve := _raid_button("raid_reserve", "RaidReserveHero_%d" % hero_id, _on_reserve_canonical_raid_hero.bind(room_id, hero_id), participants.size() >= 5 or not bool(hero.get("available_for_gameplay", false)))
			reserve.text += " " + str(hero.get("name", "#%d" % hero_id))
			if not HeroHp.of(hero).is_empty():
				# The button is narrow: the share and the name come first, the action may be cut.
				var hero_name := str(hero.get("name", "#%d" % hero_id))
				reserve.text = "%d%% %s / %s" % [HeroHp.percent(hero), hero_name, ArenaText.text("raid_reserve")]
				reserve.tooltip_text = "%s · %s\n%s" % [hero_name, HeroHp.detail(hero), HeroHp.warning([hero])]
				reserve.tooltip_text = reserve.tooltip_text.strip_edges()
	var leader := int(room_snapshot.get("raid_leader_user_id", 0)) == AppState.user_id()
	if leader and state == "PREPARING":
		_raid_button("raid_queue", "RaidQueueRoom", _on_queue_canonical_raid_room.bind(room_id), participants.size() < 2 or str(room_snapshot.get("queue_status", "NONE")) != "NONE")
		_raid_button("raid_lock", "RaidLockRoster", _on_lock_canonical_raid_room.bind(room_id), not bool(room_snapshot.get("is_active_challenge", false)) or participants.size() < 2)
	if leader and state == "READY_COUNTDOWN":
		_raid_button("raid_start", "RaidStartRoom", _on_start_canonical_raid_room.bind(room_id), not participants.all(func(row: Dictionary): return bool(row.get("is_ready", false))))
	if state in ["PREPARING", "LOCKED", "READY_COUNTDOWN"] and (leader or participants.any(func(row: Dictionary): return int(row.get("user_id", 0)) == AppState.user_id())):
		_raid_button("raid_cancel", "RaidCancelRoom", _on_cancel_canonical_raid_room.bind(room_id))
	if state in ["STARTING", "IN_COMBAT", "FAILED_RETRYABLE"]:
		_raid_label(ArenaText.text("raid_progress"))
	_raid_button("raid_refresh", "RaidRefreshRoom", _on_refresh_canonical_raid_room.bind(room_id))
	_raid_button("raid_back", "RaidBackCatalog", _on_raid_catalog_pressed)
	var actions := HFlowContainer.new()
	actions.name = "RaidRoomActions"
	actions.add_theme_constant_override("h_separation",6)
	actions.add_theme_constant_override("v_separation",6)
	_raid_surface.add_child(actions)
	_raid_surface.move_child(actions,1)
	for child: Node in _raid_surface.get_children():
		if child is Button:
			child.reparent(actions)
			child.custom_minimum_size.x = 168
			child.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS


func _raid_local_reserved_hero(room_snapshot: Dictionary) -> int:
	for raw: Variant in _raid_participants(room_snapshot):
		if int(raw.get("user_id", 0)) == AppState.user_id():
			return int(raw.get("hero_id", 0))
	return 0


func _raid_command(method: String, arguments: Array) -> void:
	if _raid_busy or not _raid_active:
		return
	_raid_busy = true
	_sync_raid_buttons()
	await _raid_flow.callv(method, arguments)
	_raid_busy = false
	_sync_raid_buttons()


func _on_reserve_canonical_raid_hero(room_id: String, hero_id: int) -> void:
	var owner_epoch := int(_find_hero(hero_id).get("owner_epoch", 0))
	await _raid_command("reserve_hero", [room_id, hero_id, 0, owner_epoch])


func _on_leave_canonical_raid_hero(room_id: String, hero_id: int) -> void:
	await _raid_command("leave_room", [room_id, hero_id])


func _on_queue_canonical_raid_room(room_id: String) -> void:
	await _raid_command("queue_room", [room_id])


func _on_lock_canonical_raid_room(room_id: String) -> void:
	await _raid_command("lock_room", [room_id])


func _on_cancel_canonical_raid_room(room_id: String) -> void:
	await _raid_command("cancel_room", [room_id])


func _on_ready_canonical_raid_room(room_id: String, hero_id: int, ready: bool = true, version: int = 0, lock_id: String = "") -> void:
	await _raid_command("set_ready", [room_id, hero_id, ready, version, lock_id])


func _on_start_canonical_raid_room(room_id: String) -> void:
	await _raid_command("start_room", [room_id, true])


func _on_refresh_canonical_raid_room(room_id: String) -> void:
	await _raid_command("reconnect", [room_id])


func _poll_canonical_raid() -> void:
	if not NetworkManager.polling_allowed() or not _raid_active or _raid_busy or _raid_polling or _raid_flow == null or _raid_flow.room.is_empty():
		return
	_raid_polling = true
	var target := str(_raid_flow.room.get("id", ""))
	var response: Dictionary = await _raid_flow.refresh_room(target)
	if response.get("ok", false) and str(response.get("state", "")) in ["COMPLETED", "FAILED_TERMINAL"]:
		if _raid_flow.result.is_empty():
			await _raid_flow.load_result(target)
		elif not _raid_projection_loading and str(_as_dictionary(_raid_flow.rewards.get("settlement", {})).get("state", "")) != "COMPLETED":
			await _load_raid_result_projections()
	_raid_polling = false


func _render_raid_result(result_payload: Dictionary) -> void:
	_clear_raid_surface(true)
	var target := str(result_payload.get("room_id", ""))
	_configure_raid_sponsor(target, "raid_result_credit", str(result_payload.get("battle_uuid", "")))
	if target != _raid_projection_room_id:
		_refresh_kept_hp()
		_raid_projection_room_id = target
		_raid_projection_loading = false
		_raid_projection_loaded = false
	_raid_label(ArenaText.text("raid_result", {"outcome": _raid_outcome_text(str(result_payload.get("outcome", ""))), "battle": str(result_payload.get("battle_uuid", ""))}))
	_raid_label(ArenaText.text("raid_history_result", {"room": target}))
	_raid_label(_format_raid_result_projection() if _raid_projection_loaded else ArenaText.text("raid_processing"))
	if _raid_projection_loaded:
		var icon_resolver := preload("res://scripts/warehouse/ItemIconResolver.gd").new()
		for effect: Dictionary in _raid_flow.rewards.get("effects",[]):
			if int(effect.get("user_id",0)) != AppState.user_id(): continue
			var payload: Dictionary = effect.get("payload_snapshot",{})
			var material: Dictionary = payload.get("local_material",{})
			var template_id := int(material.get("template_item_id",material.get("item_template_id",payload.get("template_item_id",0))))
			var info: Dictionary = icon_resolver.item_icon_info({"template":{"id":template_id,"type":"material"}})
			if info.get("has_texture",false):
				var icon := TextureRect.new()
				icon.texture = info.texture
				icon.custom_minimum_size = Vector2(48,48)
				icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
				icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
				icon.tooltip_text = str(material.get("name",payload.get("display_name","")))
				_ensure_raid_surface().add_child(icon)
	_raid_button("raid_replay", "RaidWatchReplay", _on_watch_canonical_raid_replay)
	_raid_button("raid_warehouse", "RaidWarehouse", func() -> void: UIManager.navigate_to("Warehouse"))
	_raid_button("raid_back", "RaidBackCatalog", _on_raid_catalog_pressed)
	if not _raid_projection_loaded and not _raid_projection_loading:
		_raid_projection_loading = true
		call_deferred("_load_raid_result_projections")


func _raid_outcome_text(outcome: String) -> String:
	var key := {"RAIDERS_VICTORY": "raid_victory", "BOSS_VICTORY": "raid_defeat", "TECHNICAL_FAILURE": "raid_technical"}
	return ArenaText.text(key[outcome]) if key.has(outcome) else outcome


func _format_raid_result_projection() -> String:
	var settlement := _as_dictionary(_raid_flow.rewards.get("settlement", {}))
	if str(settlement.get("state", "")) != "COMPLETED":
		return ArenaText.text("raid_pending_reward")
	var lines: Array[String] = [ArenaText.text("raid_settlement", {"id": str(settlement.get("id", "")), "state": str(settlement.get("state", ""))})]
	for raw: Variant in _as_array(_raid_flow.contribution.get("rows", [])):
		if raw is Dictionary and raw.get("user_id") != null and int(raw.user_id) == AppState.user_id():
			lines.append(ArenaText.text("raid_contribution", {"share": str(raw.get("normalized_share", "")), "eligible": str(raw.get("eligible", false))}))
	var effects := _as_array(_raid_flow.rewards.get("effects", []))
	if effects.is_empty():
		lines.append(ArenaText.text("raid_no_reward") + " " + ArenaText.text("raid_zero_" + str(_raid_flow.rewards.get("zero_reason", "PENDING")).to_lower()))
	for raw: Variant in effects:
		if not raw is Dictionary or raw.get("user_id") == null or int(raw.user_id) != AppState.user_id():
			continue
		var payload := _as_dictionary(raw.get("payload_snapshot", {}))
		var receipt := _as_dictionary(raw.get("result", {}))
		var material := _as_dictionary(payload.get("local_material", {}))
		lines.append(ArenaText.text("raid_reward", {"key": str(raw.get("effect_key", raw.get("id", ""))), "state": str(raw.get("state", "")), "type": str(raw.get("effect_type", "")), "quantity": str(receipt.get("quantity", payload.get("quantity", payload.get("amount", "")))), "name": str(payload.get("display_name", material.get("name", ""))), "physical": str(receipt.get("item_instance_id", "")), "overflow": ArenaText.text("raid_delivery_" + str(receipt.get("delivery", "pending")))}))
	return "\n".join(lines)


func _load_raid_result_projections() -> void:
	if _raid_flow == null or _raid_flow.result.is_empty():
		return
	var context := _raid_flow._context()
	var target := str(_raid_flow.result.get("room_id", ""))
	_raid_projection_loading = true
	var contribution: Dictionary = await _raid_flow.load_contribution(target)
	var rewards: Dictionary = await _raid_flow.load_rewards(target)
	if not is_inside_tree() or not _raid_active or not _raid_flow._same_context(context) or str(_raid_flow.result.get("room_id", "")) != target:
		return
	_raid_projection_loading = false
	_raid_projection_loaded = contribution.get("ok", false) and rewards.get("ok", false)
	if _raid_projection_loaded:
		_render_raid_result(_raid_flow.result)
	else:
		_render_raid_message(ArenaText.text("raid_pending_reward"))


func _on_watch_canonical_raid_replay() -> void:
	if _raid_flow == null or _raid_busy:
		return
	var context := _raid_flow._context()
	_raid_busy = true
	_sync_raid_buttons()
	var package: Dictionary = await _raid_flow.load_replay()
	_raid_busy = false
	_sync_raid_buttons()
	if not is_inside_tree() or not _raid_active or not _raid_flow._same_context(context) or not package.get("ok", false):
		return
	AppState.set_replay_launch_payload({"data_source": "raid-v2-canonical", "sponsorship_reference": _raid_flow.replay_sponsorship_reference(), "replay_package": package})
	UIManager.navigate_to("CombatReplay")


func _render_raid_replay_available(_package: Dictionary) -> void:
	pass


func _on_create_canonical_raid_room() -> void:
	if _raid_busy or _raid_selected_identity_id.is_empty():
		return
	var selected := _raid_alive_incarnation(_raid_flow.boss_details)
	if selected.is_empty():
		_render_raid_message(ArenaText.text("raid_closed"))
		return
	var category := str(_as_dictionary(_raid_flow.boss_details.get("boss", {})).get("category", "SOLO"))
	await _raid_command("create_room", [str(selected.get("id", "")), category])


#
# Room List Handlers
#

func _on_room_selected(index: int) -> void:
	if _room_action_in_progress or index < 0 or index >= _rooms.size():
		return
	_selected_room_id = int(_rooms[index].get("id", 0))
	print("[ARENA] Selected room: %d" % _selected_room_id)


func _room_admission() -> Dictionary:
	var ids: Array[int] = _lobby.selected_roster()
	var epochs := {}
	for id in ids:
		var hero := _lobby.owned_hero(id)
		if not _hero_is_available_for_selection(hero):
			_show_arena_feedback("arena_hero_busy")
			_fetch_arena_options()
			return {}
		var epoch := int(hero.get("owner_epoch", 0))
		if epoch > 0:
			epochs[str(id)] = epoch
	var admission := {"hero_ids": ids, "expected_owner_epochs": epochs}
	if not ids.is_empty():
		_lobby.attach_approach(admission)
	return admission


func _display_participations(items: Array) -> void:
	_participation_picker.clear()
	_participation_picker.add_item(ArenaText.text("arena_my_rooms"))
	for item in items:
		if not item is Dictionary or _viewer_team_code(item).is_empty() or int(item.get("id",0)) <= 0:
			continue
		var side := _viewer_team_code(item)
		var heroes: Array = item.get("team_" + side + "_heroes", [])
		var hero_name := str(heroes[0].get("name", "")) if not heroes.is_empty() else ArenaText.text("arena_duel_draft")
		_participation_picker.add_item("#%d · %s · %s" % [int(item.id), hero_name, str(item.get("commitment_state", item.get("status", "")))])
		_participation_picker.set_item_metadata(_participation_picker.item_count - 1, item)


static func _delivery_uncertain(response: Dictionary) -> bool:
	return not response.get("ok",false) and int(response.get("_status_code",0)) in [0,408,500,502,503,504]


func _admission_candidates(intent: Dictionary, items: Array) -> Dictionary:
	var side := "a" if int(intent.room_id) == 0 else "b"
	var candidates := []
	var exact := []
	for room in items:
		if not room is Dictionary or int(room.get("id",0)) <= 0 or room.get("mode") != intent.mode:
			continue
		if int(intent.room_id) > 0 and int(room.id) != int(intent.room_id):
			continue
		if room.get("status") not in ["waiting","planning","simulating"] or room.get("spectator",false):
			continue
		if _viewer_team_code(room) != side or int(intent.user_id) != AppState.user_id():
			continue
		candidates.append(room)
		var ids: Array = room.get("team_" + side + "_hero_ids", [])
		if ids.is_empty() or not _roster_confirmed(intent.hero_ids, ids):
			continue
		# Each side has one player. Verify ownership in the fresh enriched
		# response, not in an old hero cache or by names alone.
		var previews: Array = room.get("team_" + side + "_heroes", [])
		var owned := {}
		for hero in previews:
			if hero is Dictionary and int(hero.get("owner_id",0)) == int(intent.user_id):
				owned[int(hero.get("id",0))] = true
		if previews.size() == ids.size() and ids.all(func(id): return owned.has(int(id))):
			exact.append(room)
	return {"candidates":candidates,"match":exact[0] if exact.size() == 1 else {}}


func _read_participations() -> Dictionary:
	return await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_PARTICIPATIONS)


func _check_admission() -> void:
	if _room_action_in_progress or _uncertain_admission.is_empty():
		return
	var context := _view_context()
	var intent := _uncertain_admission.duplicate(true)
	_room_action_in_progress = true
	_resume_serial += 1
	_show_arena_feedback("arena_queue_checking")
	for delay in [0, 2, 5, 10]:
		if delay:
			await get_tree().create_timer(delay).timeout
		if not _same_view(context) or _current_state != ArenaState.ROOM_LIST or _mode != intent.mode:
			return
		var response := await _read_participations()
		if not _same_view(context) or _current_state != ArenaState.ROOM_LIST or _mode != intent.mode:
			return
		if not response.get("ok",false):
			if _delivery_uncertain(response):
				continue
			break
		var rows := _as_array(response.get("items",[]))
		_display_participations(rows)
		var found := _admission_candidates(intent, rows)
		if not found.match.is_empty() and _roster_confirmed(_lobby.selected_roster(), intent.hero_ids):
			_room_action_in_progress = false
			print("[ARENA] Admission reconciled by signed-in participation room_id=%d" % int(found.match.id))
			_enter_matched_room(found.match)
			return
		if not found.candidates.is_empty():
			# Empty or ambiguous drafts require an explicit choice, never
			# newest-id guessing or a repeated create/join mutation.
			_room_action_in_progress = false
			_offer_resume(found.candidates[0])
			_show_arena_feedback("arena_change_plan")
			return
	_room_action_in_progress = false
	_reconnect_button.show()
	_show_arena_feedback("arena_connection_retry")


func _uncertain_room(room_id: int, admission: Dictionary) -> void:
	_uncertain_admission = {"user_id":AppState.user_id(),"room_id":room_id,"mode":_mode,
			"hero_ids":admission.hero_ids.duplicate()}
	_room_action_in_progress = false
	await _check_admission()


func _on_create_room_pressed() -> void:
	if _room_action_in_progress or _lobby.waiting or _lobby.busy:
		return
	if not _uncertain_admission.is_empty():
		await _check_admission()
		return
	var admission := _room_admission()
	if admission.is_empty():
		return
	admission["mode"] = _mode
	_room_action_in_progress = true
	var context := _view_context()
	print("[ARENA] Creating room...")
	var res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_CREATE,
		admission
	)
	if not _same_view(context):
		return
	_room_action_in_progress = false
	if _delivery_uncertain(res):
		await _uncertain_room(0, admission)
		return
	if not res.get("ok", false):
		print("[ARENA] Failed to create room: %s" % res.get("error", "unknown"))
		_show_arena_feedback(ArenaText.refusal(res, "arena_unable_join"))
		return

	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res

	_enter_matched_room(room)
	print("[ARENA] Room created: %d" % _selected_room_id)


func _on_join_room_pressed() -> void:
	if _room_action_in_progress or _lobby.busy:
		return
	if _lobby.waiting:
		_show_arena_feedback("arena_queue_waiting")
		return
	if _selected_room_id <= 0:
		print("[ARENA] No room selected")
		_show_arena_feedback("arena_pick_room")
		return
	if not _uncertain_admission.is_empty():
		await _check_admission()
		return
	_room_action_in_progress = true
	var context := _view_context()
	await _join_selected_room()
	if _same_view(context):
		_room_action_in_progress = false


func _join_selected_room() -> void:
	var context := _view_context()
	var request_room := _selected_room_id
	var admission := _room_admission()
	if admission.is_empty():
		return

	# Pre-join validation: check room exists and is waiting
	print("[ARENA] Validating room %d before join..." % _selected_room_id)
	var validation: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % _selected_room_id)
	if not _same_view(context) or request_room != _selected_room_id:
		return

	if not validation.get("ok", false):
		var status_code: int = int(validation.get("_status_code", 0))
		if status_code == 404:
			print("[ARENA] Room %d no longer exists" % _selected_room_id)
			_show_arena_feedback("arena_room_busy")
			_load_room_list()  # Refresh to remove stale room
			return
		else:
			print("[ARENA] Failed to validate room: %s" % validation.get("error", "unknown"))
			_show_arena_feedback(ArenaText.refusal(validation, "arena_unable_join"))
			return

	var room_data: Dictionary = _as_dictionary(validation.get("room", {}))
	if room_data.is_empty():
		room_data = validation

	var room_status: String = str(room_data.get("status", ""))
	if room_status != "waiting" or int(room_data.get("id", 0)) != request_room or str(room_data.get("mode","")) != _mode:
		print("[ARENA] Room %d is not waiting (status: %s)" % [_selected_room_id, room_status])
		_show_arena_feedback("arena_room_busy")
		_load_room_list()  # Refresh to update status
		return

	# Join the room
	print("[ARENA] Joining room %d..." % _selected_room_id)
	var res: Dictionary = await NetworkManager.post_json(
		ApiRoutes.BATTLE_ROOM_JOIN % _selected_room_id,
		admission
	)
	if not _same_view(context) or request_room != _selected_room_id:
		return
	if _delivery_uncertain(res):
		await _uncertain_room(request_room, admission)
		return
	if not res.get("ok", false):
		var join_status: int = int(res.get("_status_code", 0))
		var error_msg: String = str(res.get("error", "unknown"))
		print("[ARENA] Failed to join room: %s (status: %d)" % [error_msg, join_status])

		# Handle stale room (404) or other errors
		if join_status == 404:
			_show_arena_feedback("arena_room_busy")
			_load_room_list()
		else:
			_show_arena_feedback(ArenaText.refusal(res, "arena_unable_join"))
		return

	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res

	if int(room.get("id",0)) == request_room:
		_enter_matched_room(room)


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
	if not _uncertain_admission.is_empty():
		_check_admission()
		return
	_fetch_arena_options()
	_load_room_list()


func _on_back_to_mode_pressed() -> void:
	_reset_room_flow_state(false)
	_rooms.clear()
	_set_state(ArenaState.MODE_SELECTION)


#
# Room View Handlers
#

func _on_hero_selected_in_room(index: int) -> void:
	if index < 0 or index >= _heroes.size():
		print("[ARENA] hero select blocked reason=invalid_index index=%d room_id=%d" % [index, _selected_room_id])
		return
	var hero_id: int = _safe_int(_heroes[index].get("id", _heroes[index].get("hero_id", 0)), 0)
	print("[ARENA] hero card clicked hero_id=%d room_id=%d" % [hero_id, _selected_room_id])
	_select_hero_for_room(_heroes[index])


func _on_hero_dock_selected(hero_id: int) -> void:
	print("[ARENA] hero card clicked hero_id=%d room_id=%d" % [hero_id, _selected_room_id])
	_select_hero_for_room(_find_available_hero_by_id(hero_id), hero_id, "available_heroes")


func _select_hero_for_room(hero: Dictionary, clicked_hero_id: Variant = null, source_collection: String = "_heroes") -> void:
	if _hero_submit_in_progress or _ready_request_in_progress or _room_sync_unconfirmed:
		return
	if _execution_status.has_status() or (_is_automatic_duel() and not _viewer_team_hero_ids(_current_room).is_empty()):
		_show_arena_feedback("arena_plan_frozen")
		return
	if hero.is_empty():
		print("[ARENA] hero select blocked reason=hero_not_found room_id=%d clicked_hero_id=%s clicked_hero_id_type=%s available_hero_ids=%s available_hero_id_types=%s source_collection=%s" % [
			_selected_room_id,
			str(clicked_hero_id),
			_variant_type_name(clicked_hero_id),
			str(_available_hero_ids_debug()),
			str(_available_hero_id_types_debug()),
			source_collection,
		])
		_show_arena_feedback("arena_invalid_hero")
		return
	if _is_ready:
		print("[ARENA] hero select blocked reason=ready_locked room_id=%d" % _selected_room_id)
		_show_arena_feedback("arena_plan_frozen")
		return
	var hero_id: int = _safe_int(hero.get("id", hero.get("hero_id", 0)), 0)
	if hero_id <= 0:
		print("[ARENA] hero select blocked reason=invalid_hero_id hero_id=%d room_id=%d" % [hero_id, _selected_room_id])
		return
	if not _hero_is_available_for_selection(hero):
		print("[ARENA] hero select blocked reason=hero_unavailable hero_id=%d room_id=%d" % [hero_id, _selected_room_id])
		_show_arena_feedback("arena_hero_busy")
		var reason: String = ArenaText.hero_block(hero, _selected_room_id)
		if not reason.is_empty() and _arena_feedback != null:
			_arena_feedback.text = ArenaText.text("arena_busy_help", {"hero": _hero_name(hero), "reason": reason})
		_fetch_arena_options()
		return

	if _arena_feedback != null and str(_arena_feedback.get_meta("feedback_key", "")) in ["arena_hero_busy", "arena_invalid_hero", "arena_duel_opened"]:
		_show_arena_feedback("")
	_apply_selected_hero_click(hero_id)
	print("[ARENA] selected hero id=%d" % hero_id)
	print("[ARENA] selected room hero_ids=%s" % str(_selected_room_hero_ids()))

	_update_selected_hero_details(hero)
	HeroDockScript.refresh_active_ids(_hero_dock_row, _selected_hero_ids)

	_update_player_preview()
	_update_room_status_display()
	_refresh_preparation_board()
	if not _is_automatic_duel() and _current_room_status() == "planning":
		_submit_selected_room_heroes("hero_click")
	_update_ready_button_state()


func _apply_selected_hero_click(hero_id: int) -> void:
	var max_selected: int = _room_team_cap()
	if max_selected <= 1:
		_selected_hero_ids = [hero_id]
	else:
		if _selected_hero_ids.has(hero_id):
			_selected_hero_ids.erase(hero_id)
		elif _selected_hero_ids.size() < max_selected:
			_selected_hero_ids.append(hero_id)
		else:
			_selected_hero_ids[_selected_hero_ids.size() - 1] = hero_id
	if _selected_hero_ids.is_empty():
		_selected_hero_id = ""
	else:
		_selected_hero_id = str(_selected_hero_ids[0])


func _selected_room_hero_ids() -> Array[int]:
	var ids: Array[int] = []
	for raw_id in _selected_hero_ids:
		var hero_id: int = int(raw_id)
		if hero_id <= 0:
			continue
		if ids.has(hero_id):
			continue
		ids.append(hero_id)
	if ids.is_empty() and _safe_int(_selected_hero_id, 0) > 0:
		ids.append(_safe_int(_selected_hero_id, 0))
	return ids


func _room_team_cap() -> int:
	var mode: String = str(_current_room.get("mode", "one_v_one")).to_lower()
	var team_size: int = _safe_int(_current_room.get("team_size", _current_room.get("max_heroes_per_side", 0)), 0)
	var max_heroes: int = _safe_int(_current_room.get("max_heroes_per_side", 0), 0)
	if team_size > 0 and max_heroes > 0:
		return mini(team_size, max_heroes)
	if max_heroes > 0:
		return max_heroes
	if team_size > 0:
		return team_size
	if mode == "five_v_five" or mode == "5v5":
		return 5
	return 1


func _selected_roster_is_valid_for_room() -> bool:
	var ids: Array[int] = _selected_room_hero_ids()
	if ids.is_empty():
		return false
	if _room_team_cap() <= 1:
		return ids.size() == 1
	return ids.size() == _room_team_cap()


func _roster_confirmed(requested: Array, applied: Array) -> bool:
	if requested.size() != applied.size():
		return false
	for i in requested.size():
		if int(requested[i]) != int(applied[i]):
			return false
	return true


func _post_roster(room_id: int, body: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_HEROES % room_id, body)


func _submit_selected_room_heroes(trigger: String) -> bool:
	if _hero_submit_in_progress:
		print("[ARENA] hero select blocked reason=submit_in_progress room_id=%d" % _selected_room_id)
		return false
	if _selected_room_id <= 0:
		print("[ARENA] hero select blocked reason=no_room hero_ids=%s" % str(_selected_room_hero_ids()))
		return false
	var room_status: String = _current_room_status()
	if room_status != "planning" and not (_is_automatic_duel() and room_status == "waiting"):
		print("[ARENA] hero select blocked reason=room_not_planning status=%s room_id=%d" % [room_status, _selected_room_id])
		return false
	if _selected_room_hero_ids().size() > _room_team_cap() or (_room_team_cap() == 1 and _selected_room_hero_ids().size() != 1):
		print("[ARENA] hero select blocked reason=invalid_roster room_id=%d hero_ids=%s" % [_selected_room_id, str(_selected_room_hero_ids())])
		return false
	var hero_ids: Array[int] = _selected_room_hero_ids()
	var context := _view_context()
	var request_room := _selected_room_id
	print("[ARENA] submit room heroes room_id=%d hero_ids=%s" % [_selected_room_id, str(hero_ids)])
	_hero_submit_in_progress = true
	_refresh_preparation_board()
	_update_ready_button_state()
	var roster_payload := {"hero_ids": hero_ids}
	if not hero_ids.is_empty() and _viewer_team_hero_ids(_current_room).is_empty() and _lobby != null:
		_lobby.attach_approach(roster_payload)
	var owner_epochs := {}
	for selected_id in hero_ids:
		var owner_epoch := int(_find_hero(selected_id).get("owner_epoch", 0))
		if owner_epoch > 0:
			owner_epochs[str(selected_id)] = owner_epoch
	if not owner_epochs.is_empty():
		roster_payload["expected_owner_epochs"] = owner_epochs
	var hero_res: Dictionary = await _post_roster(request_room, roster_payload)
	if not _same_view(context) or request_room != _selected_room_id:
		return false
	_hero_submit_in_progress = false
	_refresh_preparation_board()
	print("[ARENA] submit room heroes response room_id=%d ok=%s status=%s trigger=%s" % [
		_selected_room_id,
		str(hero_res.get("ok", false)),
		str(hero_res.get("_status_code", "")),
		trigger,
	])
	if not hero_res.get("ok", false):
		_show_arena_feedback(ArenaText.refusal(hero_res, "arena_hero_busy"))
		_fetch_arena_options() # The refused hero may have become busy elsewhere.
		_update_ready_button_state()
		await _refresh_room_data()
		_refresh_preparation_board()
		print("[ARENA] hero select blocked reason=submit_failed error=%s room_id=%d" % [str(hero_res.get("error", "unknown")), _selected_room_id])
		return false
	var hero_room: Dictionary = _as_dictionary(hero_res.get("room", {}))
	if hero_room.is_empty():
		hero_room = hero_res
	if not hero_room.is_empty():
		_apply_room_snapshot(hero_room, "set_heroes_%s" % trigger)
	await _refresh_room_data()
	if not _same_view(context) or request_room != _selected_room_id:
		return false
	var applied_ids: Array = _viewer_team_hero_ids(_current_room)
	if _room_sync_unconfirmed or not _roster_confirmed(hero_ids, applied_ids):
		_show_arena_feedback("arena_roster_not_saved")
		print("[ARENA] hero submit verification failed room_id=%d selected=%s applied=%s" % [
			_selected_room_id,
			str(hero_ids),
			str(applied_ids),
		])
		_update_ready_button_state()
		return false
	print("[ARENA] room heroes confirmed room_id=%d selected=%s applied=%s" % [_selected_room_id, str(hero_ids), str(applied_ids)])
	_update_ready_button_state()
	return true


func _on_ready_pressed() -> void:
	if _hero_submit_in_progress or _room_sync_unconfirmed or _room_action_in_progress or _execution_status.has_status():
		return
	if _is_automatic_duel():
		await _submit_selected_room_heroes("explicit_commit")
		await _restore_arena_room()
		return
	var withdrawing := _is_ready and not _current_room.has("execution_admission_error")
	if _ready_request_in_progress or not NetworkManager.protected_session_available() or (not withdrawing and _planning != null and (_planning.dirty or _planning.saving)):
		_update_ready_button_state()
		return
	var room_status: String = _current_room_status()
	if room_status != "planning":
		print("[TACTICAL_ROOM] Ready blocked room_id=%d status=%s" % [_selected_room_id, room_status])
		_update_room_status_display()
		return

	if not withdrawing and not _selected_hero_is_available():
		print("[ARENA] Cannot ready - no available hero selected")
		_update_room_status_display()
		return
	if not withdrawing and not _selected_roster_is_valid_for_room():
		print("[ARENA] Cannot ready - invalid selected roster hero_ids=%s" % str(_selected_room_hero_ids()))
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

	_ready_request_in_progress = true
	_update_ready_button_state()
	var requested_room := _selected_room_id
	var context := _view_context()
	var requested_user := AppState.user_id()
	var requested_epoch := AppState.session_epoch()
	var requested_origin := ServerConfig.base_url()
	# Already acknowledged rosters must not be needlessly re-posted before Ready.
	if not withdrawing and not _current_room.has("execution_admission_error") and not _roster_confirmed(_selected_room_hero_ids(), _viewer_team_hero_ids(_current_room)):
		await _submit_selected_room_heroes("ready")
		_ready_request_in_progress = false
		_update_ready_button_state()
		return # Review the newly saved lineup before granting new consent.
	var token: Variant = _current_room.get("consent_token")
	if not token is String or token.length() != 64:
		_ready_request_in_progress = false
		await _refresh_room_data()
		_update_ready_button_state()
		return
	var intent := preload("res://scripts/generation/GenerationOperation.gd").new_operation_id()
	var ready_res: Dictionary = await NetworkManager.post_json(
		(ApiRoutes.BATTLE_ROOM_UNREADY if withdrawing else ApiRoutes.BATTLE_ROOM_READY) % requested_room,
		{"consent_token": token}, PackedStringArray(["Idempotency-Key: " + intent])
	)
	if not _same_view(context) or requested_room != _selected_room_id or requested_user != AppState.user_id() or requested_epoch != AppState.session_epoch() or requested_origin != ServerConfig.base_url():
		return
	_ready_request_in_progress = false
	if _delivery_uncertain(ready_res):
		# Do not replay consent. A GET from before the POST cannot establish
		# its result, even if it is still the only request in flight.
		_room_sync_unconfirmed = true
		_ready_recheck = _room_request_in_progress
		_show_arena_feedback("arena_reconnecting")
		_update_ready_button_state()
		if not _ready_recheck:
			await _refresh_room_data()
		return

	if not ready_res.get("ok", false):
		print("[ARENA] Failed to ready: %s" % ready_res.get("error", "unknown"))
		_show_arena_feedback(ArenaText.refusal(ready_res,"arena_ready_rejected"))
		await _refresh_room_data()
		_update_ready_button_state()
		return

	# Do not overwrite a newer room snapshot with delayed mutation flags.
	await _refresh_room_data()
	_update_ready_button_state()
	_update_room_status_display()


func _on_leave_room_pressed() -> void:
	if bool(_current_room.get("spectator",false)):
		_close_room_view()
		return
	if _selected_room_id <= 0:
		return

	print("[ARENA] Leaving room %d..." % _selected_room_id)
	if _room_action_in_progress or _ready_request_in_progress or _hero_submit_in_progress:
		return
	var context := _view_context()
	var request_room := _selected_room_id
	_room_action_in_progress = true
	var path := ApiRoutes.BATTLE_ROOM_LEAVE % _selected_room_id
	var leaving := true
	if str(_current_room.get("execution",{}).get("state","")) in ["QUEUED","RETRY_PENDING","RECOVERY_BLOCKED"]:
		path = "/battle/room/%d/cancel-execution" % _selected_room_id
		leaving = false
	var response: Dictionary = await _post_leave(path, _current_room if leaving else {})
	if not _same_view(context) or request_room != _selected_room_id:
		return
	if leaving and str(_as_dictionary(response.get("detail", {})).get("code", "")) == "ROOM_LEAVE_STALE":
		# The plan changed after the last poll. The player is still here and still wants to leave.
		var fresh: Dictionary = await _get_room(request_room)
		if not _same_view(context) or request_room != _selected_room_id:
			return
		response = await _post_leave(path, fresh)
		if not _same_view(context) or request_room != _selected_room_id:
			return
	_room_action_in_progress = false
	if not response.get("ok", false) and not (leaving and int(response.get("_status_code", 0)) == 403):
		_show_arena_feedback("arena_connection_retry" if _delivery_uncertain(response) else "arena_plan_frozen")
		await _refresh_room_data()
		if not _same_view(context) or request_room != _selected_room_id:
			return
		if not leaving or _room_sync_unconfirmed or not _viewer_team_code(_current_room).is_empty():
			return
		# The answer was lost, but the server no longer lists this player.
	var closed := str(response.get("room_status", "")) == "cancelled"
	_return_to_room_list("arena_you_closed" if closed else "arena_you_left" if leaving else "")


func _post_leave(path: String, room: Dictionary) -> Dictionary:
	# Names the visit being ended: a delayed copy must not end a later one.
	var seat := int(room.get("seat_version", 0))
	return await NetworkManager.post_json(path, {"seat_version": seat} if seat > 0 else {})


func _get_room(room_id: int) -> Dictionary:
	return await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % room_id)


func _return_to_room_list(feedback: String) -> void:
	var room_id := _selected_room_id
	ArenaText.remember_room(AppState.user_id(), 0)
	_reset_room_flow_state()
	_set_state(ArenaState.ROOM_LIST)
	_show_arena_feedback(feedback, {"room": room_id})
	_fetch_arena_options()
	_restore_arena_room()


func _refresh_room_data() -> void:
	if _selected_room_id <= 0 or _room_request_in_progress:
		return
	if not NetworkManager.protected_session_available():
		_room_sync_unconfirmed = true
		_refresh_preparation_board()
		return
	_room_request_in_progress = true
	var requested_room_id := _selected_room_id
	var context := _view_context()
	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % requested_room_id)
	if requested_room_id != _selected_room_id or not _same_view(context):
		return
	_room_request_in_progress = false
	if _ready_recheck:
		_ready_recheck = false
		await _refresh_room_data()
		return
	if not res.get("ok", false):
		_room_sync_unconfirmed = true
		_refresh_preparation_board()
		if is_instance_valid(_reconnect_button) and int(res.get("_status_code", 0)) in [0, 500, 502, 503, 504]:
			_reconnect_button.show()
			_show_arena_feedback("arena_connection_retry")
		print("[TACTICAL_ROOM] HTTP refresh failed room_id=%d error=%s status=%s" % [
			_selected_room_id,
			str(res.get("error", "")),
			str(res.get("_status_code", "")),
		])
		if int(res.get("_status_code", 0)) == 404:
			_handle_room_cancelled("http_refresh_404")
		return

	if is_instance_valid(_reconnect_button):
		_reconnect_button.hide()
	if is_instance_valid(_arena_feedback) and str(_arena_feedback.get_meta("feedback_key", "")) in ["arena_connection_retry", "arena_reconnecting"]:
		_arena_feedback.hide()
	var room: Dictionary = _as_dictionary(res.get("room", {}))
	if room.is_empty():
		room = res
	_apply_room_snapshot(room, "http_refresh")
	if _planning != null and not _is_automatic_duel() and _current_room_status() == "planning" and not _viewer_team_code(_current_room).is_empty():
		await _planning.refresh(requested_room_id)


#
# Result Screen Handlers
#

func _ensure_result_return_button() -> void:
	if _return_hub_result_btn != null and is_instance_valid(_return_hub_result_btn):
		return
	if _back_to_arena_btn == null:
		return
	var parent: Node = _back_to_arena_btn.get_parent()
	if parent == null:
		return
	_return_hub_result_btn = Button.new()
	_return_hub_result_btn.name = "ReturnHubBtn"
	_return_hub_result_btn.text = ArenaText.text("arena_back_hub")
	_return_hub_result_btn.tooltip_text = ArenaText.text("arena_back_hub")
	_return_hub_result_btn.custom_minimum_size = Vector2(150.0, 36.0)
	_return_hub_result_btn.pressed.connect(_on_result_return_hub_pressed)
	parent.add_child(_return_hub_result_btn)


func _set_open_replay_button_state(replay_available: bool, reason: String) -> void:
	_replay_launch_available = replay_available
	_replay_unavailable_reason = reason
	if _open_replay_btn == null:
		return

	var debug_fallback_enabled: bool = _replay_launch_resolver.is_debug_fixture_fallback_enabled()
	var enabled: bool = replay_available or debug_fallback_enabled
	_open_replay_btn.disabled = not enabled
	_open_replay_btn.visible = enabled
	if _back_to_arena_btn != null:
		_back_to_arena_btn.theme_type_variation = "" if enabled else "NeonPrimaryButton"
	if _result_replay_note != null:
		_result_replay_note.visible = not enabled
		_result_replay_note.text = ArenaText.text("arena_checking_replay") if reason.begins_with("Checking") else ArenaText.text("arena_no_replay")
	if replay_available:
		_open_replay_btn.text = ArenaText.text("arena_replay")
		_open_replay_btn.tooltip_text = _ui_copy("Watch the saved battle", "Переглянути запис цього бою", "Obejrzyj zapis bitwy")
	elif debug_fallback_enabled:
		_open_replay_btn.text = "Open Replay (Fixture)"
		_open_replay_btn.tooltip_text = "%s Debug fixture fallback is explicitly enabled." % reason
	elif reason.begins_with("Checking"):
		_open_replay_btn.text = ArenaText.text("arena_checking_replay")
		_open_replay_btn.tooltip_text = ArenaText.text("arena_checking_replay")
	else:
		_open_replay_btn.text = ArenaText.text("arena_replay")
		_open_replay_btn.tooltip_text = ArenaText.text("arena_no_replay")


func _refresh_replay_button_availability(room_id: int) -> void:
	if room_id <= 0:
		_backend_replay_available = false
		_set_open_replay_button_state(false, "Replay data unavailable: invalid room id.")
		print("[TACTICAL_ROOM] Replay availability check skipped room_id=%d reason=invalid_room_id" % room_id)
		return
	if _last_result_payload.is_empty() or room_id != int(_last_result_payload.get("room_id", _selected_room_id)):
		print("[TACTICAL_ROOM] Replay availability check skipped room_id=%d reason=stale_result" % room_id)
		return
	if _execution_status.has_status() and not _execution_status.snapshot().get("replay_available", false):
		_backend_replay_available = false
		_set_open_replay_button_state(false, "No verified replay is available for this interrupted battle.")
		return
	if _result_contains_replay_payload(_last_result_payload):
		_backend_replay_available = false
		_set_open_replay_button_state(true, "Replay payload is present in the result response.")
		print("[TACTICAL_ROOM] Replay availability available room_id=%d source=result_payload" % room_id)
		return

	print("[TACTICAL_ROOM] Replay manifest availability request start room_id=%d" % room_id)
	var context := _result_context()
	var response: Dictionary = await _result_get(ApiRoutes.BATTLE_ROOM_REPLAY_MANIFEST % room_id)
	if not _same_result_context(context):
		return
	if _last_result_payload.is_empty() or room_id != int(_last_result_payload.get("room_id", _selected_room_id)):
		print("[TACTICAL_ROOM] Replay availability response ignored room_id=%d reason=stale_result" % room_id)
		return
	if bool(response.get("ok", false)):
		var battle_uuid: String = str(response.get("battle_uuid", "")).strip_edges()
		if not str(context.battle_uuid).is_empty() and battle_uuid != str(context.battle_uuid):
			return
		_backend_replay_available = true
		_set_open_replay_button_state(true, "Backend replay manifest is available.")
		print("[TACTICAL_ROOM] Replay manifest availability success room_id=%d battle_uuid=%s data_source=backend.replay_endpoints" % [
			room_id,
			battle_uuid,
		])
		await _refresh_result_final_state_summary(room_id, battle_uuid)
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
	_reset_room_flow_state(false)
	_fetch_arena_options()
	_set_state(ArenaState.ROOM_LIST)
	_restore_arena_room()


func _on_result_return_hub_pressed() -> void:
	if _exit_requested:
		return
	_exit_requested = true
	print("[ARENA] Result return to PlayerHub requested")
	if _return_hub_result_btn != null:
		_return_hub_result_btn.disabled = true
	await _cleanup_arena_for_playerhub_exit()
	print("[ARENA] Navigating to PlayerHub")
	UIManager.navigate_to("PlayerHub")


func _on_open_replay_pressed() -> void:
	await _open_recording(false)


func _skip_to_result() -> void:
	if not _result_loaded or _last_result_payload.is_empty():
		return
	_result_request_revision += 1
	_replay_launch_busy = false
	_playback_requested = false
	_show_result_screen(_last_result_payload)


func _open_recording(automatic: bool) -> void:
	if _replay_launch_busy:
		return
	if _last_result_payload.is_empty():
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=no_result_payload" % _selected_room_id)
		return

	var room_id: int = int(_last_result_payload.get("room_id", _selected_room_id))
	if not UIManager.SCENE_MAP.has("CombatReplay"):
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=replay_scene_unregistered" % room_id)
		return
	if not automatic and not _replay_launch_available and not _replay_launch_resolver.is_debug_fixture_fallback_enabled():
		print("[TACTICAL_ROOM] Replay launch failed room_id=%d reason=replay_unavailable detail=%s" % [
			room_id,
			_replay_unavailable_reason,
		])
		return

	if _open_replay_btn:
		_open_replay_btn.disabled = true
	if automatic:
		_set_state(ArenaState.MATCH_IN_PROGRESS)
		_match_status.text = ArenaText.text("arena_fetch_playback")
		_replay_skip.show()
		_replay_retry.hide()
		_match_check_timer.stop()
		_disconnect_room_ws()
	var context := _result_context()
	_replay_launch_busy = true
	var fallback_payload: Dictionary = _build_replay_launch_payload()
	var launch_payload: Dictionary = await _replay_launch_resolver.resolve_launch_payload(
		room_id,
		_last_result_payload,
		fallback_payload,
	)
	if not _same_result_context(context) or _exit_requested or not is_visible_in_tree():
		return
	_replay_launch_busy = false
	var battle_id := str(launch_payload.get("battle_uuid", context.battle_uuid))
	if (launch_payload.is_empty() or launch_payload.get("ok", true) == false
			or int(launch_payload.get("room_id", 0)) != room_id
			or (not str(context.battle_uuid).is_empty() and battle_id != str(context.battle_uuid))):
		_backend_replay_available = false
		if automatic:
			_match_status.text = ArenaText.text("arena_playback_missing")
			_replay_retry.show()
		else:
			_open_replay_btn.disabled = false
			_show_arena_feedback("arena_playback_missing")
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

	if not battle_id.is_empty() and data_source != "debug_fixture_fallback":
		launch_payload["arena_autoplay"] = true
		launch_payload["arena_return_result"] = true
		launch_payload["battle_uuid"] = battle_id
		var notes := TacticMoments.collect(_as_dictionary(launch_payload.get("replay_inputs")))
		ArenaText.begin_view(room_id, battle_id, notes)
		launch_payload.erase("winner_team")
		launch_payload.erase("result")
	AppState.set_replay_launch_payload(launch_payload)
	UIManager.navigate_to("CombatReplay")
	print("[TACTICAL_ROOM] Replay scene open requested room_id=%d" % room_id)


func _build_replay_launch_payload() -> Dictionary:
	var payload: Dictionary = {
		"room_id": int(_last_result_payload.get("room_id", _selected_room_id)),
		"winner_team": _execution_status.snapshot().get("winner_team", null) if _execution_status.has_status() else str(_last_result_payload.get("winner_team", "")),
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
	if bool(_current_room.get("spectator",false)): return
	if room_id <= 0 or not NetworkManager.protected_session_available() or Time.get_ticks_msec() < _ws_reconnect_at:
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

	var ws_path: String = ApiRoutes.BATTLE_ROOM_WS % room_id
	var url: String = "%s?token=%s" % [ServerConfig.ws_endpoint(ws_path), token]
	print("[TACTICAL_ROOM] Room WS connect start room_id=%d path=%s url=%s" % [
		room_id,
		ws_path,
		url.replace(token, "<redacted>"),
	])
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
		_room_ws.close(1000, "view_detached")
		_room_ws = null
	_room_ws_connected = false
	_room_ws_room_id = 0


func _poll_room_ws() -> void:
	if _room_ws == null:
		return

	_room_ws.poll()
	if _room_ws == null:
		return
	var state: int = _room_ws.get_ready_state()
	match state:
		WebSocketPeer.STATE_OPEN:
			_ws_reconnect_attempt = 0
			if not _room_ws_connected:
				_refresh_room_data()
				_room_ws_connected = true
				print("[TACTICAL_ROOM] Room WS connected room_id=%d" % _room_ws_room_id)
			while _room_ws != null and _room_ws.get_available_packet_count() > 0:
				var packet: PackedByteArray = _room_ws.get_packet()
				var raw: String = packet.get_string_from_utf8()
				_handle_room_ws_message(raw)
				if _room_ws == null:
					return
		WebSocketPeer.STATE_CLOSED:
			var close_code: int = _room_ws.get_close_code()
			print("[TACTICAL_ROOM] WS closed code=%d reason=%s intentional=false" % [close_code, _room_ws.get_close_reason()])
			_ws_reconnect_at = Time.get_ticks_msec() + int(1000.0 * minf(30.0, pow(2.0, mini(_ws_reconnect_attempt, 5))))
			_ws_reconnect_attempt += 1
			if close_code == 1008:
				NetworkManager.refresh_auth_tokens()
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
		JSON.stringify(payload) if OS.is_debug_build() and bool(ProjectSettings.get_setting("arena/debug/network_bodies", false)) else "<omitted>",
	])
	_handle_room_ws_event(payload)


func _handle_room_ws_event(payload: Dictionary) -> void:
	# Every packet carrying a room identity must match before any UI mutation.
	if payload.has("room_id") and _safe_int(payload.get("room_id", 0), 0) != _selected_room_id:
		return
	var event_type: String = str(payload.get("event", "")).to_lower()
	match event_type:
		"battle_execution_admission_blocked":
			if _safe_int(payload.get("room_id", 0), 0) == _selected_room_id:
				_apply_execution_admission_error(payload.get("execution_admission_error", null))
		"battle_execution_status":
			_apply_execution_status(payload.get("execution", null), "ws")
		"planning_sync", "planning_started", "player_ready", "player_unready", "simulation_started", "battle_complete":
			# Older transports carry partial, unversioned events. Treat them as
			# hints and reconcile a versioned authoritative snapshot.
			_refresh_room_data()
		"room_chat":
			print("[TACTICAL_ROOM] Chat WS event received room_id=%d message_id=%d" % [
				_selected_room_id,
				int(payload.get("id", payload.get("message_id", 0))),
			])
			_append_room_chat_message(payload, "ws")
		"room_cancelled":
			_refresh_room_data()
		"player_joined", "player_left", "roster_updated", "planning_locked", "plan_version_changed", "ready_stale", "order_updated", "directive_updated":
			_refresh_room_data()
		_:
			print("[TACTICAL_ROOM] Unhandled room event room_id=%d event=%s" % [_selected_room_id, event_type])


func _apply_planning_sync(planning_data: Dictionary) -> void:
	if planning_data.is_empty():
		return
	_apply_room_snapshot(planning_data, "planning_sync")


func _canonical_room_snapshot(payload: Dictionary) -> Dictionary:
	var room_payload: Dictionary = _as_dictionary(payload.get("room", {}))
	var snapshot_id := int(room_payload.get("id",payload.get("room_id",payload.get("id",_current_room.get("id",0)))))
	var same_room := snapshot_id == int(_current_room.get("id",0))
	var normalized: Dictionary = _current_room.duplicate(true) if same_room else {}
	if payload.is_empty():
		return normalized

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
	if payload.has("consent_token") or not readiness.is_empty():
		normalized["consent_token"] = payload.get("consent_token")
	if not readiness.is_empty():
		normalized["ready_a"] = _as_array(readiness.get("ready_user_ids_team_a", normalized.get("ready_a", [])))
		normalized["ready_b"] = _as_array(readiness.get("ready_user_ids_team_b", normalized.get("ready_b", [])))
	if payload.has("ready_a"):
		normalized["ready_a"] = _as_array(payload.get("ready_a", []))
	if payload.has("ready_b"):
		normalized["ready_b"] = _as_array(payload.get("ready_b", []))

	_merge_team_previews(payload, normalized, same_room)
	return normalized


func _merge_team_previews(payload: Dictionary, normalized: Dictionary, same_room: bool) -> void:
	# Planning returns a deliberately limited public enemy projection. Keep
	# the richer authorized GET fields only for the exact same room, side,
	# viewer and ordered seats. Never merge directives or infer empty seats.
	var source := _as_dictionary(payload.get("room",{}))
	if source.is_empty():
		source = payload
	var viewer_team: String = str(payload.get("viewer_team", _viewer_team_code(normalized))).to_lower()
	for side in ["a","b"]:
		var seats := "team_%s_hero_ids" % side
		var owners := "team_%s_ids" % side
		var previews := "team_%s_heroes" % side
		var limited := "allied_heroes" if side == viewer_team else "enemy_heroes"
		var from_plan := viewer_team in ["a","b"] and payload.get(limited) is Array
		var incoming := _as_array(payload[limited] if from_plan else source.get(previews, []))
		var ids := _as_array(normalized.get(seats, []))
		if not source.has(seats) and (from_plan or source.get(previews) is Array):
			ids = _hero_ids_from_previews(incoming)
		var unchanged := same_room and viewer_team == _viewer_team_code(_current_room) and _roster_confirmed(ids, _as_array(_current_room.get(seats,[]))) and _roster_confirmed(_as_array(normalized.get(owners,[])), _as_array(_current_room.get(owners,[])))
		var previous := _as_array(_current_room.get(previews,[])) if unchanged else []
		var merged: Array = []
		for raw_id in ids:
			var id := int(raw_id)
			var item := _find_hero_in_collection(incoming,id)
			var known := _find_hero_in_collection(previous,id)
			if not item.is_empty() and (not from_plan or (item.has("owner_id") and int(item.owner_id) != int(known.get("owner_id",-1)))):
				known = {}
			if not known.is_empty() or not item.is_empty():
				var preview := known.duplicate(true)
				preview.merge(item,true)
				merged.append(preview)
		normalized[seats] = ids
		normalized[previews] = merged
		if from_plan:
			normalized[limited] = incoming
		elif not unchanged:
			normalized.erase(limited)


func _hero_ids_from_previews(heroes: Array) -> Array:
	var ids: Array = []
	for hero in heroes:
		if hero is Dictionary:
			var hero_id: int = int((hero as Dictionary).get("id", 0))
			if hero_id > 0:
				ids.append(hero_id)
	return ids


func _apply_room_snapshot(room: Dictionary, source: String) -> void:
	var incoming_version: int = int(room.get("state_version", _as_dictionary(room.get("room", {})).get("state_version", 0)))
	var incoming_id: int = int(_as_dictionary(room.get("room", {})).get("id", room.get("id", room.get("room_id", _selected_room_id))))
	if _selected_room_id > 0 and incoming_id != _selected_room_id:
		return
	if incoming_version > 0 and incoming_version < int(_room_versions.get(incoming_id, 0)):
		return
	var next_room := _canonical_room_snapshot(room)
	var snapshot_room_id := int(next_room.get("id", 0))
	if _selected_room_id > 0 and snapshot_room_id > 0 and snapshot_room_id != _selected_room_id:
		return
	var execution: Variant = room.get("execution", _as_dictionary(room.get("room", {})).get("execution", null))
	if execution != null:
		var expected_room := _selected_room_id if _selected_room_id > 0 else int(next_room.get("id", 0))
		var checked := _execution_status.accept(execution, expected_room)
		if not checked.get("ok", false):
			print("[TACTICAL_ROOM] Execution snapshot rejected: %s" % checked.get("reason", "invalid"))
			return
		if checked.get("reason", "") == "late_execution_status":
			return
	if incoming_version > 0:
		_room_versions[incoming_id] = incoming_version
	var guest_was_here := int(_current_room.get("id", 0)) == snapshot_room_id and not _as_array(_current_room.get("team_b_ids", [])).is_empty()
	_current_room = next_room
	_room_sync_unconfirmed = false
	var admission_error: Variant = room.get("execution_admission_error", _as_dictionary(room.get("room", {})).get("execution_admission_error", null))
	_current_room.erase("execution_admission_error")
	if admission_error is String and not admission_error.is_empty() and admission_error.length() <= 128:
		_current_room["execution_admission_error"] = admission_error
	if int(_current_room.get("id", 0)) > 0:
		_selected_room_id = int(_current_room.get("id", _selected_room_id))

	var room_status: String = _current_room_status()
	print("[TACTICAL_ROOM] HTTP/State room snapshot room_id=%d source=%s status=%s" % [
		_selected_room_id,
		source,
		room_status,
	])

	_sync_readiness_from_room(_current_room)
	_sync_selected_roster_from_room(_current_room)
	if _execution_status.has_status():
		_render_execution_status(source)
		return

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

	_note_guest_change(guest_was_here)
	if _current_state == ArenaState.ROOM_VIEW:
		_render_room_view()


func _note_guest_change(guest_was_here: bool) -> void:
	var guest_here := not _as_array(_current_room.get("team_b_ids", [])).is_empty()
	if guest_here and _arena_feedback != null and str(_arena_feedback.get_meta("feedback_key", "")) == "arena_guest_left":
		_show_arena_feedback("")
	if guest_was_here and not guest_here and _viewer_team_code(_current_room) == "a" and _current_room_status() == "waiting":
		# Orders were drafted against the departed lineup; the next guest starts planning anew.
		if _planning != null:
			_planning.reset()
		if is_instance_valid(_tactics_toggle) and _tactics_toggle.button_pressed:
			_tactics_toggle.button_pressed = false
		_show_arena_feedback("arena_guest_left", {"room": _selected_room_id})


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


func _sync_selected_roster_from_room(room: Dictionary) -> void:
	var applied_ids: Array = _viewer_team_hero_ids(room)
	if applied_ids.is_empty():
		if not _is_automatic_duel() and not _hero_submit_in_progress:
			_selected_hero_ids.clear()
			_selected_hero_id = ""
			_update_ready_button_state()
		return
	var sanitized: Array[int] = []
	for raw_id in applied_ids:
		var hero_id: int = _safe_int(raw_id, 0)
		if hero_id > 0 and not sanitized.has(hero_id):
			sanitized.append(hero_id)
	if sanitized.is_empty():
		return
	_selected_hero_ids = sanitized
	_selected_hero_id = str(sanitized[0])
	_update_ready_button_state()


func _transition_to_simulating(source: String) -> void:
	if _simulation_started_handled:
		print("[TACTICAL_ROOM] Duplicate simulation_started ignored room_id=%d source=%s" % [_selected_room_id, source])
		return
	_simulation_started_handled = true
	print("[TACTICAL_ROOM] Simulation started room_id=%d source=%s" % [_selected_room_id, source])
	if _match_status:
		_match_status.text = ArenaText.text("arena_execution_running")
	if _current_state != ArenaState.MATCH_IN_PROGRESS:
		_start_match()


func _apply_execution_status(value: Variant, source: String) -> bool:
	var checked := _execution_status.accept(value, _selected_room_id)
	if not checked.get("ok", false):
		print("[TACTICAL_ROOM] Execution status rejected: %s" % checked.get("reason", "invalid"))
		return false
	if checked.get("reason", "") != "late_execution_status":
		_render_execution_status(source)
	return true


func _apply_execution_admission_error(value: Variant) -> void:
	if _execution_status.has_status() or _current_room_status() != "planning":
		return
	if not value is String or value.is_empty() or value.length() > 128:
		return
	_current_room["execution_admission_error"] = value
	_update_room_status_display()


func _render_execution_status(source: String) -> void:
	var status: Dictionary = _execution_status.snapshot()
	_current_room["execution"] = status
	if status.get("terminal", false):
		_battle_complete_handled = true
		if not _result_loaded and _match_panel != null and _current_state != ArenaState.MATCH_IN_PROGRESS:
			_set_state(ArenaState.MATCH_IN_PROGRESS)
		_fetch_room_result("execution_%s" % source)
		return
	if status.get("state", "") in ["QUEUED", "RETRY_PENDING", "RECOVERY_BLOCKED"]:
		_simulation_started_handled = false
		if _current_state != ArenaState.ROOM_VIEW:
			_set_state(ArenaState.ROOM_VIEW)
		_refresh_preparation_board()
		_room_status_label.text = _execution_status.message()
		return
	_transition_to_simulating("execution_%s" % source)
	if _match_status:
		_match_status.text = _execution_status.message()
	if _progress_bar:
		_progress_bar.indeterminate = true


func _refresh_execution_status() -> void:
	if _selected_room_id <= 0 or _execution_refresh_in_progress:
		return
	var requested_room := _selected_room_id
	var context := _view_context()
	_execution_refresh_in_progress = true
	var response: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_EXECUTION % requested_room)
	if requested_room != _selected_room_id or not _same_view(context):
		return
	_execution_refresh_in_progress = false
	if response.get("ok", false):
		_apply_execution_http_response(response)


func _apply_execution_http_response(response: Dictionary) -> bool:
	if not response.get("ok", false):
		return false
	if response.has("execution"):
		return _apply_execution_status(response.execution, "http_status")
	# NetworkManager adds transport diagnostics to a successful raw JSON object.
	# Keep every application field so the status reader still rejects unknown data.
	var status := response.duplicate(true)
	for field in ["ok", "_status_code", "_request_result", "_request_result_name", "_request_id", "_url"]:
		status.erase(field)
	return _apply_execution_status(status, "http_status")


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
	_result_request_revision += 1
	var context := _result_context()
	print("[TACTICAL_ROOM] Result fetch start room_id=%d trigger=%s" % [_selected_room_id, trigger])
	var requested_room := _selected_room_id
	var res: Dictionary = await _result_get(ApiRoutes.BATTLE_ROOM_RESULT % requested_room)
	if not _same_result_context(context):
		if int(context.revision) == _result_request_revision:
			_result_fetch_in_progress = false
		return
	if not res.get("ok", false):
		_result_fetch_in_progress = false
		if _match_status != null:
			_match_status.text = ArenaText.text("arena_connection_retry")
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
	if int(result_payload.get("room_id", requested_room)) != requested_room:
		return
	var execution: Variant = result_payload.get("execution", res.get("execution", null))
	if execution != null:
		var checked := _execution_status.accept(execution, requested_room)
		if not checked.get("ok", false) or checked.get("reason", "") == "late_execution_status":
			return
	if _execution_status.has_status():
		var status: Dictionary = _execution_status.snapshot()
		if not status.terminal or not status.result_available:
			return
		if result_payload.get("winner_team", null) != status.winner_team:
			return
		if result_payload.has("battle_uuid") and result_payload.battle_uuid != status.battle_uuid:
			return
	var received_uuid := str(result_payload.get("battle_uuid", _result_battle_uuid()))
	if not _return_battle.is_empty() and received_uuid != _return_battle:
		_show_arena_feedback("arena_room_busy")
		return
	_result_loaded = true
	_last_result_payload = result_payload.duplicate(true)
	var can_replay := bool(_execution_status.snapshot().get("replay_available", not received_uuid.is_empty()))
	if _playback_requested and can_replay and not _execution_status.technical_cancelled():
		await _open_recording(true)
		return
	print("[TACTICAL_ROOM] Result fetch success room_id=%d trigger=%s outcome=%s" % [
		_selected_room_id,
		trigger,
		str(result_payload.get("viewer_outcome", "")),
	])
	_show_result_screen(result_payload)


func _handle_room_cancelled(trigger: String) -> void:
	if _execution_status.has_status():
		# Job cancellation has its own committed null-winner result.
		_refresh_execution_status()
		return
	print("[TACTICAL_ROOM] Room cancelled room_id=%d trigger=%s" % [_selected_room_id, trigger])
	var side := _viewer_team_code(_current_room)
	# A player who ends the room is removed from it; a timer keeps both teams listed.
	var rival_left: bool = _current_room_status() == "cancelled" and not side.is_empty() and _as_array(_current_room.get("team_b_ids" if side == "a" else "team_a_ids", [])).is_empty()
	_return_to_room_list(("arena_host_left" if side == "b" else "arena_rival_closed") if rival_left else "arena_room_closed")


func _reset_room_completion_guards() -> void:
	_result_request_revision += 1
	_account_request_revision += 1
	_result_account_text = ""
	_result_final_state_lines.clear()
	_simulation_started_handled = false
	_battle_complete_handled = false
	_result_fetch_in_progress = false
	_result_loaded = false
	_execution_status.reset()
	_replay_launch_busy = false
	if is_instance_valid(_replay_skip):
		_replay_skip.hide()
		_replay_retry.hide()
	_execution_refresh_in_progress = false
	if _progress_bar:
		_progress_bar.indeterminate = false


func _reset_room_flow_state(forget_chat: bool = true) -> void:
	if is_instance_valid(_tactics_toggle):
		_tactics_toggle.set_pressed_no_signal(false)
	_show_arena_feedback("")
	_uncertain_admission = {}
	_ready_recheck = false
	_view_serial += 1
	_room_list_revision += 1
	_resume_serial += 1
	_room_action_in_progress = false
	_playback_requested = false
	_return_battle = ""
	_moments.clear()
	if is_instance_valid(_resume_button):
		_resume_button.disabled = false
	if is_instance_valid(_lobby):
		_lobby.detach()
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
	_selected_hero_ids.clear()
	_hero_submit_in_progress = false
	_ready_request_in_progress = false
	_room_sync_unconfirmed = false
	_room_request_in_progress = false
	if _planning != null:
		_planning.reset()
	_is_ready = false
	_opponent_ready = false
	if forget_chat:
		_clear_room_chat()
	if _ready_btn:
		_ready_btn.text = ArenaText.text("arena_ready")
		_ready_btn.disabled = false
		_ready_btn.tooltip_text = ""
	if _open_replay_btn:
		_open_replay_btn.text = ArenaText.text("arena_replay")
		_open_replay_btn.tooltip_text = ""
		_open_replay_btn.disabled = true


func _update_ready_button_state() -> void:
	if _ready_btn == null:
		return
	if _hero_submit_in_progress or _room_sync_unconfirmed:
		_ready_btn.disabled = true
		_ready_btn.text = ArenaText.text("arena_saving" if _hero_submit_in_progress else "arena_reconnect")
		return
	if _execution_status.has_status():
		_ready_btn.disabled = true
		_ready_btn.text = ArenaText.text("arena_plan_frozen")
		return
	if bool(_current_room.get("spectator",false)):
		_ready_btn.disabled = true
		_ready_btn.text = _ui_copy("Spectating · read only", "Спостереження · лише перегляд", "Obserwacja · tylko podgląd")
		_ready_btn.tooltip_text = _ui_copy("Only participants can deploy heroes or Ready.", "Лише учасники можуть обирати героїв і підтверджувати готовність.", "Tylko uczestnicy mogą wybierać bohaterów i zgłaszać gotowość.")
		return
	if _is_automatic_duel():
		var committed: bool = not _viewer_team_hero_ids(_current_room).is_empty()
		_ready_btn.custom_minimum_size.x = 230
		_ready_btn.add_theme_font_size_override("font_size", 12)
		_leave_room_btn.text = ArenaText.text("arena_duel_withdraw")
		_ready_btn.text = ArenaText.text("arena_saving" if _hero_submit_in_progress else "arena_duel_committed" if committed else "arena_commit_hero")
		_ready_btn.disabled = _hero_submit_in_progress or committed or not _selected_roster_is_valid_for_room() or not NetworkManager.protected_session_available()
		_ready_btn.tooltip_text = ArenaText.text("arena_duel_persistent" if committed else "arena_duel_commit_hint")
		return
	if _ready_request_in_progress:
		_ready_btn.text = ArenaText.text("arena_saving")
		_ready_btn.disabled = true
		return
	if not _is_ready and _planning != null and (_planning.dirty or _planning.saving):
		_ready_btn.text = ArenaText.text("arena_save_before_ready")
		_ready_btn.disabled = true
		return
	var room_status: String = _current_room_status()
	if room_status == "waiting":
		_ready_btn.text = ArenaText.text("arena_wait_opponent")
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = ArenaText.text("arena_ready_when_planning")
		return
	if room_status != "planning":
		_ready_btn.text = ArenaText.text("arena_ready_unavailable")
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = ArenaText.text("arena_ready_when_planning")
		return
	if _current_room.has("execution_admission_error"):
		_ready_btn.text = ArenaText.text("arena_retry_ready")
		_ready_btn.disabled = false
		_ready_btn.tooltip_text = ArenaText.text("arena_plan_editable")
		return
	if _is_ready:
		_ready_btn.text = _ui_copy("Withdraw Ready", "Відкликати готовність", "Wycofaj gotowość")
		_ready_btn.disabled = not NetworkManager.protected_session_available()
		_ready_btn.tooltip_text = ArenaText.text("arena_plan_frozen")
		return
	if not _selected_hero_is_available() or not _selected_roster_is_valid_for_room():
		_ready_btn.text = ArenaText.text("arena_select_first")
		_ready_btn.disabled = true
		_ready_btn.tooltip_text = ArenaText.text("arena_select_first")
		return
	_ready_btn.text = ArenaText.text("arena_ready")
	_ready_btn.disabled = false
	_ready_btn.tooltip_text = ArenaText.text("arena_plan_editable")


func _current_room_status() -> String:
	return str(_current_room.get("status", "waiting")).to_lower()


func _planning_seconds_remaining() -> int:
	if not _current_room.has("planning_seconds_remaining"):
		return -1
	return _safe_int(_current_room.get("planning_seconds_remaining", -1), -1)


func _viewer_team_hero_ids(room: Dictionary) -> Array:
	var viewer_team: String = _viewer_team_code(room)
	if viewer_team == "a":
		return _as_array(room.get("team_a_hero_ids", []))
	if viewer_team == "b":
		return _as_array(room.get("team_b_hero_ids", []))
	return []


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


func _array_has_int(values: Array, target: int) -> bool:
	for value in values:
		if _safe_int(value, 0) == target:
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
		var room_id: int = _selected_room_id
		if room_id <= 0 or _room_chat_sends.has(room_id) or _chat_binding._history_loading:
			return
		var draft: String = _chat_input.text
		_room_chat_send_serial += 1
		var serial: int = _room_chat_send_serial
		_room_chat_sends[room_id] = serial
		_chat_binding.set_room_sending(true)
		print("[TACTICAL_ROOM] Chat send request room_id=%d" % room_id)
		var response: Dictionary = await _post_room_chat_message(room_id, text)
		if not is_inside_tree() or is_queued_for_deletion() or _room_chat_sends.get(room_id) != serial:
			return
		_room_chat_sends.erase(room_id)
		_chat_binding.set_room_sending(_room_chat_sends.has(_selected_room_id))
		if not response.get("ok", false):
			print("[TACTICAL_ROOM] Chat send failure room_id=%d status=%s error=%s" % [
				room_id,
				str(response.get("_status_code", "")),
				str(response.get("error", "unknown")),
			])
			if _selected_room_id == room_id and _current_chat_channel == "room":
				_append_chat_line("System", "Room chat send failed. Draft retained.")
			return
		_chat_binding.confirm_room_send(room_id, draft)
		print("[TACTICAL_ROOM] Chat message persisted room_id=%d message_id=%d" % [
			room_id,
			int(response.get("id", response.get("message_id", 0))),
		])
		if _selected_room_id == room_id:
			_append_room_chat_message(response, "send_response")
		return
	_chat_binding.send_message()


func _post_room_chat_message(room_id: int, text: String) -> Dictionary:
	return await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_CHAT_MESSAGE % room_id, {"text": text})


func _on_chat_submitted(_text: String) -> void:
	_on_send_chat()


#
# Hero Loading Handlers
#

func _on_heroes_loaded(heroes: Array) -> void:
	if _arena_roster_known:
		return
	if _lobby != null:
		_lobby.show_heroes(heroes)
	if _current_state == ArenaState.ROOM_VIEW:
		if _hero_list:
			_render_heroes_in_list(heroes, _hero_list)


func _on_heroes_failed(err: String) -> void:
	if _arena_roster_known or _options_pending:
		return
	print("[ARENA] Hero load failed: %s" % err)
	_show_arena_feedback("arena_connection_retry")


#
# Top Bar Navigation Handlers
#

func _on_settings_pressed() -> void:
	print("[ArenaScene] Navigation: Settings")
	UIManager.navigate_to("Settings")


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
	if _healing_timer:
		_healing_timer.stop()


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
	_selected_hero_ids.clear()
	_hero_submit_in_progress = false
	_is_ready = false
	_opponent_ready = false
	# The global room chat remains bound while the gameplay view detaches.


func _ensure_visible_previews() -> void:
	if not _vs_label.is_visible_in_tree() or is_instance_valid(_player_card_hero_visual):
		return
	_setup_hero_card_previews()
	_update_player_preview()
	_update_opponent_preview()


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
	viewport.render_target_update_mode = SubViewport.UPDATE_WHEN_VISIBLE
	viewport_container.add_child(viewport)

	var camera: Camera3D = Camera3D.new()
	camera.name = "PreviewCamera"
	camera.fov = 32.0
	camera.current = true
	viewport.add_child(camera)
	camera.look_at_from_position(Vector3(0.0, 1.4, 4.0), Vector3(0.0, 1.1, 0.0), Vector3.UP)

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

	var hero_visual := load("res://scenes/presentation/Hero3D.tscn").instantiate() as Node3D
	if hero_visual == null:
		return null
	hero_visual.name = "Hero3D"
	hero_visual.install_action_animation_library = false
	root.add_child(hero_visual)
	if hero_visual.has_method("set_team_id"):
		hero_visual.call("set_team_id", team_id)
	if hero_visual.has_method("set_preview_pose"):
		hero_visual.call("set_preview_pose")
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
	var signature: String = JSON.stringify(hero) + team_id
	if str(hero_visual.get_meta("preview_signature", "")) == signature:
		return
	hero_visual.set_meta("preview_signature", signature)
	var preview_hero: Dictionary = hero.duplicate(true)
	preview_hero["team_id"] = team_id
	if hero_visual.has_method("configure_from_hero"):
		hero_visual.call("configure_from_hero", preview_hero)
	if hero_visual.has_method("set_preview_pose"):
		hero_visual.call("set_preview_pose")


func _on_arena_auth_state(state: String, _message: String) -> void:
	if state != "authenticated":
		_disconnect_room_ws()
	elif _selected_room_id > 0:
		_ws_reconnect_at = 0
		_connect_room_ws(_selected_room_id)
		_refresh_room_data()


func _find_arena_control(node_name: String) -> Node:
	var node: Node = find_child(node_name, true, false)
	if node == null and is_instance_valid(_room_right_panel):
		node = _room_right_panel.find_child(node_name, true, false)
	return node


func _compact_room_content() -> void:
	if not is_instance_valid(_room_context):
		return
	# Keep the four-column stat grid and full action labels. The two nested
	# card margins otherwise add 80 px to the hero panel in the reserved page.
	var left: PanelContainer = _room_view_panel.get_node("LeftPanel")
	var selected: PanelContainer = left.get_node("LeftMargin/LeftVBox/SelectedHeroPanel")
	var center: PanelContainer = _room_view_panel.get_node("CenterPanel")
	for entry: Array in [[left, 2.0], [selected, 2.0], [center, 4.0]]:
		var panel: PanelContainer = entry[0]
		var style: StyleBox = panel.get_theme_stylebox("panel").duplicate()
		style.set_content_margin_all(float(entry[1]))
		panel.add_theme_stylebox_override("panel", style)
	for entry: Array in [[left.get_node("LeftMargin"), 4], [selected.get_node("SelectedHeroMargin"), 2], [center.get_node("CenterMargin"), 12]]:
		for edge: String in ["left", "top", "right", "bottom"]:
			entry[0].add_theme_constant_override("margin_" + edge, int(entry[1]))
	# Preserve the full action labels while fitting the reserved 1366px shell.
	center.get_node("CenterMargin").add_theme_constant_override("margin_left", 6)
	center.get_node("CenterMargin").add_theme_constant_override("margin_right", 6)
	_room_view_panel.add_theme_constant_override("separation", 8)
