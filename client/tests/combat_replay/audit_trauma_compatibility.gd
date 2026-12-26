extends SceneTree

## Read-only audit of the real replay admission gate, separate from applier tests.
func _initialize() -> void:
	var directory := OS.get_environment("ARENA_AUDIT_REPLAY_DIR")
	var compatibility = load("res://scripts/combat_replay/ReplayCompatibility.gd").new()
	var rows: Array = []
	for name in DirAccess.get_files_at(directory):
		if not name.ends_with(".json"):
			continue
		var data = JSON.parse_string(FileAccess.get_file_as_string(directory.path_join(name)))
		var events: Array = data.get("events", [])
		var result: Dictionary = compatibility.validate_events(events)
		var trauma_rejections: Array = []
		for event in events:
			if str(event.get("event_type")) not in ["TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"]:
				continue
			var check: Dictionary = compatibility.validate_event(event)
			if not check.get("ok", false):
				trauma_rejections.append({"seq": event.get("seq"), "tick": event.get("tick"), "event_type": event.get("event_type"), "critical": event.get("payload", {}).get("critical"), "code": check.get("code")})
		rows.append({"replay": name, "gate_ok": result.get("ok"), "gate_code": result.get("code"), "trauma_rejections": trauma_rejections})
	var output := FileAccess.open(OS.get_environment("ARENA_AUDIT_COMPATIBILITY_OUTPUT"), FileAccess.WRITE)
	output.store_string(JSON.stringify(rows, "  "))
	output.close()
	print("[TraumaAdmissionAudit] completed ", rows.size(), " replay gate evaluations; see JSON for accepted/rejected outcomes")
	quit(0)
