@tool
extends RefCounted


static func base_shape(marker: Node3D, root: Node, marker_id: String, shape: String, tags: Array[String], metadata: Dictionary) -> Dictionary:
	var data: Dictionary = {
		"id": marker_id.strip_edges(),
		"shape": shape,
		"tags": _clean_tags(tags),
		"metadata": metadata.duplicate(true),
	}
	match shape:
		"rect":
			var center: Vector2i = root.call("world_to_server_vector2i", marker.global_position) as Vector2i
			var size_cm: Vector2i = marker.get("size_cm") as Vector2i
			var half_x: int = max(1, int(round(float(size_cm.x) * 0.5)))
			var half_z: int = max(1, int(round(float(size_cm.y) * 0.5)))
			data["min_x"] = center.x - half_x
			data["max_x"] = center.x + half_x
			data["min_z"] = center.y - half_z
			data["max_z"] = center.y + half_z
		"circle":
			var center_circle: Vector2i = root.call("world_to_server_vector2i", marker.global_position) as Vector2i
			data["center_x"] = center_circle.x
			data["center_z"] = center_circle.y
			data["radius"] = max(1, int(marker.get("radius_cm")))
		"polygon":
			var points: Array = marker.get("polygon_points_cm") as Array
			var serialized: Array = []
			for raw_point: Variant in points:
				var point: Vector2i = raw_point as Vector2i
				serialized.append([point.x, point.y])
			data["points"] = serialized
		"segment":
			var center_segment: Vector2i = root.call("world_to_server_vector2i", marker.global_position) as Vector2i
			var length_cm: int = max(1, int((marker.get("size_cm") as Vector2i).x))
			var angle: float = marker.global_rotation.y
			var dx: int = int(round(cos(angle) * float(length_cm) * 0.5))
			var dz: int = int(round(-sin(angle) * float(length_cm) * 0.5))
			data["x1"] = center_segment.x - dx
			data["z1"] = center_segment.y - dz
			data["x2"] = center_segment.x + dx
			data["z2"] = center_segment.y + dz
			data["thickness_cm"] = max(1, int(marker.get("thickness_cm")))
	return data


static func _clean_tags(tags: Array[String]) -> Array[String]:
	var seen: Dictionary = {}
	var output: Array[String] = []
	for tag: String in tags:
		var cleaned: String = tag.strip_edges()
		if cleaned == "" or seen.has(cleaned):
			continue
		seen[cleaned] = true
		output.append(cleaned)
	return output
