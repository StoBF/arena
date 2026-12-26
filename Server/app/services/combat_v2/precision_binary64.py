"""Exact software model of legacy binary64 operations for isolated qualification.

This is NOT a new gameplay coefficient policy. Every primitive rounds separately
to IEEE-754 binary64, ties to even, including subnormals. Signed zero is outside
the contract (it has no role in the supported nonnegative anatomical stages).
No host float arithmetic, sqrt, or Decimal context is used to compute results.
"""
from fractions import Fraction as F
from math import isqrt

from app.services.combat_v2.precision_numeric import PrecisionError, bounded, source_number

VERSION = "legacy_binary64_operations_v1"


def power2(exponent: int) -> F:
    return F(2**exponent) if exponent >= 0 else F(1, 2**-exponent)


def floor_log2(value: F) -> int:
    if value <= 0:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "binary64.log2")
    e = value.numerator.bit_length() - value.denominator.bit_length()
    return e - (value < power2(e))


def nearest(value: F, stage="binary64.round") -> F:
    """One correctly rounded operation, returned as its exact dyadic rational."""
    value = bounded(F(value), stage)
    if not value:
        return F(0)
    sign = -1 if value < 0 else 1
    value = abs(value)
    e = floor_log2(value)
    if e > 1023:
        raise PrecisionError("NONFINITE_COMPUTATION", stage)
    quantum = power2(max(-1074, e - 52))
    result = round(value / quantum) * quantum
    if result >= power2(1024):
        raise PrecisionError("NONFINITE_COMPUTATION", stage)
    return sign * result


def source(value, stage="binary64.source") -> F:
    # External inputs may not pass an unchecked Fraction or a numeric string.
    return nearest(source_number(value, stage)[0], stage)


def add(a: F, b: F) -> F:
    return nearest(a + b)


def sub(a: F, b: F) -> F:
    return nearest(a - b)


def mul(a: F, b: F) -> F:
    return nearest(a * b)


def div(a: F, b: F) -> F:
    if not b:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "binary64.zero_divisor")
    return nearest(a / b)


def sqrt(value: F) -> F:
    """Correct rounding by exact squared midpoint comparison, no libm assumption."""
    value = bounded(F(value), "binary64.sqrt")
    if value < 0:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "binary64.sqrt")
    if not value:
        return value
    quantum = power2(max(-1074, floor_log2(value) // 2 - 52))
    scaled = value / quantum**2
    low = isqrt(scaled.numerator // scaled.denominator)
    comparison = 4 * scaled.numerator - (2 * low + 1)**2 * scaled.denominator
    result = (low + int(comparison > 0 or (comparison == 0 and low % 2))) * quantum
    if result >= power2(1024):
        raise PrecisionError("NONFINITE_COMPUTATION", "binary64.sqrt")
    return result


def quantize(value: F, digits: int = 6) -> F:
    """CPython round(x, ndigits): exact decimal rounding, then binary64 encoding.

    Only ndigits 0..12 is in this contract. round(x) without ndigits returns an
    integer and must instead use round(Fraction). They are different boundaries.
    """
    if type(digits) is not int or not 0 <= digits <= 12:
        raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN", "binary64.quantization")
    scale = 10**digits
    return nearest(F(round(value * scale), scale))


def encoded_micro(value, *, maximum=100_000_000) -> int:
    """Decode ONLY an established six-place state, never a public display label.

    The candidate micro integer must re-encode to exactly the original binary64
    bits. A nearby arbitrary float is rejected, not silently rounded into state.
    """
    exact = source_number(value, "anatomy.micro_state")[0]
    micro = round(exact * 1_000_000)
    if not 0 <= micro <= maximum or nearest(F(micro, 1_000_000)) != exact:
        raise PrecisionError("UNQUALIFIED_QUANTIZED_SOURCE", "anatomy.micro_state")
    return micro


def check(actual, expected: F, stage: str):
    if source_number(actual, stage)[0] != expected:
        raise PrecisionError("NUMERIC_STAGE_MISMATCH", stage)
    return actual
