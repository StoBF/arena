"""Opt-in exact arithmetic primitives. No policy selection or persistence side effects."""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math

from app.services.combat_v2.raid_profile_contract import RaidAdmissionError

PROFILE = "raid_full_hero_v2_precision_v1"
POLICY = "exact_sources_consensus_rounding_v1"
CAPABILITY = "precision_numeric_v1"
SAFE_INTEGER = 2**53 - 1
SOURCE_LIMIT = 10**78 - 1
RATIONAL_BITS = 4096  # Explicit arithmetic resource envelope, never a value clamp.


class PrecisionError(RaidAdmissionError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def checksum(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def is_precision(snapshot):
    return (getattr(snapshot, "hero_stat_contract", None) or {}).get("profile") in (PROFILE, "raid_full_hero_v2_precision_v2")


def bounded(value: Fraction, stage: str) -> Fraction:
    if max(abs(value.numerator).bit_length(), value.denominator.bit_length()) > RATIONAL_BITS:
        raise PrecisionError("UNREPRESENTABLE_INTERMEDIATE", stage)
    return value


def source_number(value, stage="source") -> tuple[Fraction, dict]:
    """Existing binary64 is authoritative as stored; no decimal recovery claim."""
    if type(value) is int:
        if abs(value) > SOURCE_LIMIT:
            raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN", stage)
        exact, kind, text = Fraction(value), "integer", str(value)
    elif type(value) is float:
        if not math.isfinite(value):
            raise PrecisionError("NONFINITE_COMPUTATION", stage)
        exact, kind, text = Fraction.from_float(value), "stored_binary64", value.hex()
    elif type(value) is Decimal:
        if not value.is_finite():
            raise PrecisionError("NONFINITE_COMPUTATION", stage)
        if len(value.as_tuple().digits) > 78 or abs(value.adjusted()) > 78:
            raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN", stage)
        exact, kind, text = Fraction(value), "exact_decimal", str(value)
    else:
        raise PrecisionError("UNSUPPORTED_SOURCE_REPRESENTATION", stage)
    bounded(exact, stage)
    return exact, dict(kind=kind, source=text, numerator=str(exact.numerator), denominator=str(exact.denominator))


def integer(value, stage, *, maximum=SAFE_INTEGER, signed=False):
    if type(value) is not int or value < (-maximum if signed else 0):
        raise PrecisionError("INVALID_PHYSICAL_INPUT", stage)
    if value > maximum:
        raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN", stage)
    return value


def public_integer(value, stage):
    if type(value) is not int or abs(value) > SAFE_INTEGER:
        raise PrecisionError("UNSAFE_SERIALIZATION", stage)
    return value


def wire_number(value: Fraction, stage):
    if value.denominator == 1:
        return public_integer(value.numerator, stage)
    try:
        f = float(value)
    except OverflowError:
        raise PrecisionError("UNSAFE_SERIALIZATION", stage) from None
    if not math.isfinite(f) or Fraction.from_float(f) != value:
        raise PrecisionError("UNSAFE_SERIALIZATION", stage)
    return f


def ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def apply_exact(base, *, totals, flat_keys=(), percent_keys=()):
    value = Fraction(base)
    for key in flat_keys:
        value = bounded(value + totals.flat(key), "flat_application." + key)
    for key in percent_keys:
        value = bounded(value * totals.percent_factor(key), "percent_application." + key)
    return value


def coefficient(value, *, decimal=False):
    exact, _ = source_number(value, "coefficient")
    return Fraction(str(value)) if decimal and type(value) is float else exact


def rounded_consensus(values, legacy, stage, *, mode="round", digits=0):
    """No product choice between nominal decimal and stored binary constants.

    Accept only when all candidate exact interpretations and current quantization
    agree. An ambiguous boundary is a technical rejection, never a new outcome.
    """
    results = set()
    for value in values:
        value = bounded(value, stage)
        if mode == "floor":
            result = value.numerator // value.denominator
        elif mode == "trunc":
            result = int(value)
        else:
            result = round(value * 10**digits)
        results.add(result)
    if len(results) != 1:
        raise PrecisionError("COEFFICIENT_CONTRACT_UNRESOLVED", stage)
    result = results.pop()
    expected = result if digits == 0 else float(Fraction(result, 10**digits))
    if expected != legacy:
        raise PrecisionError("UNREPRESENTABLE_INTERMEDIATE", stage)
    return legacy


def public_tree(value, stage="public"):
    if isinstance(value, dict):
        for k, v in value.items():
            public_tree(v, stage + "." + str(k))
    elif isinstance(value, (tuple, list)):
        for v in value:
            public_tree(v, stage)
    elif type(value) is int:
        public_integer(value, stage)
    elif type(value) is float and (not math.isfinite(value) or abs(value) > SAFE_INTEGER):
        raise PrecisionError("UNSAFE_SERIALIZATION", stage)


def exact_skill_power(attack, base, scaling):
    integer(attack, "attack", maximum=SOURCE_LIMIT)
    integer(base, "base", maximum=SOURCE_LIMIT)
    coeff, _ = source_number(scaling, "skill.scaling")
    return max(1, base + round(bounded(Fraction(attack) * coeff, "skill.product")))
