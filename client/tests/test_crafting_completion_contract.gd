extends SceneTree

## Runtime queue readiness behavior. Durable command recovery, exact retry keys,
## late account-switch responses and refreshed output identity are exercised by
## test_warehouse_equipment.gd. Do not duplicate those checks using source text:
## the implementation uses durable UUIDs and localized labels, not old literals.

func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var failures: Array[String] = []
	# Load after project autoloads are registered; a SceneTree preload occurs
	# before identifiers such as UIManager exist in dependent scene scripts.
	var warehouse: Control = load("res://scenes/warehouse/WarehouseScene.gd").new()
	var now := int(Time.get_unix_time_from_system())
	var cases: Array[Dictionary] = [
		{"id": 1, "status": "IN_PROGRESS", "ready_at": Time.get_datetime_string_from_unix_time(now + 3600), "expected_disabled": true},
		{"id": 2, "status": "IN_PROGRESS", "ready_at": Time.get_datetime_string_from_unix_time(now - 3600), "expected_disabled": false},
		{"id": 3, "status": "PENDING", "expected_disabled": true},
		{"id": 4, "status": "IN_PROGRESS", "ready_at": "invalid", "expected_disabled": true},
	]
	for entry: Dictionary in cases:
		var panel: Control = warehouse._queue_entry_node(entry)
		var finish: Button = panel.find_child("FinishCraftButton_%d" % int(entry.id), true, false)
		if finish == null or finish.disabled != bool(entry.expected_disabled):
			failures.append("Craft #%d finish availability differs from server readiness" % int(entry.id))
		panel.free()
	warehouse.free()
	if failures.is_empty():
		print("[CraftingCompletionContract] PASS runtime queue readiness: future/past/missing/invalid server deadline; durable recovery is covered by WarehouseEquipment")
		quit(0)
		return
	for failure: String in failures:
		push_error("[CraftingCompletionContract] " + failure)
	quit(1)
