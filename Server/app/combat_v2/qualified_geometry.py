"""Integer centimetres and certified predicates for deterministic_ai_geometry_v1.

No binary floating intermediates. Public coordinates retain the existing safe
integer envelope; products use arbitrary precision (at most 220 bits for public
coordinate dot/cross squares). Trigonometry uses outward-rounded dyadic
intervals, Machin's identity and alternating-series remainder bounds.
"""
from fractions import Fraction as F
from functools import lru_cache
from math import isqrt, factorial

from app.services.combat_v2.precision_numeric import PrecisionError, SAFE_INTEGER, bounded
from app.services.combat_v2.rational_math import source


def coordinate(value):
    if type(value) is not int or abs(value) > SAFE_INTEGER:
        raise PrecisionError('UNSUPPORTED_GEOMETRY_DOMAIN', 'integer centimetres within public envelope required')
    return value


def point(x, z):
    return coordinate(x), coordinate(z)


def norm2(dx, dz):
    # Differences may span twice the public coordinate envelope.
    if type(dx) is not int or type(dz) is not int or max(abs(dx), abs(dz)) > 2 * SAFE_INTEGER:
        raise PrecisionError('UNSUPPORTED_GEOMETRY_DOMAIN', 'coordinate difference')
    return dx * dx + dz * dz


def distance_sq(ax, az, bx, bz):
    point(ax, az); point(bx, bz)
    return norm2(bx - ax, bz - az)


