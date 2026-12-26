extends RefCounted

## Deterministic screen-space label placement used by Replay.  The returned
## rectangles are also consumed by headless contract tests, so overlap policy
## is independent of viewport frame timing.

const DEFAULT_OFFSETS := [
	Vector2(0, -34), Vector2(0, 34), Vector2(-76, -8), Vector2(76, -8),
	Vector2(-76, 34), Vector2(76, 34), Vector2(-170, 0), Vector2(170, 0),
]


func layout(entries: Array, viewport: Rect2, previous: Dictionary = {}) -> Dictionary:
	var ordered: Array[Dictionary] = []
	for raw: Variant in entries:
		if raw is Dictionary:
			ordered.append((raw as Dictionary).duplicate(true))
	ordered.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var pa := int(a.get("priority", 0))
		var pb := int(b.get("priority", 0))
		if pa != pb:
			return pa > pb
		var da := float(a.get("depth", 0.0))
		var db := float(b.get("depth", 0.0))
		if not is_equal_approx(da, db):
			return da < db
		return str(a.get("id", "")) < str(b.get("id", ""))
	)

	var placed: Dictionary = {}
	var occupied: Array[Rect2] = []
	var hidden: Array[String] = []
	var overlap_count := 0
	for entry: Dictionary in ordered:
		var id := str(entry.get("id", ""))
		if id == "":
			continue
		var anchor: Vector2 = entry.get("anchor", Vector2.ZERO)
		var size: Vector2 = entry.get("size", Vector2(112, 24))
		var base := anchor - (size * 0.5)
		var offsets: Array = entry.get("offsets", DEFAULT_OFFSETS)
		var chosen := Rect2()
		var found := false
		for raw_offset: Variant in offsets:
			var offset: Vector2 = raw_offset if raw_offset is Vector2 else Vector2.ZERO
			var candidate := Rect2(base + offset, size)
			candidate.position.x = clamp(candidate.position.x, viewport.position.x, viewport.end.x - candidate.size.x)
			candidate.position.y = clamp(candidate.position.y, viewport.position.y, viewport.end.y - candidate.size.y)
			var conflicts := false
			for existing: Rect2 in occupied:
				if candidate.intersects(existing.grow(2.0)):
					conflicts = true
					break
			if not conflicts:
				chosen = candidate
				found = true
				break
		if not found:
			# Lower-priority labels are hidden instead of stacking over a combatant.
			hidden.append(id)
			overlap_count += 1
			continue
		placed[id] = {"rect": chosen, "offset": chosen.position - base, "priority": int(entry.get("priority", 0))}
		occupied.append(chosen)
	return {
		"placements": placed,
		"hidden_ids": hidden,
		"overlap_count": overlap_count,
		"visible_count": placed.size(),
		"entry_count": ordered.size(),
		"viewport": viewport,
	}
