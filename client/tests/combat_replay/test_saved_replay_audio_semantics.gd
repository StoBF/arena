extends SceneTree
## Uses the unmodified saved duel/5v5/raid rows, including their real order and
## defender-actor PARRY envelope. This is semantic dispatch, not audibility QA.
const Audio := preload("res://scripts/combat_replay/ReplayCombatAudio.gd")
class Settings extends Node:
	signal settings_changed(snapshot: Dictionary)
	func combat_sounds_enabled() -> bool: return true
	func combat_sounds_volume() -> float: return 0.65
var failures: Array[String] = []
var checks := 0

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures.append(label)
		push_error(label)

func _run() -> void:
	var directory := OS.get_environment("ARENA_SAVED_REPLAY_DIR")
	if directory.is_empty():
		quit(2)
		return
	var settings := Settings.new()
	root.add_child(settings)
	var audio := Audio.new()
	root.add_child(audio)
	audio.configure(null,settings)
	var cases: Array[Dictionary] = []
	var alias_count := 0
	for name in ["duel","five","raid"]:
		var source_path := directory.path_join(name+"-replay.json")
		var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(source_path))
		for defense: Dictionary in raw.events:
			if defense.event_type == "COUNTER_DAMAGE":
				alias_count += 1
				check(Audio._sound_kind(defense).is_empty(),name+" diagnostic counter alias silent seq%d" % int(defense.seq))
			if defense.event_type not in ["BLOCK","PERFECT_BLOCK","PARRY"]:
				continue
			var expected := "perfect_block" if defense.event_type == "PERFECT_BLOCK" else "block"
			var key := Audio._event_key(defense,expected)
			var rows: Array[Dictionary] = []
			for row: Dictionary in raw.events:
				if row.event_type not in ["BLOCK","PERFECT_BLOCK","PARRY","DAMAGE"]:
					continue
				var kind := Audio._sound_kind(row)
				if not kind.is_empty() and Audio._event_key(row,kind) == key:
					rows.append(row)
			check(not rows.is_empty() and rows[0].seq == defense.seq,name+" authoritative defense precedes chip damage seq%d" % int(defense.seq))
			audio.suspend(true)
			var before: Dictionary = audio.get_diagnostics()
			audio.begin_forward_frame(float(defense.time_ms),1.0)
			var evidence_rows: Array[Dictionary] = []
			for row: Dictionary in rows:
				audio.consume_event(row)
				var payload: Dictionary = row.payload
				evidence_rows.append({"seq":row.seq,"type":row.event_type,"actor":row.get("actor_combatant_id"),
					"source":payload.get("source_id",row.get("actor_combatant_id")),"target":payload.get("target_id"),
					"tick":row.tick,"active_tick":payload.get("active_tick"),"outcome":payload.get("outcome"),
					"amount":payload.get("amount"),"key":Audio._event_key(row,Audio._sound_kind(row))})
				if row.event_type == "DAMAGE":
					check(row.payload.get("outcome") in ["block","perfect_block"],name+" chip damage retains authoritative blocked outcome")
			var after: Dictionary = audio.get_diagnostics()
			check(int(after.played)-int(before.played) == 1,name+" one actual defense contact produces exactly one cue seq%d" % int(defense.seq))
			check(int(after.kinds.get(expected,0))-int(before.kinds.get(expected,0)) == 1,name+" emits its defense kind seq%d" % int(defense.seq))
			check(int(after.kinds.get("hit",0)) == int(before.kinds.get("hit",0)),name+" blocked contact never emits hit seq%d" % int(defense.seq))
			cases.append({"recording":name,"source":source_path,"defense_seq":defense.seq,"expected":expected,"rows":evidence_rows,
				"emitted":int(after.played)-int(before.played),"false_hit":int(after.kinds.get("hit",0))-int(before.kinds.get("hit",0))})
	check(cases.size() == 13,"all 13 actual block/perfect/parry contacts examined")
	# This semantic fixture ends immediately after its last 160ms cue. Let that
	# cue finish naturally before ending the headless AudioServer process. Close
	# while a voice is active belongs to the separate lifecycle regression.
	var finish_deadline := Time.get_ticks_msec()+1500
	while int(audio.get_diagnostics().active_voices) > 0 and Time.get_ticks_msec() < finish_deadline:
		await process_frame
	check(int(audio.get_diagnostics().active_voices) == 0,"last actual cue finished before semantic fixture shutdown")
	var result := {"checks":checks,"failures":failures,"cases":cases,"diagnostic_counter_aliases":alias_count,
		"method":"Actual unchanged saved rows, production ReplayCombatAudio.consume_event in original order; no invented/reordered rows"}
	var output := FileAccess.open(directory.path_join("saved-replay-audio-semantics.json"),FileAccess.WRITE)
	output.store_string(JSON.stringify(result,"  "))
	output.close()
	print("SAVED_REPLAY_AUDIO_SEMANTICS checks=%d failures=%s contacts=%d aliases=%d" % [checks,failures,cases.size(),alias_count])
	audio.free()
	settings.free()
	await process_frame
	await process_frame
	quit(0 if failures.is_empty() else 1)