def round_sqrt(value):
    value = source(value, 'geometry.sqrt')
    if value < 0:
        raise PrecisionError('INVALID_GEOMETRY', 'negative squared length')
    floor = isqrt(value.numerator // value.denominator)
    comparison = 4 * value.numerator - (2 * floor + 1) ** 2 * value.denominator
    return floor + (comparison > 0 or (comparison == 0 and floor % 2 == 1))


def distance(ax, az, bx, bz):
    return round_sqrt(distance_sq(ax, az, bx, bz))


def ceil_sqrt_ratio(square, divisor):
    square = source(square, 'geometry.square')
    divisor = source(divisor, 'geometry.divisor')
    if square < 0 or divisor <= 0:
        raise PrecisionError('INVALID_GEOMETRY', 'travel length/speed')
    quotient = bounded(square / divisor ** 2, 'geometry.travel')
    result = isqrt(quotient.numerator // quotient.denominator)
    return result if result * result * quotient.denominator == quotient.numerator else result + 1


def component(value, squared_length, length):
    length = source(length, 'geometry.length')
    if squared_length <= 0 or length < 0:
        raise PrecisionError('INVALID_GEOMETRY', 'normalization')
    magnitude = round_sqrt(bounded(F(value * value, squared_length) * length ** 2, 'geometry.normalized_component'))
    return -magnitude if value < 0 else magnitude


def step(ax, az, bx, bz, length):
    square = distance_sq(ax, az, bx, bz)
    length = source(length, 'geometry.step')
    if length < 0:
        raise PrecisionError('INVALID_GEOMETRY', 'negative step')
    if square == 0 or square <= length ** 2:
        return bx, bz
    return point(ax + component(bx - ax, square, length), az + component(bz - az, square, length))


def interpolate(ax, az, bx, bz, index, count):
    point(ax, az); point(bx, bz)
    if type(index) is not int or type(count) is not int or not 0 <= index <= count or count <= 0:
        raise PrecisionError('INVALID_GEOMETRY', 'sampling index')
    return point(round(F(ax * count + (bx - ax) * index, count)), round(F(az * count + (bz - az) * index, count)))


def point_segment_distance_sq(px, pz, a, b):
    point(px, pz); point(*a); point(*b)
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = norm2(dx, dz)
    vx, vz = px - a[0], pz - a[1]
    if not length:
        return F(norm2(vx, vz))
    dot = vx * dx + vz * dz
    if dot <= 0:
        return F(norm2(vx, vz))
    if dot >= length:
        return F(norm2(px - b[0], pz - b[1]))
    return F((vx * dz - vz * dx) ** 2, length)


def line_contains(dx, dz, vx, vz, length, radius):
    square = norm2(dx, dz); norm2(vx, vz)
    length, radius = source(length), source(radius)
    if square == 0 or min(length, radius) < 0:
        raise PrecisionError('INVALID_GEOMETRY', 'line direction/extent')
    dot = dx * vx + dz * vz
    cross = vx * dz - vz * dx
    return dot >= 0 and dot * dot <= length * length * square and cross * cross <= radius * radius * square


def _floor(value):
    return value.numerator // value.denominator


def _ceil(value):
    return -((-value.numerator) // value.denominator)


@lru_cache(maxsize=3)
def _pi(bits):
    def atan_inverse(q):
        total = F(0); index = 0
        while True:
            term = F(1, (2 * index + 1) * q ** (2 * index + 1))
            total += term if index % 2 == 0 else -term
            index += 1
            remainder = F(1, (2 * index + 1) * q ** (2 * index + 1))
            if remainder < F(1, 1 << (bits + 16)):
                other = total + (remainder if index % 2 == 0 else -remainder)
                return min(total, other), max(total, other)
    a, b = atan_inverse(5), atan_inverse(239)
    return 16 * a[0] - 4 * b[1], 16 * a[1] - 4 * b[0]


def _mul(a, b, scale):
    values = [x * y for x in a for y in b]
    return min(values) // scale, -((-max(values)) // scale)


@lru_cache(maxsize=4096)
def trig(degrees, bits=160):
    """Return rational (sin_lo, sin_hi), (cos_lo, cos_hi)."""
    degrees = source(degrees, 'geometry.angle') % 360
    quadrant = int(degrees // 90)
    angle = degrees - quadrant * 90
    scale = 1 << bits
    if angle == 0:
        sine, cosine = (0, 0), (scale, scale)
    else:
        pi = _pi(bits)
        x = (_floor(pi[0] * angle * scale / 180), _ceil(pi[1] * angle * scale / 180))
        square = _mul(x, x, scale)
        sine, cosine = x, (scale, scale)
        st, ct = x, (scale, scale)
        count = max(40, bits // 3)
        for k in range(1, count + 1):
            st = _mul(st, square, scale); ct = _mul(ct, square, scale)
            sd, cd = (2*k)*(2*k+1), (2*k-1)*(2*k)
            st = (-_ceil(F(st[1], sd)), -_floor(F(st[0], sd)))
            ct = (-_ceil(F(ct[1], cd)), -_floor(F(ct[0], cd)))
            sine = sine[0]+st[0], sine[1]+st[1]
            cosine = cosine[0]+ct[0], cosine[1]+ct[1]
        # |x| < 2; Taylor's theorem bounds both tails after the computed terms.
        error = _ceil(F(2 ** (2*count+2) * scale, factorial(2*count+2)))
        sine = sine[0]-error, sine[1]+error
        cosine = cosine[0]-error, cosine[1]+error
        if angle == 30: sine = (scale//2,scale//2)
        if angle == 60: cosine = (scale//2,scale//2)
    neg = lambda pair: (-pair[1], -pair[0])
    sine, cosine = ((sine,cosine),(cosine,neg(sine)),(neg(sine),neg(cosine)),(neg(cosine),sine))[quadrant]
    return tuple(F(x,scale) for x in sine), tuple(F(x,scale) for x in cosine)


def _product(a, b):
    values = [x*y for x in a for y in b]
    return min(values), max(values)


def _sqrt_interval(square, bits):
    scale = 1 << bits
    root = isqrt(square * scale * scale)
    return F(root, scale), F(root if root*root == square*scale*scale else root+1, scale)


def _known_direction(dx, dz):
    if dz == 0: return F(0 if dx >= 0 else 180)
    if dx == 0: return F(90 if dz > 0 else 270)
    if abs(dx) == abs(dz): return F(45 if dx>0 and dz>0 else 135 if dz>0 else 225 if dx<0 else 315)
    return None


def front_arc(dx, dz, facing, full_arc):
    square = norm2(dx, dz)
    facing, arc = source(facing), source(full_arc)
    if not 0 <= arc <= 360:
        raise PrecisionError('INVALID_GEOMETRY', 'arc degrees')
    if square == 0: return True  # Existing overlap rule, not a numeric fallback.
    known = _known_direction(dx, dz)
    if known is not None:
        delta = abs((known-facing+180) % 360-180)
        return delta <= arc/2
    for bits in (160,320,640):
        sin, cos = trig(facing,bits)
        x, z = _product((F(dx),F(dx)),cos), _product((F(dz),F(dz)),sin)
        dot = x[0]+z[0], x[1]+z[1]
        _, cutoff = trig(arc/2,bits)
        threshold = _product(_sqrt_interval(square,bits), cutoff)
        if dot[0] >= threshold[1]: return True
        if dot[1] < threshold[0]: return False
    raise PrecisionError('UNRESOLVED_GEOMETRY_BOUNDARY', 'front arc')


def cone_contains(dx, dz, vx, vz, length, full_angle):
    direction, candidate = norm2(dx,dz), norm2(vx,vz)
    length, angle = source(length), source(full_angle)
    if direction == 0 or length < 0 or not 0 <= angle <= 360:
        raise PrecisionError('INVALID_GEOMETRY', 'cone direction/extent')
    if candidate > length**2: return False
    if candidate == 0: return True
    dot = dx*vx+dz*vz
    half=angle/2
    # Algebraic equality paths avoid inconclusive intervals at real boundaries.
    exact_square={F(0):F(1),F(30):F(3,4),F(45):F(1,2),F(60):F(1,4),F(90):F(0),F(120):F(1,4),F(135):F(1,2),F(150):F(3,4),F(180):F(1)}
    if half in exact_square:
        if half<=90:return dot>=0 and dot*dot>=exact_square[half]*direction*candidate
        return dot>=0 or dot*dot<=exact_square[half]*direction*candidate
    for bits in (160,320,640):
        _, cos=trig(half,bits)
        threshold=_product(_sqrt_interval(direction*candidate,bits),cos)
        if dot>=threshold[1]:return True
        if dot<threshold[0]:return False
    raise PrecisionError('UNRESOLVED_GEOMETRY_BOUNDARY','cone')


def facing(dx, dz):
    norm2(dx,dz)
    if dx==dz==0: return 0  # Existing atan2(0,0) contract.
    known=_known_direction(dx,dz)
    if known is not None:return int(known if known<=180 else known-360)
    # Bisection among integer degree bins. sin(theta-boundary) has one sign
    # transition on each half plane; no approximate atan2 is required.
    low,high=(0,180) if dz>0 else (-180,0)
    while low<high:
        mid=(low+high)//2
        determined=None
        for bits in (160,320,640):
            sin,cos=trig(F(2*mid+1,2),bits)
            a,b=_product((F(dz),F(dz)),cos),_product((F(dx),F(dx)),sin)
            if a[0]-b[1]>0:determined=True;break
            if a[1]-b[0]<0:determined=False;break
        if determined is None:raise PrecisionError('UNRESOLVED_GEOMETRY_BOUNDARY','facing round-even')
        if determined:low=mid+1
        else:high=mid
    return low


def facing_displacement(facing_degrees, length):
    length=source(length)
    for bits in (160,320,640):
        sin,cos=trig(source(facing_degrees),bits)
        x,z=_product((length,length),cos),_product((length,length),sin)
        if round(x[0])==round(x[1]) and round(z[0])==round(z[1]):return round(x[0]),round(z[0])
    raise PrecisionError('UNRESOLVED_GEOMETRY_BOUNDARY','facing displacement')
