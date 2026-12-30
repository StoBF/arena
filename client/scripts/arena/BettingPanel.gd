extends VBoxContainer
## Coin-only single tickets. Confirmation retains the exact server quote.
signal watch_room(room_id: int)
const Board := preload("res://scripts/arena/PreparationBoard.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
var _toggle: Button
var _body: VBoxContainer
var _account: Label
var _matches: OptionButton
var _market: OptionButton
var _outcome: OptionButton
var _stake: SpinBox
var _quote: Label
var _rules: Label
var _status: Label
var _closed: Label # Why nobody can bet on this battle; next to it, not below the form.
var _history: Label
var _confirm: Button
var _watch: Button
var _offers: Array = []
var _available := "0"
var _allowed := false
var _busy := false
var _loading := false
var _account_unsure := false # The last read of the account failed.
var _job_id := ""
var _room_id := 0
var _request: Dictionary = {}
var _limit_notice := ""
var _limit_until := 0

func _ready() -> void:
	name = "SpectatorBetting"
	theme = ThemeController.grid_theme
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_toggle = Button.new()
	_toggle.name = "ToggleBetting"
	_toggle.text = Board.copy("Spectator bets / tickets ▾", "Ставки глядачів / квитки ▾", "Zakłady widzów / kupony ▾")
	_toggle.toggle_mode = true
	_toggle.toggled.connect(func(open: bool) -> void:
		_body.visible = open
		if open: refresh()
	)
	add_child(_toggle)
	_body = VBoxContainer.new()
	_body.add_theme_constant_override("separation",6)
	_body.hide()
	add_child(_body)
	_matches = OptionButton.new()
	_matches.fit_to_longest_item = false
	_matches.item_selected.connect(func(index: int) -> void:
		var match_data: Dictionary = _matches.get_item_metadata(index)
		_job_id = str(match_data.get("job_id",""))
		_room_id = int(match_data.get("room_id",0)) if match_data.get("room_id") != null else 0
		refresh()
	)
	_body.add_child(_matches)
	_closed = HeroHp.warning_label("BetsClosedReason")
	_body.add_child(_closed)
	var watch := Button.new()
	_watch = watch
	watch.text = Board.copy("Watch selected room", "Спостерігати за кімнатою", "Obserwuj wybrany pokój")
	watch.pressed.connect(func() -> void:
		if _room_id > 0: watch_room.emit(_room_id)
	)
	_body.add_child(watch)
	_market = OptionButton.new()
	_market.fit_to_longest_item = false
	_market.item_selected.connect(func(_index: int) -> void: _select_market())
	_body.add_child(_market)
	_outcome = OptionButton.new()
	_outcome.item_selected.connect(func(_index: int) -> void: _preview())
	_body.add_child(_outcome)
	_stake = SpinBox.new()
	_stake.min_value = 1
	_stake.max_value = 1000
	_stake.step = 1
	_stake.value = 100
	_stake.prefix = Board.copy("Stake", "Ставка", "Stawka") + " "
	_stake.value_changed.connect(func(_value: float) -> void: _preview())
	_body.add_child(_stake)
	_account = _label()
	_show_account()
	AppState.account_changed.connect(_show_account)
	_quote = _label()
	_rules = _label()
	_confirm = Button.new()
	_confirm.name = "ConfirmFixedBet"
	_confirm.text = Board.copy("Review bet", "Перевірити ставку", "Sprawdź zakład")
	_confirm.pressed.connect(_review)
	_body.add_child(_confirm)
	_status = _label()
	_history = _label()
	var timer := Timer.new()
	timer.wait_time = 2.0
	timer.timeout.connect(_poll)
	add_child(timer)
	timer.start()

## A folded panel still follows an open bet, so the top row learns how it ended.
## While a battle is being watched the panel is off screen and nothing is asked:
## a changed balance would give the result away.
func _poll() -> void:
	if not is_visible_in_tree() or not NetworkManager.polling_allowed(): return
	if _body.visible: refresh()
	elif _account_unsure or float(AppState.reserved()) > 0.0: _read_account()

## The server's account goes to AppState; the top row and this panel both show that.
func _read_account() -> void:
	if not NetworkManager.protected_session_available(): return
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	_account_unsure = not me.get("ok",false) or int(me.get("id",0)) != AppState.user_id()
	if not _account_unsure: AppState.consume_authenticated_me_response(me)

func _show_account() -> void:
	_account.text = Words.text("reward_current_account") % [AppState.balance(),AppState.reserved()]

func _label() -> Label:
	var label := Label.new()
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.add_theme_font_size_override("font_size",13)
	_body.add_child(label)
	return label

func refresh_text() -> void:
	if _toggle == null: return
	_toggle.text = Board.copy("Spectator bets / tickets ▾", "Ставки глядачів / квитки ▾", "Zakłady widzów / kupony ▾")
	_stake.prefix = Board.copy("Stake", "Ставка", "Stawka") + " "
	_confirm.text = Board.copy("Review bet", "Перевірити ставку", "Sprawdź zakład")
	_watch.text = Board.copy("Watch selected room", "Спостерігати за кімнатою", "Obserwuj wybrany pokój")
	_show_account()
	for index in range(_market.item_count):
		_market.set_item_text(index,_caption(str(_offers[index].market_type)))
	for index in range(_outcome.item_count):
		var outcome := str(_outcome.get_item_metadata(index))
		_outcome.set_item_text(index,_caption(outcome)+" ×"+str(_offers[_market.selected].odds[outcome]))
	_preview()

func refresh() -> void:
	if _loading or _busy or not NetworkManager.protected_session_available(): return
	_loading = true
	var account := AppState.user_id()
	var list: Dictionary = await NetworkManager.get_json("/betting/fixed/scheduled")
	if not is_inside_tree() or account != AppState.user_id():
		_loading = false
		return
	if list.get("ok",false):
		_matches.clear()
		var listed := false
		for entry: Dictionary in list.get("matches",[]):
			var room := "#"+_whole(entry.room_id) if entry.get("room_id") != null else Board.copy("Raid","Рейд","Rajd")
			_matches.add_item("%s · %s · %s" % [room,entry.get("mode",""),entry.get("state","")])
			_matches.set_item_metadata(_matches.item_count-1,entry)
			if str(entry.job_id) == _job_id:
				_matches.select(_matches.item_count-1)
				listed = true
		if not listed: _choose_next_match()
	_read_account() # Not awaited: a slow answer must not hold up the rest or the next read.
	if not _job_id.is_empty():
		var response: Dictionary = await NetworkManager.get_json("/betting/fixed/jobs/"+_job_id)
		if response.get("ok",false): apply_quote(response)
		else:
			_allowed = false
			_status.text = Board.copy("Quote unconfirmed. Reconnect and retry.", "Котирування не підтверджено. Відновіть з’єднання.", "Kurs niepotwierdzony. Połącz się ponownie.")
	else:
		_status.text = Board.copy("No frozen scheduled matches yet.", "Поки немає запланованих зафіксованих матчів.", "Brak zaplanowanych meczów z zamkniętym składem.")
	var history: Dictionary = await NetworkManager.get_json("/betting/fixed/tickets?limit=5")
	if history.get("ok",false):
		var lines := PackedStringArray([Board.copy("Recent tickets", "Останні квитки", "Ostatnie kupony")])
		for ticket: Dictionary in history.get("tickets",[]):
			var payout := _whole(ticket.payout) if ticket.get("payout") != null else Board.copy("no payout yet","виплати ще немає","jeszcze bez wypłaty")
			lines.append("#%s · %s × %s · %s · %s" % [_whole(ticket.id),_whole(ticket.stake),ticket.locked_odds,ticket.state,payout])
		_history.text = "\n".join(lines)
	_loading = false
	_preview()

## JSON turns every number into a fraction: 5 arrives as 5.0.
func _whole(value: Variant) -> String:
	return str(int(value)) if value is float and value == floorf(value) else str(value)

## The chosen battle has left the server's list. Its quote must not stay on screen.
func _choose_next_match() -> void:
	_job_id = ""
	_room_id = 0
	apply_quote({})
	_quote.text = ""
	_rules.text = ""
	if _matches.item_count == 0: return
	var next := 0
	for index in range(_matches.item_count):
		var entry: Dictionary = _matches.get_item_metadata(index)
		if str(entry.get("state","")) == "QUEUED" and entry.get("disabled_reason") == null: # Still takes bets.
			next = index
			break
	_matches.select(next)
	var match_data: Dictionary = _matches.get_item_metadata(next)
	_job_id = str(match_data.job_id)
	_room_id = int(match_data.room_id) if match_data.get("room_id") != null else 0

func apply_quote(response: Dictionary) -> void:
	var selected_kind := str(_offers[_market.selected].get("market_type","")) if _market.selected >= 0 and _market.selected < _offers.size() else ""
	_offers = response.get("offers",[])
	_available = str(response.get("available_balance","0"))
	_allowed = bool(response.get("can_bet",false))
	_market.clear()
	for offer: Dictionary in _offers:
		_market.add_item(_caption(str(offer.market_type)))
		if str(offer.market_type) == selected_kind: _market.select(_market.item_count-1)
	_status.text = Board.copy("Participants cannot bet on their match.", "Учасники не можуть ставити на свій матч.", "Uczestnicy nie mogą obstawiać własnego meczu.") if response.get("disabled_reason") == "PARTICIPANT_CANNOT_BET" else ""
	_closed.visible = response.get("disabled_reason") == "HERO_HP_NOT_FULL"
	_closed.text = HeroHp.text("bets_closed") if _closed.visible else ""
	# The quote is read again every two seconds; the notice must outlive that.
	if _status.text.is_empty() and Time.get_ticks_msec() < _limit_until:
		_status.text = _limit_notice
	_select_market()

func _select_market() -> void:
	var prior := str(_outcome.get_item_metadata(_outcome.selected)) if _outcome.selected >= 0 else ""
	_outcome.clear()
	if _market.selected < 0 or _market.selected >= _offers.size(): return
	var offer: Dictionary = _offers[_market.selected]
	for outcome: String in offer.odds:
		_outcome.add_item(_caption(outcome)+"  ×"+str(offer.odds[outcome]))
		_outcome.set_item_metadata(_outcome.item_count-1,outcome)
		if prior == outcome: _outcome.select(_outcome.item_count-1)
	_stake.min_value = int(offer.limits.min_stake)
	_stake.max_value = int(offer.limits.max_stake)
	_preview()

func _preview() -> void:
	_confirm.disabled = true
	if _market.selected < 0 or _market.selected >= _offers.size() or _outcome.selected < 0: return
	var offer: Dictionary = _offers[_market.selected]
	var outcome := str(_outcome.get_item_metadata(_outcome.selected))
	var stake := int(_stake.value)
	var parts := str(offer.odds[outcome]).split(".")
	var fraction := (parts[1] if parts.size() > 1 else "").rpad(4,"0").left(4)
	var odds_units := int(parts[0]) * 10000 + int(fraction)
	var total := (stake * odds_units) / 10000
	_quote.text = Board.copy("Available: %s coins\nStake %d → total %d · profit %d\nCloses %s UTC", "Доступно: %s монет\nСтавка %d → разом %d · прибуток %d\nЗакриття %s UTC", "Dostępne: %s monet\nStawka %d → zwrot %d · zysk %d\nZamknięcie %s UTC") % [_available,stake,total,total-stake,str(offer.deadline).replace("T"," ").left(19)]
	_rules.text = Board.copy("Fixed test prices, not win probabilities. One ticket per market. Total return rounds down and includes stake.\nStake limit %s; account liability %s; market payout %s.", "Фіксовані тестові ціни, не ймовірності перемоги. Один квиток на ринок. Загальне повернення округлюється вниз і включає ставку.\nЛіміт ставки %s; відповідальність рахунку %s; виплата ринку %s.", "Stałe kursy testowe, nie prawdopodobieństwa. Jeden kupon na rynek. Zwrot zaokrąglany w dół, zawiera stawkę.\nLimit stawki %s; konta %s; wypłat rynku %s.") % [_whole(offer.limits.max_stake),_whole(offer.limits.account_liability),_whole(offer.limits.market_payout)]
	_rules.text += "\n"+Board.copy("Technical failure, abandonment or invalid result: full stake refund. Changed quotes require a new confirmation.","Технічний збій, скасування чи недійсний результат: повне повернення ставки. Змінений коефіцієнт потребує нового підтвердження.","Błąd techniczny, anulowanie lub nieważny wynik: pełny zwrot stawki. Nowy kurs wymaga ponownego potwierdzenia.")
	if str(offer.market_type)=="first_knockdown":
		_rules.text += "\n"+Board.copy("Affected team; ordered by tick then event sequence. No qualifying event: No knockdown.","Команда постраждалого; порядок за тіком, потім номером події. Без відповідної події: Без нокдаунів.","Drużyna powalonego; kolejność według taktu i numeru zdarzenia. Brak zdarzenia: Bez powalenia.")
	_confirm.disabled = _busy or not _allowed or str(offer.state) != "OPEN" or float(_available) < stake
	_confirm.tooltip_text = HeroHp.text("bets_closed") if offer.get("reason") == "HERO_HP_NOT_FULL" else str(offer.state) if str(offer.state) != "OPEN" else _status.text

func _review() -> void:
	if _confirm.disabled: return
	var offer: Dictionary = _offers[_market.selected]
	var outcome := str(_outcome.get_item_metadata(_outcome.selected))
	var quote := {"offer_id":int(offer.id),"outcome":outcome,"stake":int(_stake.value),"expected_odds":str(offer.odds[outcome]),"odds_version":str(offer.odds_version)}
	if _request.is_empty() or _request.get("offer_id") != quote.offer_id or _request.get("outcome") != outcome or _request.get("stake") != quote.stake or _request.get("odds_version") != quote.odds_version:
		_request = quote
		_request["request_key"] = Crypto.new().generate_random_bytes(16).hex_encode()
	var dialog := ConfirmationDialog.new()
	dialog.title = Board.copy("Confirm coin bet", "Підтвердження ставки монетами", "Potwierdź zakład monetami")
	dialog.dialog_text = _caption(str(offer.market_type))+" / "+_caption(outcome)+" ×"+str(offer.odds[outcome])+"\n"+_quote.text
	dialog.confirmed.connect(func() -> void:
		dialog.queue_free()
		_send()
	)
	dialog.canceled.connect(dialog.queue_free)
	add_child(dialog)
	dialog.popup_centered(Vector2i(460,260))

func _send() -> void:
	if _busy: return
	_busy = true
	_preview()
	var response: Dictionary = await _post_ticket(_request)
	_busy = false
	if not is_inside_tree(): return
	if response.get("ok",false):
		_status.text = Board.copy("Accepted at ×", "Прийнято за ×", "Przyjęto po ×")+str(response.locked_odds)
		_request = {}
	else:
		var detail: Variant = response.get("detail",{})
		var code := str(detail.get("code",response.get("error","UNCONFIRMED"))) if detail is Dictionary else str(detail)
		_status.text = Board.copy("Not accepted: ", "Не прийнято: ", "Nie przyjęto: ")+(HeroHp.text("bets_closed") if code == "HERO_HP_NOT_FULL" else code)
		_limit_notice = Words.limit_notice(response)
		if not _limit_notice.is_empty():
			_status.text = _limit_notice
			_limit_until = Time.get_ticks_msec() + int(detail.get("retry_after_seconds", 1)) * 1000
		if code == "ODDS_CHANGED": _request = {}
	# Anything already under way began before the bet and does not know about it.
	_read_account()
	while _loading: await get_tree().process_frame
	await refresh()

func _post_ticket(ticket: Dictionary) -> Dictionary:
	return await NetworkManager.post_json("/betting/fixed/tickets",ticket)

func _caption(key: String) -> String:
	var captions := {"pvp_outcome":["Match outcome","Результат матчу","Wynik meczu"],"first_knockdown":["First knocked-down team","Перша команда з нокдауном","Pierwsza powalona drużyna"],"raid_outcome":["Raid party outcome","Результат рейдової групи","Wynik drużyny rajdu"],"a":["Team A","Команда A","Drużyna A"],"b":["Team B","Команда B","Drużyna B"],"draw":["Draw","Нічия","Remis"],"none":["No knockdown","Без нокдаунів","Bez powalenia"],"victory":["Party victory","Перемога групи","Zwycięstwo drużyny"],"defeat":["Party defeat","Поразка групи","Porażka drużyny"]}
	var words: Array = captions.get(key,[key,key,key])
	return Board.copy(str(words[0]),str(words[1]),str(words[2]))
