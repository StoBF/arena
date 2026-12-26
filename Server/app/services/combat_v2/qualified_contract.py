"""Explicit execution revision within precision-v2; absence pins Gate 2D-R behavior.

This capability is opt-in on both manifest and initial state. It qualifies only
the documented operations, never production activation or death authority.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

CAPABILITY = 'deterministic_ai_geometry_v1'
_execution = ContextVar('combat_numeric_execution', default=None)


def active(value=None):
    return (_execution.get() if value is None else getattr(value, 'numeric_execution', None)) == CAPABILITY


@contextmanager
def execution(revision):
    token = _execution.set(revision)
    try:
        yield
    finally:
        _execution.reset(token)


def scoped_battle(method):
    @wraps(method)
    def run(self, initial_state, *args, **kwargs):
        revision = CAPABILITY if CAPABILITY in initial_state.required_capabilities else None
        with execution(revision):
            return method(self, initial_state, *args, **kwargs)
    return run
