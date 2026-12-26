extends RefCounted
class_name ReplayPresentationGeometry

## Shared, deterministic presentation math.  These helpers never feed server
## coordinates back into simulation; they only derive visual transforms.

const DEFAULT_CANONICAL_HEIGHT_M := 1.80
const DEFAULT_FOV_DEG := 42.0
const DEFAULT_ASPECT := 16.0 / 9.0
const DEFAULT_MARGIN := 1.18
const DEFAULT_MIN_DISTANCE := 1.5
const DEFAULT_MAX_DISTANCE := 48.0
const DEFAULT_GROUND_Y := 0.0


static func server_facing_to_world_direction(facing_deg: float) -> Vector3:
	var radians: float = deg_to_rad(facing_deg)
	return Vector3(cos(radians), 0.0, sin(radians)).normalized()


static func normalize_scale_for_height(raw_height_m: float, canonical_height_m: float = DEFAULT_CANONICAL_HEIGHT_M, minimum: float = 0.25, maximum: float = 4.0) -> Dictionary:
	var raw: float = float(raw_height_m)
	var canonical: float = maxf(0.01, float(canonical_height_m))
	if not is_finite(raw) or raw <= 0.0001:
		return {"ok": false, "scale": 1.0, "reason": "MALFORMED_MODEL_BOUNDS"}
	var scale: float = clampf(canonical / raw, minimum, maximum)
	return {"ok": true, "scale": scale, "reason": "OK"}


static func ground_alignment_offset(min_y_m: float, ground_y_m: float = DEFAULT_GROUND_Y) -> float:
	if not is_finite(min_y_m) or not is_finite(ground_y_m):
		return 0.0
	return ground_y_m - min_y_m


static func union_bounds(bounds: Array) -> AABB:
	var result := AABB()
	var has_bounds := false
	for raw: Variant in bounds:
		if not (raw is AABB):
			continue
		var candidate: AABB = raw
		if candidate.size.x <= 0.0001 or candidate.size.y <= 0.0001 or candidate.size.z <= 0.0001:
			continue
		if not has_bounds:
			result = candidate
			has_bounds = true
		else:
			result = result.merge(candidate)
	if not has_bounds:
		return AABB(Vector3(-0.5, 0.0, -0.5), Vector3.ONE)
	return result


static func calculate_camera_frame(
	bounds: Array,
	fov_deg: float = DEFAULT_FOV_DEG,
	aspect: float = DEFAULT_ASPECT,
	margin: float = DEFAULT_MARGIN,
	min_distance: float = DEFAULT_MIN_DISTANCE,
	max_distance: float = DEFAULT_MAX_DISTANCE,
	ground_y: float = DEFAULT_GROUND_Y,
) -> Dictionary:
	var merged := union_bounds(bounds)
	var safe_fov: float = clampf(float(fov_deg), 10.0, 110.0)
	var safe_aspect: float = maxf(0.2, float(aspect))
	var safe_margin: float = maxf(1.0, float(margin))
	var vertical_fov: float = deg_to_rad(safe_fov)
	var horizontal_fov: float = 2.0 * atan(tan(vertical_fov * 0.5) * safe_aspect)
	var vertical_extent: float = maxf(0.5, merged.size.y * 0.5)
	var horizontal_extent: float = maxf(0.5, merged.size.x * 0.5)
	var depth_extent: float = maxf(0.5, merged.size.z * 0.5)
	var vertical_distance: float = vertical_extent / maxf(0.01, tan(vertical_fov * 0.5))
	var horizontal_distance: float = horizontal_extent / maxf(0.01, tan(horizontal_fov * 0.5))
	var distance: float = maxf(maxf(vertical_distance, horizontal_distance), depth_extent * 1.35) * safe_margin
	distance = clampf(distance, maxf(0.25, min_distance), maxf(max_distance, min_distance + 0.25))
	var center: Vector3 = merged.position + (merged.size * 0.5)
	center.y = max(ground_y, merged.position.y + merged.size.y * 0.52)
	var radius: float = maxf(0.5, merged.size.length() * 0.5)
	var near_plane: float = maxf(0.05, distance - radius * 1.8)
	var far_plane: float = maxf(near_plane + 1.0, distance + radius * 2.4)
	return {
		"ok": true,
		"target": center,
		"distance": distance,
		"near": near_plane,
		"far": far_plane,
		"bounds": merged,
		"fov_deg": safe_fov,
		"aspect": safe_aspect,
		"ground_y": ground_y,
	}


static func is_valid_camera_frame(frame: Dictionary) -> bool:
	if not bool(frame.get("ok", false)):
		return false
	var target: Variant = frame.get("target")
	if not (target is Vector3):
		return false
	var target_vec: Vector3 = target
	return (
		is_finite(target_vec.x) and is_finite(target_vec.y) and is_finite(target_vec.z)
		and is_finite(float(frame.get("distance", NAN)))
		and is_finite(float(frame.get("near", NAN)))
		and is_finite(float(frame.get("far", NAN)))
		and float(frame.get("distance", 0.0)) > 0.0
		and float(frame.get("far", 0.0)) > float(frame.get("near", 0.0))
	)
