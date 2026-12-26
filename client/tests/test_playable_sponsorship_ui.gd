extends SceneTree
const Config := preload("res://autoload/ServerConfig.gd")
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
const Formatter := preload("res://scripts/combat_replay/CombatLogFormatter.gd")
var checks := 0
var failures := 0

func _initialize() -> void:
	_run.call_deferred()

func _check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(message)

func _run() -> void:
	var previous := OS.get_environment("ARENA_DEMO_CONFIG")
	var dev_hash := FileAccess.get_sha256("res://config/dev.json")
	var path := "user://demo-test-config.json"
	var file := FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify({"profile": "custom", "ip": "127.0.0.1", "http_port": 8766, "ws_port": 8766, "use_https": false}))
	file.close()
	OS.set_environment("ARENA_DEMO_CONFIG", ProjectSettings.globalize_path(path))
	var config := Config.new()
	config.load_config()
	_check(config.base_url() == "http://127.0.0.1:8766", "explicit demo endpoint")
	_check(config.snapshot().demo_override and config.snapshot().demo_config_error.is_empty(), "explicit demo accepted")
	file = FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify({"profile": "custom", "ip": "external.example", "http_port": 8766, "ws_port": 8766, "use_https": false}))
	file.close()
	config.load_config()
	_check(config.base_url() == "http://127.0.0.1:1", "invalid demo fails closed to disabled loopback")
	_check(not config.snapshot().demo_config_error.is_empty(), "invalid demo gives actionable error")
	OS.set_environment("ARENA_DEMO_CONFIG", ProjectSettings.globalize_path("user://missing-demo.json"))
	config.load_config()
	_check(config.ws_base_url() == "ws://127.0.0.1:1", "missing demo cannot fall back to saved LAN config")
	_check(FileAccess.get_sha256("res://config/dev.json") == dev_hash, "demo never rewrites existing server config")
	OS.set_environment("ARENA_DEMO_CONFIG", previous)
	config.free()
	# Main-loop scripts load before autoload symbols are installed. Load the
	# Control after startup, just as production UIManager does for packed scenes.
	var sponsor: Variant = load("res://scripts/ui/experience/SponsorPlacement.gd").new()
	sponsor.visible = false
	sponsor.configure("match", "replay_overlay", "42")
	root.add_child(sponsor)
	await process_frame
	_check(sponsor._payload.is_empty() and sponsor._nonce.is_empty(), "offline ad has no approved identity or nonce")
	_check(not sponsor._inspect.visible and not sponsor._image.visible, "offline fallback has no outgoing link or creative")
	var count: int = sponsor.get_child_count()
	for url: String in ["https://third-party.example/creative.png", "/sponsorship/assets/../private.png", "/sponsorship/assets/a.png?remote=1"]:
		await sponsor._load_image({"asset_url": url, "width": 10, "height": 10}, sponsor._generation)
		_check(sponsor.get_child_count() == count, "untrusted image URL never starts an HTTP request")
	await sponsor._load_image({"asset_url": "/sponsorship/assets/a.png", "width": 1025, "height": 10}, sponsor._generation)
	_check(sponsor.get_child_count() == count, "oversized creative never starts an HTTP request")
	var language := Words.Language.current_locale()
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		_check(Words.text("Battle replay") != "", "replay title localized " + locale)
		var message := Formatter.new().format_event({"event_type": "DAMAGE", "actor_combatant_id": "a", "target_ids": ["b"], "payload": {"amount": 7}}, {"a": {"display_name": "Alpha"}, "b": {"display_name": "Beta"}})
		_check("Alpha" in message and "Beta" in message and "7" in message and not "Unknown" in message, "canonical target_ids and observed damage preserved " + locale)
	Words.Language.set_locale(language)
	sponsor.queue_free()
	await process_frame
	print("[PlayableSponsorshipUI] checks=%d failures=%d" % [checks, failures])
	quit(1 if failures else 0)
