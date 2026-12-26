"""Exact shape membership and movement sampling; unchanged geometry semantics."""
from collections.abc import Mapping
from fractions import Fraction as F
from app.services.combat_v2.qualified_geometry import point, coordinate, point_segment_distance_sq, interpolate
from app.services.combat_v2.precision_numeric import PrecisionError


def normalize(value):
    if isinstance(value,Mapping):
        return point(value.get('x',value.get('x_cm',value.get('position_x_cm'))),value.get('z',value.get('z_cm',value.get('position_z_cm'))))
    if isinstance(value,(tuple,list)) and len(value)>=2:return point(value[0],value[1])
    return point(getattr(value,'x',getattr(value,'x_cm',None)),getattr(value,'z',getattr(value,'z_cm',None)))


def contains(shape, value):
    x,z=normalize(value)
    if shape.shape=='rect':return shape.min_x<=x<=shape.max_x and shape.min_z<=z<=shape.max_z
    if shape.shape=='circle':return (x-shape.center_x)**2+(z-shape.center_z)**2<=shape.radius**2
    if shape.shape=='segment':return point_segment_distance_sq(x,z,(shape.x1,shape.z1),(shape.x2,shape.z2))<=F(shape.thickness_cm or 0,2)**2
    if shape.shape=='polygon':
        points=shape.points or [];inside=False
        if len(points)<3:return False
        for i,(ax,az) in enumerate(points):
            bx,bz=points[i-1]
            if (x-ax)*(bz-az)==(z-az)*(bx-ax) and min(ax,bx)<=x<=max(ax,bx) and min(az,bz)<=z<=max(az,bz):return True
            if (az>z)!=(bz>z) and x<F((bx-ax)*(z-az),bz-az)+ax:inside=not inside
        return inside
    raise PrecisionError('UNSUPPORTED_GEOMETRY_SHAPE',str(shape.shape))


def segment_intersects(a,b,shape):
    from app.services.combat_v2.arena.obstacle_runtime import _segments_intersect
    a,b=normalize(a),normalize(b)
    if contains(shape,a) or contains(shape,b):return True
    if shape.shape=='circle':return point_segment_distance_sq(shape.center_x,shape.center_z,a,b)<=shape.radius**2
    if shape.shape=='segment':
        c,d=(shape.x1,shape.z1),(shape.x2,shape.z2)
        return _segments_intersect(a,b,c,d) or min(point_segment_distance_sq(*c,a,b),point_segment_distance_sq(*d,a,b),point_segment_distance_sq(*a,c,d),point_segment_distance_sq(*b,c,d))<=F(shape.thickness_cm or 0,2)**2
    if shape.shape=='rect':vertices=[(shape.min_x,shape.min_z),(shape.max_x,shape.min_z),(shape.max_x,shape.max_z),(shape.min_x,shape.max_z)]
    elif shape.shape=='polygon':vertices=shape.points or []
    else:raise PrecisionError('UNSUPPORTED_GEOMETRY_SHAPE',str(shape.shape))
    return any(_segments_intersect(a,b,vertices[i-1],v) for i,v in enumerate(vertices))


def legalize(context,ax,az,bx,bz):
    point(ax,az);point(bx,bz)
    arena=context.arena_runtime
    if arena is None:return bx,bz,None
    start,end={'x':ax,'z':az},{'x':bx,'z':bz}
    if not arena.is_passable(start).passable:
        raise PrecisionError('INVALID_GEOMETRY_ORIGIN','movement starts in blocked/outside point')
    passability=arena.is_passable(end);blockers=arena.get_blockers_for_segment(start,end)
    if passability.passable and not blockers:return bx,bz,None
    blocked=passability.blocked_by or (blockers[0].blocker_id if blockers else None)
    count=max(abs(bx-ax),abs(bz-az),1)
    # Explicit computational-domain rejection, never a truncated displacement.
    if count>100000:raise PrecisionError('UNSUPPORTED_GEOMETRY_DOMAIN','legalization sampling exceeds 100000 cm')
    last=ax,az
    for index in range(1,count+1):
        x,z=interpolate(ax,az,bx,bz,index,count);candidate={'x':x,'z':z}
        if not arena.is_passable(candidate).passable or arena.get_blockers_for_segment(start,candidate):break
        last=x,z
    return *last,blocked
