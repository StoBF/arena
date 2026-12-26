"""Gate 2D-T opt-in execution. The S capability retains its original meaning."""
from contextlib import contextmanager
from contextvars import ContextVar

CAPABILITY = "deterministic_tactical_path_v1"
_enabled = ContextVar("combat_tactical_execution", default=False)


def active(value=None):
    return _enabled.get() if value is None else CAPABILITY in value.required_capabilities


@contextmanager
def execution(enabled):
    token = _enabled.set(enabled)
    try:
        yield
    finally:
        _enabled.reset(token)
