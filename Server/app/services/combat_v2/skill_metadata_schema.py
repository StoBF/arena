"""Strict Combat V2 skill metadata normalization and validation."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SkillMetadataIssue:
    """Structured metadata validation issue."""

    code: str
    key: str
    message: str


class SkillMetadataValidationError(ValueError):
    """Raised when strict Combat V2 metadata validation rejects an input payload."""


@dataclass(frozen=True, slots=True)
class _FieldSpec:
    coerce: Callable[[Any], Any]


_SKILL_METADATA_SPECS: dict[str, _FieldSpec] = {
    "aoe_angle_deg": _FieldSpec(float),
    "aoe_length_cm": _FieldSpec(int),
    "aoe_radius_cm": _FieldSpec(int),
    "aoe_shape": _FieldSpec(lambda value: str(value).strip().lower()),
    "attack_power_coeff": _FieldSpec(float),
    "attack_power_ratio": _FieldSpec(float),
    "attack_scaling": _FieldSpec(float),
    "cast_range": _FieldSpec(float),
    "cast_range_cm": _FieldSpec(int),
    "cast_range_m": _FieldSpec(float),
    "cast_time": _FieldSpec(float),
    "cast_time_seconds": _FieldSpec(float),
    "cast_speed_stat": _FieldSpec(lambda value: str(value).strip().lower()),
    "cast_time_ticks": _FieldSpec(int),
    "duration": _FieldSpec(float),
    "duration_seconds": _FieldSpec(float),
    "duration_ticks": _FieldSpec(int),
    "knockdown_power_multiplier": _FieldSpec(float),
    "guardable": _FieldSpec(bool),
    "posture_multiplier": _FieldSpec(float),
    "knockdown_threshold_reduction": _FieldSpec(float),
    "impact_multiplier": _FieldSpec(float),
    "impact_anchor": _FieldSpec(lambda value: str(value).strip().lower()),
    "max_targets": _FieldSpec(int),
    "power_coeff_attack": _FieldSpec(float),
    "projectile_spawn_offset_cm": _FieldSpec(int),
    "projectile_speed_stat": _FieldSpec(lambda value: str(value).strip().lower()),
    "projectile_speed_cm_per_tick": _FieldSpec(int),
    "range": _FieldSpec(float),
    "range_cm": _FieldSpec(int),
    "range_m": _FieldSpec(float),
    "range_meters": _FieldSpec(float),
    "self_only": _FieldSpec(lambda value: _coerce_bool(value)),
    "target_anchor": _FieldSpec(lambda value: str(value).strip().lower()),
    "tick_interval": _FieldSpec(float),
    "tick_interval_seconds": _FieldSpec(float),
    "tick_interval_ticks": _FieldSpec(int),
    "uses_projectile": _FieldSpec(lambda value: _coerce_bool(value)),
}

_EFFECT_SCALING_SPECS: dict[str, _FieldSpec] = {
    "attack_power_coeff": _FieldSpec(float),
    "attack_power_ratio": _FieldSpec(float),
    "attack_scaling": _FieldSpec(float),
    "control_type": _FieldSpec(lambda value: str(value).strip().lower()),
    "duration": _FieldSpec(float),
    "duration_seconds": _FieldSpec(float),
    "duration_ticks": _FieldSpec(int),
    "effect_subtype": _FieldSpec(lambda value: str(value).strip().lower()),
    "max_stacks": _FieldSpec(int),
    "power_coeff_attack": _FieldSpec(float),
    "stack_policy": _FieldSpec(lambda value: str(value).strip().lower()),
    "status": _FieldSpec(lambda value: str(value).strip().lower()),
    "sub_type": _FieldSpec(lambda value: str(value).strip().lower()),
    "subtype": _FieldSpec(lambda value: str(value).strip().lower()),
    "tick_interval": _FieldSpec(float),
    "tick_interval_seconds": _FieldSpec(float),
    "tick_interval_ticks": _FieldSpec(int),
}


def normalize_skill_metadata(
    metadata: Mapping[str, Any] | None,
    *,
    strict: bool = False,
) -> tuple[dict[str, Any], tuple[SkillMetadataIssue, ...]]:
    """Normalize and validate skill-level metadata keys currently used by Combat V2."""

    return _normalize_metadata(
        metadata or {},
        specs=_SKILL_METADATA_SPECS,
        scope="skill_metadata",
        strict=strict,
    )


def normalize_effect_scaling_metadata(
    metadata: Mapping[str, Any] | None,
    *,
    strict: bool = False,
) -> tuple[dict[str, Any], tuple[SkillMetadataIssue, ...]]:
    """Normalize and validate effect-scaling metadata keys currently used by Combat V2."""

    return _normalize_metadata(
        metadata or {},
        specs=_EFFECT_SCALING_SPECS,
        scope="effect_scaling",
        strict=strict,
    )


def _normalize_metadata(
    metadata: Mapping[str, Any],
    *,
    specs: Mapping[str, _FieldSpec],
    scope: str,
    strict: bool,
) -> tuple[dict[str, Any], tuple[SkillMetadataIssue, ...]]:
    normalized: dict[str, Any] = {}
    issues: list[SkillMetadataIssue] = []

    for raw_key, raw_value in sorted(metadata.items(), key=lambda item: _normalize_key(item[0])):
        key = _normalize_key(raw_key)
        if not key or raw_value in (None, ""):
            continue

        field_spec = specs.get(key)
        if field_spec is None:
            issue = SkillMetadataIssue(
                code=f"unknown_{scope}_key",
                key=key,
                message=f"Unknown Combat V2 {scope} key '{key}' was ignored.",
            )
            if strict:
                raise SkillMetadataValidationError(issue.message)
            logger.warning(
                "combat_v2.%s_warning code=%s key=%s message=%s",
                scope,
                issue.code,
                issue.key,
                issue.message,
            )
            issues.append(issue)
            continue

        try:
            coerced = field_spec.coerce(raw_value)
        except (TypeError, ValueError):
            issue = SkillMetadataIssue(
                code=f"invalid_{scope}_value",
                key=key,
                message=f"Combat V2 {scope} key '{key}' had an invalid value and was ignored.",
            )
            logger.warning(
                "combat_v2.%s_warning code=%s key=%s message=%s",
                scope,
                issue.code,
                issue.key,
                issue.message,
            )
            issues.append(issue)
            continue

        if isinstance(coerced, str):
            coerced = coerced.strip()
            if not coerced:
                continue
        normalized[key] = coerced

    return dict(sorted(normalized.items())), tuple(issues)


def _normalize_key(raw: Any) -> str:
    if raw in (None, ""):
        return ""
    return str(raw).strip().lower()


def _coerce_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    raise ValueError("invalid boolean")


__all__ = [
    "SkillMetadataIssue",
    "SkillMetadataValidationError",
    "normalize_effect_scaling_metadata",
    "normalize_skill_metadata",
]
