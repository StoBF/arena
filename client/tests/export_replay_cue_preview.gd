extends SceneTree
## Export the actual original cached cue PCM for listening; no game outcome.
func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	var output := OS.get_environment("REPLAY_CUE_PREVIEW")
	if output.is_empty():
		quit(2)
		return
	var source = load("res://scripts/combat_replay/ReplayCombatAudio.gd")
	var audio: Node = source.new()
	root.add_child(audio)
	audio.configure()
	var pcm := PackedByteArray()
	var silence := PackedByteArray()
	silence.resize(4410)
	var notes: Array[Dictionary] = []
	for kind: String in ["miss", "dodge", "hit", "block", "perfect_block", "knockdown", "warning", "finish"]:
		var clip: AudioStreamWAV = source._clips[kind]
		notes.append({"kind":kind,"start_seconds":float(pcm.size())/44100.0,"duration":clip.get_length()})
		pcm.append_array(clip.data)
		pcm.append_array(silence)
	var preview := AudioStreamWAV.new()
	preview.mix_rate = 22050
	preview.format = AudioStreamWAV.FORMAT_16_BITS
	preview.data = pcm
	var error := preview.save_to_wav(output + ".wav")
	var file := FileAccess.open(output + ".json", FileAccess.WRITE)
	file.store_string(JSON.stringify({"scope":"Original production cue preview, not a recorded battle mix","cues":notes,"pcm_bytes":pcm.size(),"save_error":error},"  "))
	file.close()
	audio.queue_free()
	await process_frame
	print("REPLAY_CUE_PREVIEW ", error, " bytes=",pcm.size())
	quit(0 if error == OK else 1)
