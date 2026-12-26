"""Version-gated, deterministic swept disc collision for authored arenas.

All coordinates and radii are centimetres. Closed obstacle geometry is expanded
by the actor radius; boundaries are inset by it. Squared distances use exact
rational arithmetic, including diagonal segment edges and circular obstacles.
"""
from fractions import Fraction

from app.services.combat_v2.qualified_geometry import point_segment_distance_sq
from app.services.combat_v2.qualified_spatial import contains, segment_intersects
from app.services.combat_v2.arena.obstacle_runtime import _segments_intersect

ARENAS = frozenset({"signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"})


def active(arena):
    return arena is not None and arena.arena_definition.arena_id in ARENAS


def _segment_distance_sq(a, b, c, d):
    if _segments_intersect(a, b, c, d):
        return Fraction(0)
    return min(point_segment_distance_sq(*a, c, d), point_segment_distance_sq(*b, c, d),
               point_segment_distance_sq(*c, a, b), point_segment_distance_sq(*d, a, b))


def _hit(a, b, shape, radius):
    # Bounding-box rejection is exact as a broad phase; the narrow phase below
    # still uses Euclidean swept-disc geometry (not an inflated square).
    min_x, max_x, min_z, max_z = shape.bounding_box()
    if (max(a[0], b[0]) < min_x - radius or min(a[0], b[0]) > max_x + radius or
            max(a[1], b[1]) < min_z - radius or min(a[1], b[1]) > max_z + radius):
        return False
    if segment_intersects(a, b, shape):
        return True
    if shape.shape == "circle":
        return point_segment_distance_sq(shape.center_x, shape.center_z, a, b) <= (shape.radius + radius) ** 2
    if shape.shape == "segment":
        c, d = (shape.x1, shape.z1), (shape.x2, shape.z2)
        r = Fraction(shape.thickness_cm or 0, 2) + radius
        return _segment_distance_sq(a, b, c, d) <= r * r
    if shape.shape == "rect":
        vertices = [(shape.min_x, shape.min_z), (shape.max_x, shape.min_z),
                    (shape.max_x, shape.max_z), (shape.min_x, shape.max_z)]
    elif shape.shape == "polygon":
        vertices = shape.points or []
    else:
        raise ValueError(f"Unsupported obstacle shape {shape.shape!r}")
    return any(_segment_distance_sq(a, b, tuple(vertices[i - 1]), tuple(v)) <= radius ** 2
               for i, v in enumerate(vertices))


def blocked(arena, start, end, radius_cm):
    radius = int(radius_cm)
    if radius < 0:
        raise ValueError("Negative actor radius")
    from app.services.combat_v2.arena.terrain_runtime import normalize_point
    a = normalize_point(start)
    b = normalize_point(end)
    bounds = arena.get_bounds()
    for x, z in (a, b):
        if not (bounds.min_x + radius <= x <= bounds.max_x - radius and
                bounds.min_z + radius <= z <= bounds.max_z - radius):
            return "arena_bounds"
    for shape in sorted(arena.arena_definition.obstacles, key=lambda item: item.id):
        if "blocking" in shape.tags and _hit(a, b, shape, radius):
            return shape.id
    return None


def legalize(arena, start, end, radius_cm):
    """Return the furthest integral point on the intended ray with a safe sweep.

    Test every centimetre step from the same origin, so no tunnelling can occur;
    each candidate still gets a complete segment/footprint check. A valid origin
    is required: silently relocating an already invalid actor is not safe.
    """
    invalid_origin = blocked(arena, start, start, radius_cm)
    if invalid_origin:
        # Preserve the authoritative position; never teleport or crash a live
        # tick trying to legalize an already invalid starting footprint.
        return int(start["x"]), int(start["z"]), "invalid_origin:" + invalid_origin
    reason = blocked(arena, start, end, radius_cm)
    if reason is None:
        return int(end["x"]), int(end["z"]), None
    ax, az, bx, bz = int(start["x"]), int(start["z"]), int(end["x"]), int(end["z"])
    dx, dz = bx - ax, bz - az
    count = max(abs(dx), abs(dz), 1)
    if count > 100000:
        raise ValueError("Movement exceeds supported 100000 cm domain")
    last = (ax, az)
    for i in range(1, count + 1):
        candidate = (round(Fraction(ax * count + dx * i, count)),
                     round(Fraction(az * count + dz * i, count)))
        if blocked(arena, start, {"x": candidate[0], "z": candidate[1]}, radius_cm):
            break
        last = candidate
    return last[0], last[1], reason


