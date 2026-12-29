extends SceneTree
## Actual Main/Login/pages/HTTP. Scripted Godot signals, never native pointer.
## The only intentional POST is ordinary login; no inventory command is sent.
const EXPECTED_ORIGIN := "http://127.0.0.1:52813"
var network: Node
var app: Node
var ui: Node
var shell: Control
var account: Dictionary = {}
var baseline: Array = []
var stages: Array = []
var checks: Array = []
var requests: Dictionary = {}
var output := ""
var finished := false

func _initialize() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> bool:
	checks.append({"passed": value, "label": label})
	if not value: push_error("[LiveWarehouseReadonly] " + label)
	return value

func _until(condition: Callable, label: String, timeout_ms := 35000) -> bool:
	var started := Time.get_ticks_msec()
	while not bool(condition.call()) and Time.get_ticks_msec() - started < timeout_ms:
		await process_frame
	return check(bool(condition.call()), label)

func _sample_requests() -> void:
	for identity: Variant in network.get("_active_requests"):
		var row: Dictionary = network.get("_active_requests")[identity]
		requests[str(identity)] = {"method": str(row.get("method", "")), "path": str(row.get("endpoint", "")).get_slice("?", 0)}

func _run() -> void:
	network = root.get_node("NetworkManager")
	app = root.get_node("AppState")
	ui = root.get_node("UIManager")
	output = OS.get_environment("ARENA_READONLY_OUTPUT")
	var login_path := OS.get_environment("ARENA_READONLY_LOGIN")
	var server := root.get_node("ServerConfig")
	if not check(server.base_url() == EXPECTED_ORIGIN and bool(server.snapshot().demo_override), "explicit isolated loopback profile is selected") or output.is_empty() or login_path.is_empty():
		_finish()
		return
	if not check(not FileAccess.file_exists(output), "fresh output receipt preserves earlier evidence"):
		output = ""
		_finish()
		return
	var private_data: Variant = JSON.parse_string(FileAccess.get_file_as_string(login_path))
	if private_data is Dictionary:
		for raw: Variant in private_data.get("accounts", []):
			if raw is Dictionary and str(raw.get("label", "")).to_upper() == "A": account = raw.duplicate(true)
	if not check(int(account.get("user_id", 0)) == 1 and not str(account.get("email", "")).is_empty() and not str(account.get("password", "")).is_empty(), "known fixture account A has ordinary login credentials"):
		_finish()
		return
	process_frame.connect(_sample_requests)
	app.clear_tokens()
	var readiness: Dictionary = await network.get_json("/health/ready")
	if not check(bool(readiness.get("ok", false)) and int(readiness.get("_status_code", 0)) == 200 and readiness.get("ready") == true and str(readiness.get("code", "")) == "READY", "real Arena API reports HTTP200 ready=true code=READY"):
		_finish()
		return
	shell = load("res://scenes/Main.tscn").instantiate()
	root.add_child(shell)
	root.size = Vector2i(1366, 768)
	if not await _ordinary_login():
		_finish()
		return
	var grid: Dictionary = await network.get_json("/inventory/grid")
	if not check(bool(grid.get("ok", false)) and grid.get("slots", []).size() == 100, "actual game API returns 100 physical inventory slots"):
		_finish()
		return
	baseline = _normalize(grid.slots)
	var http_reference_path := OS.get_environment("ARENA_READONLY_BASELINE_HTTP")
	var http_reference: Variant = JSON.parse_string(FileAccess.get_file_as_string(http_reference_path)) if not http_reference_path.is_empty() else null
	if not check(http_reference is Dictionary and str(http_reference.get("verdict", "")) == "PASS" and str(http_reference.get("identity", {}).get("database", "")) == "arena_gameplay_20261215_test" and _backend_rows(http_reference.get("grid_after_unequip", {})) == baseline, "ordinary fresh login matches the completed backend fixture's exact physical inventory"):
		_finish()
		return
	var prior := OS.get_environment("ARENA_READONLY_REFERENCE")
	if not prior.is_empty():
		var reference: Variant = JSON.parse_string(FileAccess.get_file_as_string(prior))
		if not check(reference is Dictionary and _same_rows(reference.get("baseline", []), baseline), "fresh client process recovers the prior process's exact inventory"):
			_finish()
			return
	if not await _navigate("Warehouse") or not await _warehouse_stage("initial"):
		_finish()
		return
	var warehouse: Node = ui.get("_current_scene")
	var filters: OptionButton = warehouse.get("_filter_option")
	for index in [1, 2, 3, 0]:
		filters.select(index)
		filters.item_selected.emit(index)
		await process_frame
		if not await _warehouse_stage("filter_%d" % index):
			_finish()
			return
	warehouse.get("_refresh_button").pressed.emit()
	if not await _warehouse_ready() or not await _warehouse_stage("refresh"):
		_finish()
		return
	if not await _navigate("Hero") or not await _until(func(): return not bool(ui.get("_current_scene").get("_hero_loading")), "ordinary Hero page HTTP load completes"):
		_finish()
		return
	if not await _navigate("Warehouse") or not await _warehouse_stage("hero_to_warehouse"):
		_finish()
		return
	shell.get("_command_deck").get("_logout").pressed.emit()
	if not await _ordinary_login() or not await _navigate("Warehouse") or not await _warehouse_stage("logout_login"):
		_finish()
		return
	_finish()

