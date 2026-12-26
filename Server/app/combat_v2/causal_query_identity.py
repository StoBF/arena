"""X-only exact terrain representation reuse, never gameplay result reuse.

The owner is one producer execution. Each real function has already executed
when capture() is called. Entries contain immutable operands/results and a node
reference only; every occurrence is still published by ProducerTrace.query.
"""
from fractions import Fraction
from math import gcd

from app.services.combat_v2.arena.arena_schema import ArenaDefinition
from app.services.combat_v2.precision_numeric import PrecisionError

_MOVEMENT = "arena.terrain_runtime.movement_cost_at"
_HAZARD = "arena.terrain_runtime.hazard_risk_at"
_SAFE = 2**53 - 1
_MISSING = object()


def _freeze(value):
    """Structural equality of exact wire values, including scalar types.

    Dictionary insertion order is not part of canonical JSON identity. Array
    order is. This receives the original encoder's detached output, never an
    arbitrary live source object, and admits no new encoder value domain.
    """
    kind = type(value)
    if value is None:
        return (0,)
    if kind is bool:
        return (1, value)
    if kind is int:
        return (2, value)
    if kind is str:
        return (3, value)
    if kind is list:
        return (4, tuple(_freeze(item) for item in value))
    if kind is dict:
        return (5, tuple((key, _freeze(value[key])) for key in sorted(value)))
    raise PrecisionError("UNSUPPORTED_CAUSAL_VALUE", kind.__qualname__)


def _point(value):
    if type(value) is dict and len(value) == 2:
        x, z = value.get("x"), value.get("z")
        if type(x) is int and type(z) is int and abs(x) <= _SAFE and abs(z) <= _SAFE:
            return x, z
    return _MISSING


def _profile(value):
    if value is None:
        return None
    if type(value) is dict and len(value) == 1 and "tags" in value:
        tags = value["tags"]
        if type(tags) in (list, tuple) and all(type(tag) is str for tag in tags):
            return tuple(tags)
    return _MISSING


def _operands(operation, arguments):
    """Only the exact two source-backed terrain signatures have a hot form."""
    if type(arguments) is not dict:
        return _MISSING
    if operation == _MOVEMENT and len(arguments) == 3 and "movement_profile" in arguments:
        profile = _profile(arguments["movement_profile"])
    elif operation == _HAZARD and len(arguments) == 2:
        profile = None
    else:
        return _MISSING
    point = _point(arguments.get("point"))
    if point is _MISSING or profile is _MISSING or "arena_definition" not in arguments:
        return _MISSING
    return point, profile


def _reference(value):
    if (type(value) is dict and len(value) == 2 and type(value.get("value_ref")) is int
            and type(value.get("sha256")) is str):
        return value["value_ref"], value["sha256"]
    return _MISSING


def _input_key(operation, inputs):
    operands = _operands(operation, inputs)
    if operands is not _MISSING:
        reference = _reference(inputs["arena_definition"])
        if reference is not _MISSING:
            return (1, operation, reference, *operands)
    return (0, operation, _freeze(inputs))


def _raw_key(operation, arguments, encode):
    operands = _operands(operation, arguments)
    if operands is _MISSING or type(arguments["arena_definition"]) is not ArenaDefinition:
        return _MISSING
    # encode retains the live model for the complete seal-time mutation guard.
    # The reference's immutable contents, not a Python address, enter the key.
    reference = _reference(encode(arguments["arena_definition"]))
    if reference is _MISSING:
        return _MISSING
    return (1, operation, reference, *operands)


def _result_key(encoded):
    if (type(encoded) is dict and len(encoded) == 3
            and encoded.get("number_kind") == "rational"
            and type(encoded.get("numerator")) is str
            and type(encoded.get("denominator")) is str):
        try:
            numerator, denominator = int(encoded["numerator"]), int(encoded["denominator"])
        except ValueError:
            pass
        else:
            if (str(numerator) == encoded["numerator"] and str(denominator) == encoded["denominator"]
                    and denominator > 0 and gcd(numerator, denominator) == 1
                    and max(numerator.bit_length(), denominator.bit_length()) <= 4096):
                return (1, numerator, denominator)
    return (0, _freeze(encoded))


class QueryIdentities:
    """No cross-battle/source sharing and no externally supplied cache verdict."""

    def __init__(self, scope):
        self._scope = scope
        self._entries = {}
        self._references = {}

    def capture(self, operation, arguments, result, encode, add):
        if len(self._entries) != len(self._references):
            raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", "incomplete query identity index")
        key = _raw_key(operation, arguments, encode)
        inputs = None
        if key is _MISSING:
            inputs = {name: encode(value) for name, value in arguments.items()}
            key = _input_key(operation, inputs)

        outputs = None
        if type(result) is Fraction:
            if max(result.numerator.bit_length(), result.denominator.bit_length()) > 4096:
                raise PrecisionError("UNSUPPORTED_CAUSAL_NUMERIC_DOMAIN", "rational bits")
            result_key = (1, result.numerator, result.denominator)
        else:
            outputs = encode(result)
            result_key = _result_key(outputs)

        previous = self._entries.get(key, _MISSING)
        if previous is not _MISSING:
            if type(previous) is not tuple or len(previous) != 4:
                raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", "invalid query identity entry")
            scope, bound_key, reference, expected = previous
            if (scope != self._scope or bound_key != key or type(reference) is not int
                    or self._references.get(reference) != previous or result_key != expected):
                raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", operation)
            return reference

        # Only a new representation allocates the original exact wire payload.
        # Cross-check the specialized key against that same generic encoding.
        if inputs is None:
            inputs = {name: encode(value) for name, value in arguments.items()}
            if _input_key(operation, inputs) != key:
                raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", "operands changed during capture")
        if outputs is None:
            outputs = encode(result)
            if _result_key(outputs) != result_key:
                raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", "result changed during capture")
        reference = add("query", operation, dict(inputs=inputs, outputs=outputs))
        entry = (self._scope, key, reference, result_key)
        self._entries[key] = entry
        self._references[reference] = entry
        return reference

    def clear(self):
        self._entries.clear()
        self._references.clear()