def _sweeps_overlap(a, b, c, d, radius):
    # Cheap exact broad-phase rejection before rational segment distance.
    if (max(a[0],b[0])+radius <= min(c[0],d[0]) or
        max(c[0],d[0])+radius <= min(a[0],b[0]) or
        max(a[1],b[1])+radius <= min(c[1],d[1]) or
        max(c[1],d[1])+radius <= min(a[1],b[1])):
        return False
    return _segment_distance_sq(a,b,c,d) < radius ** 2


def blocked_by_actors(context, start, end, radius_cm, actor_id):
    """Living actors are static during this sequential authoritative step.

    Strict overlap is forbidden; exact touching is allowed. Stable sorted IDs
    make occupation decisions independent of dictionary insertion order.
    """
    if not actor_id:
        return None
    a = (int(start["x"]), int(start["z"]))
    b = (int(end["x"]), int(end["z"]))
    for identifier in sorted(context.combatants_by_id):
        if identifier == actor_id:
            continue
        other = context.combatants_by_id[identifier]
        if other.hp <= 0:
            continue
        radius = int(radius_cm) + int(other.snapshot.occupancy_radius_cm)
        ox, oz = int(other.position_x_cm), int(other.position_z_cm)
        jump = getattr(other, "active_traversal", None)
        if jump is not None:
            # Reserve the exact rounded future polyline; at very low speed it
            # can deviate materially from the straight line to the landing.
            from app.services.combat_v2.traversal_runtime import remaining_segments
            if any(_sweeps_overlap(a, b, c, d, radius)
                   for c, d in remaining_segments((ox, oz), jump)):
                return "traversal_reserved"
        sx, sz = a[0] - ox, a[1] - oz
        dx, dz = b[0] - a[0], b[1] - a[1]
        start_sq = sx * sx + sz * sz
        if start_sq < radius ** 2:
            # If an old/imported start overlaps, permit only monotonically
            # separating motion, without fabricating a relocation. Tangential
            # or stationary motion does not count as progress.
            end_sq = (sx + dx) ** 2 + (sz + dz) ** 2
            if sx * dx + sz * dz >= 0 and end_sq > start_sq:
                continue
            return "combatant_occupied"
        if point_segment_distance_sq(ox, oz, a, b) < radius ** 2:
            return "combatant_occupied"
    return None


def legalize_with_actors(context, start, end, radius_cm, actor_id):
    x, z, reason = legalize(context.arena_runtime, start, end, radius_cm)
    to = {"x": x, "z": z}
    occupied = blocked_by_actors(context, start, to, radius_cm, actor_id)
    if occupied is None:
        return x, z, reason
    ax, az = int(start["x"]), int(start["z"])
    dx, dz = x - ax, z - az
    count = max(abs(dx), abs(dz), 1)
    last = (ax, az)
    for i in range(1, count + 1):
        candidate = (round(Fraction(ax * count + dx * i, count)),
                     round(Fraction(az * count + dz * i, count)))
        if blocked_by_actors(context, start, {"x": candidate[0], "z": candidate[1]}, radius_cm, actor_id):
            break
        last = candidate
    return last[0], last[1], occupied


def validate_spawn_footprints(arena, participants):
    """Reject unsafe authored-map inputs before any battle event is emitted."""
    if not active(arena):
        return
    accepted = []
    for participant in participants:
        radius = int(participant.occupancy_radius_cm)
        if radius <= 0:
            raise ValueError("Authored arena requires a positive actor footprint")
        point = {"x": int(participant.spawn_x_cm), "z": int(participant.spawn_z_cm)}
        why = blocked(arena, point, point, radius)
        if why:
            raise ValueError(f"Invalid authored arena spawn footprint: {why}")
        for other, other_radius in accepted:
            dx, dz = point["x"] - other["x"], point["z"] - other["z"]
            if dx * dx + dz * dz < (radius + other_radius) ** 2:
                raise ValueError("Overlapping authored arena spawn footprints")
        accepted.append((point, radius))
