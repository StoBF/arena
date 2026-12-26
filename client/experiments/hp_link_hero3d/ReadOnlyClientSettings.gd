extends Node
## Offline presentation preferences only. No user settings or persistence access.
signal settings_changed(settings: Dictionary)

func reduced_motion_enabled() -> bool:
	return false