func _ordinary_login() -> bool:
	if not await _until(func(): return ui.get("_current_scene_name") == "Login", "ordinary Login scene opens"): return false
	var form: Node = ui.get("_current_scene")
	form.get("_login_field").text = str(account.email)
	form.get("_password_field").text = str(account.password)
	form.get("_login_btn").pressed.emit()
	if not await _until(func(): return ui.get("_current_scene_name") == "PlayerHub" and app.is_logged_in(), "ordinary Login button reaches authenticated Hub"): return false
	return check(app.user_id() == int(account.user_id), "ordinary /auth/me identifies the expected fixture owner")

func _navigate(route: String) -> bool:
	var buttons: Dictionary = shell.get("_command_deck").get("_buttons")
	if not check(buttons.has(route), "ordinary command deck has " + route): return false
	buttons[route].pressed.emit()
	if not await _until(func(): return ui.get("_current_scene_name") == route, "ordinary command button opens " + route): return false
	return await _warehouse_ready() if route == "Warehouse" else true

func _warehouse_ready() -> bool:
	return await _until(func():
		var page: Node = ui.get("_current_scene")
		return is_instance_valid(page) and ui.get("_current_scene_name") == "Warehouse" and bool(page.get("_equipment_state_known")) and page.get("_grid").get_child_count() == 100 and not bool(page.get("_refresh_button").disabled), "actual Warehouse HTTP state and 100 cell controls finish loading")

func _normalize(slots: Array) -> Array:
	var rows: Array = []
	for index in range(100): rows.append({"index": index, "id": 0, "quantity": 0, "version": 0})
	for raw: Variant in slots:
		if not raw is Dictionary: continue
		var index := int(raw.get("slot_index", -1))
		if index < 0 or index >= 100: continue
		var item: Variant = raw.get("item")
		if item is Dictionary and not item.is_empty():
			rows[index] = {"index": index, "id": int(item.get("id", 0)), "quantity": int(item.get("stack_qty", 0)), "version": int(item.get("version", 0))}
	return rows

func _backend_rows(summary: Dictionary) -> Array:
	if int(summary.get("cell_count", 0)) != 100: return []
	var rows: Array = []
	for index in range(100):
		var item: Dictionary = summary.get("occupied", {}).get(str(index), {})
		rows.append({"index": index, "id": int(item.get("item_id", 0)), "quantity": int(item.get("quantity", 0)), "version": int(item.get("version", 0))})
	return rows

func _same_rows(first: Array, second: Array) -> bool:
	if first.size() != 100 or second.size() != 100: return false
	for index in range(100):
		if not first[index] is Dictionary or not second[index] is Dictionary: return false
		for key: String in ["index", "id", "quantity", "version"]:
			if int(first[index].get(key, -1)) != int(second[index].get(key, -2)): return false
	return true

func _warehouse_stage(label: String) -> bool:
	var warehouse: Node = ui.get("_current_scene")
	var grid: Dictionary = await network.get_json("/inventory/grid")
	if not check(bool(grid.get("ok", false)) and _normalize(grid.get("slots", [])) == baseline, label + ": real HTTP inventory IDs/cells/quantities/versions remain unchanged"): return false
	if not check(_normalize(warehouse.get("_inventory_slots")) == baseline, label + ": ordinary Warehouse state matches real HTTP"): return false
	var cells: Node = warehouse.get("_grid")
	var positions: Array = []
	var valid := cells.get_child_count() == 100 and int(cells.get("columns")) == 20
	for index in range(cells.get_child_count()):
		var cell: Control = cells.get_child(index)
		var item: Dictionary = cell.get("item")
		valid = valid and int(cell.get("slot_index")) == index and int(item.get("id", 0)) == int(baseline[index].id)
		if not item.is_empty(): valid = valid and int(item.get("stack_qty", 0)) == int(baseline[index].quantity) and int(item.get("version", 0)) == int(baseline[index].version)
		positions.append({"index": index, "id": int(item.get("id", 0)), "filtered_out": bool(cell.get("filtered_out")), "position": [cell.position.x,cell.position.y]})
	if not check(valid, label + ": all100 real cell controls preserve canonical index and physical contents"): return false
	if not check(not bool(warehouse.get("_modal_overlay").visible), label + ": no unrelated recipe modal opened"): return false
	stages.append({"stage": label, "filter": warehouse.get("_current_filter"), "cells": positions})
	return true

func _finish() -> void:
	if finished: return
	finished = true
	if process_frame.is_connected(_sample_requests): process_frame.disconnect(_sample_requests)
	var inventory_writes: Array = []
	for row: Dictionary in requests.values():
		if row.method != "GET" and (row.path.begins_with("/inventory") or row.path.begins_with("/equipment") or row.path.begins_with("/craft")): inventory_writes.append(row)
	check(inventory_writes.is_empty(), "observed requests include zero inventory/equipment/crafting mutations")
	var passed := true
	for row: Dictionary in checks: passed = passed and bool(row.passed)
	var result := {"passed": passed, "environment": "ordinary source Main/Login/Hero/Hub/Warehouse on owned loopback API52813", "input": "scripted Godot control signals and read-only state inspection; no native pointer", "user_id": int(account.get("user_id", 0)), "baseline": baseline, "checks": checks, "stages": stages, "requests": requests.values(), "inventory_mutation_requests": inventory_writes, "shutdown": "normal UIManager.request_quit; inspect log for drain counters, process exit and leaked classes"}
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		if file != null: file.store_string(JSON.stringify(result, "\t")); file.close()
	print("[LiveWarehouseReadonly] passed=%s checks=%d stages=%d" % [str(passed),checks.size(),stages.size()])
	ui.request_quit.call_deferred()
