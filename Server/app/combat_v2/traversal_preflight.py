"""Preflight geometry for authored jump links; no runtime activation implied.

The 2D server does not model ceilings. A link only passes if the entire swept
footprint clears non-jump blockers and the declared parabolic arc clears the
jumped rectangle for its entire conservative expanded-box intersection.
"""
from fractions import Fraction
from app.services.combat_v2.footprint_navigation import _hit, blocked


def _tag_value(tags, prefix):
    values = [t[len(prefix):] for t in tags if t.startswith(prefix)]
    if len(values) != 1:
        raise ValueError(f"Expected exactly one {prefix} tag")
    return values[0]


def _interval(a, b, bounds):
    low, high = Fraction(0), Fraction(1)
    for start, end, minimum, maximum in zip(a, b, (bounds[0], bounds[2]), (bounds[1], bounds[3])):
        delta = end - start
        if delta == 0:
            if not minimum <= start <= maximum:
                return None
            continue
        x, y = Fraction(minimum - start, delta), Fraction(maximum - start, delta)
        low, high = max(low, min(x, y)), min(high, max(x, y))
        if low > high:
            return None
    return low, high


def validate_link_geometry(arena, link, radius_cm, *, reverse=False):
    """Return None when geometry is safe, otherwise a stable rejection reason.

    This helper is static preflight only: stamina, dynamic occupancy, duration,
    interruptions, replay and action eligibility require runtime integration.
    """
    tags = set(link.tags)
    if link.shape != "segment" or not {"barrier.jumpable", "link.bidirectional"} <= tags:
        return "unsupported_link"
    try:
        obstacle_id = _tag_value(tags, "obstacle.")
        height = int(_tag_value(tags, "jump.height_cm."))
        arc = int(_tag_value(tags, "jump.arc_height_cm."))
    except (TypeError, ValueError):
        return "invalid_link_metadata"
    if height < 0 or arc <= height or int(radius_cm) < 0:
        return "invalid_link_metadata"
    obstacles = {o.id: o for o in arena.arena_definition.obstacles if "blocking" in o.tags}
    obstacle = obstacles.get(obstacle_id)
    if obstacle is None or obstacle.shape != "rect":
        return "unsupported_obstacle"
    p1, p2 = (int(link.x1), int(link.z1)), (int(link.x2), int(link.z2))
    a, b = (p2, p1) if reverse else (p1, p2)
    start, end = {"x": a[0], "z": a[1]}, {"x": b[0], "z": b[1]}
    if blocked(arena, start, start, radius_cm):
        return "invalid_entry"
    if blocked(arena, end, end, radius_cm):
        return "invalid_landing"
    for identifier, other in sorted(obstacles.items()):
        if identifier != obstacle_id and _hit(a, b, other, radius_cm):
            return "other_blocker:" + identifier
    bounds = obstacle.bounding_box()
    expanded = (bounds[0] - radius_cm, bounds[1] + radius_cm,
                bounds[2] - radius_cm, bounds[3] + radius_cm)
    interval = _interval(a, b, expanded)
    if interval is None:
        return "misses_obstacle"
    # Height is concave, so its minimum on a closed interval is at an endpoint.
    if any(4 * arc * t * (1 - t) < height for t in interval):
        return "insufficient_arc_clearance"
    return None
