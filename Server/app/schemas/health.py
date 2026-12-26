from __future__ import annotations

from typing import Dict, Literal

from pydantic import BaseModel


class HealthCheckOut(BaseModel):
    """Safe machine-readable result for one operational check."""

    ok: bool
    code: str
    expected_revision: str | None = None
    actual_revision: str | None = None


class LivenessOut(BaseModel):
    status: Literal["alive"]
    alive: bool
    code: str


class ReadinessOut(BaseModel):
    status: Literal["ready", "not_ready"]
    ready: bool
    code: str
    checks: Dict[str, HealthCheckOut]
