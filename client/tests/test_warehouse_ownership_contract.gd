extends SceneTree

## Headless source contract for the canonical Warehouse client boundary.

func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var failures: Array[String] = []
	var source := FileAccess.get_file_as_string("res://scenes/warehouse/WarehouseScene.gd")
	var routes := FileAccess.get_file_as_string("res://core/ApiRoutes.gd")
	if source.find("const GRID_SLOT_COUNT := 100") < 0:
		failures.append("Warehouse does not declare the server 100-cell grid")
	if source.find("ApiRoutes.INVENTORY_GRID") < 0 or source.find("ApiRoutes.INVENTORY_MOVE") < 0:
		failures.append("Warehouse does not use canonical inventory routes")
	if source.find('"item_instance_id"') < 0 or source.find('"expected_version"') < 0:
		failures.append("Warehouse drag/equip payload omits item id or expected version")
	if source.find('ApiRoutes.EQUIPMENT_UNEQUIP') < 0 or source.find('"item_instance_id": item_instance_id') < 0:
		failures.append("Warehouse unequip does not use canonical item identity")
	if source.find('"inputs": inputs') < 0 or source.find('func _canonical_craft_inputs') < 0:
		failures.append("Warehouse craft flow does not send canonical physical inputs")
	if source.find('ApiRoutes.INVENTORY_OWNERSHIP') < 0:
		failures.append("Warehouse does not refresh ownership version before unequip")
	if source.find("await _refresh_all()") < 0:
		failures.append("Warehouse conflict path does not refresh authoritative state")
	if source.find("\n\t_append_resource_entries_to_empty_slots()") >= 0:
		failures.append("Warehouse still renders resource balances as duplicate item cards")
	if routes.find("INVENTORY_GRID") < 0 or routes.find("INVENTORY_MOVE") < 0 or routes.find("INVENTORY_OWNERSHIP") < 0:
		failures.append("canonical inventory routes are missing")
	if failures.is_empty():
		print("[WarehouseOwnershipContract] PASS canonical grid/item-version boundary")
		quit(0)
		return
	for failure: String in failures:
		push_error("[WarehouseOwnershipContract] " + failure)
	quit(1)
