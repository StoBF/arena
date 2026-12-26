"""Lossless transport for an eight-attribute ledger, independent of combat floats."""
import re
from collections.abc import Mapping
from app.domain.management_health import PRIMARY

MAX_EXACT_ATTRIBUTE = 10**78 - 1
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,77})\Z")

class ExactAttributeError(ValueError):
    def __init__(self, code, field):
        self.code, self.field = code, field
        super().__init__(f"{code}: {field}")

def exact_vector(values):
    if not isinstance(values, Mapping) or set(values) != set(PRIMARY):
        raise ExactAttributeError("EXACT_VECTOR_KEYS", "attributes")
    result={}
    for key in PRIMARY:
        value=values[key]
        if type(value) is int:
            if not 0 <= value <= MAX_EXACT_ATTRIBUTE:
                raise ExactAttributeError("EXACT_INTEGER_RANGE", key)
            value=str(value)
        if type(value) is not str or _DECIMAL.fullmatch(value) is None:
            raise ExactAttributeError("EXACT_INTEGER_FORMAT", key)
        result[key]=value
    return result
