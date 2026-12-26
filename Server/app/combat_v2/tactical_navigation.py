"""T geometry consumers with their original rounding boundaries and tie order."""
from fractions import Fraction as F
from functools import cmp_to_key
from app.services.combat_v2 import qualified_geometry as G
from app.services.combat_v2.precision_numeric import PrecisionError
from app.services.combat_v2.tactical_ai import affine_diagnostic

MAX_GRID_CELLS = 1000000
MAX_EXPANDED_CELLS = 100000
MAX_NEAREST_RADIUS = 128


def threshold(value):
    literals = {0.12:'.12',0.18:'.18',0.22:'.22',0.24:'.24',0.28:'.28',0.30:'.30',0.35:'.35',0.45:'.45'}
    if value not in literals:
        raise PrecisionError('UNSUPPORTED_TACTICAL_THRESHOLD','unknown normative retreat threshold')
    return F(literals[value])


def offset(origin_x,origin_z,dx,dz,rounded_distance,length):
    """These callers intentionally divide by their already rounded distance."""
    G.point(origin_x,origin_z);G.norm2(dx,dz)
    if type(rounded_distance) is not int or rounded_distance<=0:
        raise PrecisionError('INVALID_GEOMETRY','rounded direction divisor')
    x,z=G.point(round(F(origin_x)+F(dx*length,rounded_distance)),round(F(origin_z)+F(dz*length,rounded_distance)))
    return dict(x=x,z=z)


def normalized_point(x,z,dx,dz,length):
    square=G.norm2(dx,dz)
    if square==0:return G.point(x,z)  # existing zero-vector normalization fallback
    return G.point(int(affine_diagnostic(F(x),F(dx*length,square),square,0)),
                   int(affine_diagnostic(F(z),F(dz*length,square),square,0)))


def jitter(x,z,angle_roll,radius):
    for bits in (160,320,640):
        sine,cosine=G.trig(angle_roll*360,bits)
        xs=[round(x+c*radius) for c in cosine];zs=[round(z+s*radius) for s in sine]
        if xs[0]==xs[1] and zs[0]==zs[1]:return G.point(xs[0],zs[0])
    raise PrecisionError('UNRESOLVED_GEOMETRY_BOUNDARY','jitter whole-coordinate rounding')


def fallback_first_step(*,context,origin_x,origin_z,dest_x,dest_z,speed_cm,radius_cm=0,actor_id=None,min_progress_cm=1):
    from app.services.combat_v2.movement_legalize import legalize_movement_segment
    if context.arena_runtime is None:return None
    G.point(origin_x,origin_z);G.point(dest_x,dest_z)
    vx,vz=dest_x-origin_x,dest_z-origin_z
    step=max(1,speed_cm);candidates=[]
    for ix in range(-3,4):
        for iz in range(-3,4):
            if ix==iz==0:continue
            square=ix*ix+iz*iz;dot=ix*vx+iz*vz
            cx=origin_x+G.component(ix,square,step);cz=origin_z+G.component(iz,square,step)
            lx,lz,_=legalize_movement_segment(context=context,old_x=origin_x,old_z=origin_z,new_x=cx,new_z=cz,radius_cm=radius_cm,actor_id=actor_id)
            if (lx-origin_x)**2+(lz-origin_z)**2>=min_progress_cm**2:candidates.append((dot,square,abs(ix)+abs(iz),iz,ix,lx,lz))
    def compare(a,b):
        # Compare signed dot/sqrt(length); the common destination norm cancels.
        sa=(a[0]>0)-(a[0]<0);sb=(b[0]>0)-(b[0]<0)
        if sa!=sb:return sb-sa
        left,right=a[0]*a[0]*b[1],b[0]*b[0]*a[1]
        if left!=right:return -sa*((left>right)-(left<right))
        return (a[2:5]>b[2:5])-(a[2:5]<b[2:5])
    if not candidates:return None
    best=sorted(candidates,key=cmp_to_key(compare))[0]
    return best[5],best[6]
