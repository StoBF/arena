"""Combat V2 skill compilation helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from app.database.models.hero import Hero, HeroSkill, HeroSkillEffect
from app.services.combat_v2.runtime_models import CompiledEffect, CompiledSkill
from app.services.combat_v2.skill_metadata_schema import (
    normalize_effect_scaling_metadata,
    normalize_skill_metadata,
)


_RECOGNIZED_PASSIVE_OVERRIDE_KEYS = frozenset(
    {
        "base_power_bonus",
        "cast_time_delta_ticks",
        "cooldown_delta_ticks",
        "radius_bonus_cm",
        "range_bonus_cm",
        "stamina_cost_delta",
    }
)


@dataclass(frozen=True, slots=True)
class SkillCompileWarning:
    """Structured warning emitted while compiling hero skills."""

    code: str
    message: str
    hero_id: int | None = None
    skill_instance_id: int | None = None
    effect_row_id: int | None = None

    def as_text(self) -> str:
        """Return a deterministic string form suitable for snapshot build logs."""

        tags: list[str] = [self.code]
        if self.hero_id is not None:
            tags.append(f"hero={self.hero_id}")
        if self.skill_instance_id is not None:
            tags.append(f"skill={self.skill_instance_id}")
        if self.effect_row_id is not None:
            tags.append(f"effect={self.effect_row_id}")
        return f"[{' '.join(tags)}] {self.message}"


def compile_hero_skills(
    *,
    hero: Hero,
    tick_rate: int,
    passive_context: Mapping[str, Any] | None = None,
    strict_metadata: bool = False,
) -> tuple[list[CompiledSkill], list[SkillCompileWarning]]:
    """Compile every skill on a hero into deterministic runtime definitions."""

    warnings: list[SkillCompileWarning] = []
    compiled_skills: list[CompiledSkill] = []
    skill_rows = sorted(
        list(getattr(hero, "skills", None) or []),
        key=lambda row: (
            int(getattr(row, "slot_index", 0) or 0),
            int(getattr(row, "id", 0) or 0),
            _normalize_code(getattr(row, "skill_code", "")),
        ),
    )

    for skill_row in skill_rows:
        if hasattr(skill_row, "is_active") and not bool(getattr(skill_row, "is_active")):
            warnings.append(
                SkillCompileWarning(
                    code="inactive_skill",
                    message="Skipping inactive HeroSkill row during Combat V2 skill compilation.",
                    hero_id=int(getattr(hero, "id", 0) or 0) or None,
                    skill_instance_id=int(getattr(skill_row, "id", 0) or 0) or None,
                )
            )
            continue
        try:
            compiled, row_warnings = compile_hero_skill(
                hero_skill=skill_row,
                tick_rate=tick_rate,
                hero_id=int(getattr(hero, "id", 0) or 0) or None,
                passive_context=passive_context,
                strict_metadata=strict_metadata,
            )
        except (TypeError, ValueError) as exc:
            warnings.append(
                SkillCompileWarning(
                    code="skill_compile_error",
                    message=str(exc),
                    hero_id=int(getattr(hero, "id", 0) or 0) or None,
                    skill_instance_id=int(getattr(skill_row, "id", 0) or 0) or None,
                )
            )
            continue
        compiled_skills.append(compiled)
        warnings.extend(row_warnings)

    return compiled_skills, warnings


def compile_hero_skill(
    *,
    hero_skill: HeroSkill,
    tick_rate: int,
    hero_id: int | None = None,
    passive_context: Mapping[str, Any] | None = None,
    strict_metadata: bool = False,
) -> tuple[CompiledSkill, list[SkillCompileWarning]]:
    """Compile a single hero skill into the Combat V2 runtime shape."""

    warnings: list[SkillCompileWarning] = []
    catalog = getattr(hero_skill, "catalog_entry", None)
    if catalog is None:
        raise ValueError(
            "Combat V2 skill compilation requires HeroSkill.catalog_entry "
            f"(hero_id={hero_id}, skill_instance_id={getattr(hero_skill, 'id', None)})."
        )

    skill_instance_id = int(getattr(hero_skill, "id", 0) or 0)
    skill_code = _normalize_code(
        getattr(hero_skill, "skill_code", None) or getattr(catalog, "skill_code", None)
    )
    if not skill_code:
        raise ValueError(
            "Combat V2 skill compilation requires a non-empty skill_code "
            f"(hero_id={hero_id}, skill_instance_id={skill_instance_id})."
        )

    catalog_metadata = _parse_json_mapping(
        getattr(catalog, "metadata_json", None),
        warnings=warnings,
        code="invalid_catalog_metadata_json",
        message="Ignoring non-object catalog metadata_json during skill compilation.",
        hero_id=hero_id,
        skill_instance_id=skill_instance_id,
    )
    instance_payload = _parse_json_mapping(
        getattr(hero_skill, "payload_json", None),
        warnings=warnings,
        code="invalid_skill_payload_json",
        message="Ignoring non-object hero skill payload_json during skill compilation.",
        hero_id=hero_id,
        skill_instance_id=skill_instance_id,
    )
    metadata = dict(catalog_metadata)
    metadata.update(instance_payload)
    metadata, metadata_issues = normalize_skill_metadata(metadata, strict=strict_metadata)
    warnings.extend(
        _metadata_issues_as_compile_warnings(
            metadata_issues,
            hero_id=hero_id,
            skill_instance_id=skill_instance_id,
        )
    )

    passive_overrides = _extract_passive_skill_overrides(
        passive_context=passive_context,
        skill_code=skill_code,
    )
    if passive_overrides:
        metadata["passive_overrides"] = dict(sorted(passive_overrides.items()))

    default_duration_ticks = _seconds_to_ticks(
        _prefer_instance_value(
            getattr(hero_skill, "duration_value", None),
            getattr(catalog, "duration_base", None),
        ),
        tick_rate=tick_rate,
    )

    effects: list[CompiledEffect] = []
    raw_effects = sorted(
        list(getattr(hero_skill, "effects", None) or []),
        key=lambda effect: (
            int(getattr(effect, "id", 0) or 0),
            _normalize_code(getattr(effect, "effect_type", "")),
            _normalize_code(getattr(effect, "effect_target", "")),
        ),
    )
    for effect_row in raw_effects:
        compiled_effect, effect_warnings = compile_skill_effect(
            effect=effect_row,
            tick_rate=tick_rate,
            hero_id=hero_id,
            skill_instance_id=skill_instance_id,
            default_duration_ticks=default_duration_ticks,
            strict_metadata=strict_metadata,
        )
        warnings.extend(effect_warnings)
        if compiled_effect is not None:
            effects.append(compiled_effect)

    if not raw_effects:
        fallback_effect = _fallback_effect_from_catalog_power(
            hero_skill=hero_skill,
            catalog=catalog,
            skill_instance_id=skill_instance_id,
        )
        if fallback_effect is not None:
            effects.append(fallback_effect)
            warnings.append(
                SkillCompileWarning(
                    code="skill_missing_effect_rows",
                    message="Skill had no HeroSkillEffect rows; derived damage:health effect from catalog/instance power.",
                    hero_id=hero_id,
                    skill_instance_id=skill_instance_id,
                )
            )
        else:
            warnings.append(
                SkillCompileWarning(
                    code="skill_missing_effect_rows",
                    message="Skill compiled without HeroSkillEffect rows; effects=[] retained intentionally.",
                    hero_id=hero_id,
                    skill_instance_id=skill_instance_id,
                )
            )
    elif not effects:
        warnings.append(
            SkillCompileWarning(
                code="skill_effects_all_dropped",
                message="All effect rows were invalid after normalization; effects=[] retained intentionally.",
                hero_id=hero_id,
                skill_instance_id=skill_instance_id,
            )
        )

    base_power = _coerce_int(
        _prefer_instance_value(
            getattr(hero_skill, "power_value", None),
            getattr(catalog, "power_base", None),
        ),
        default=0,
    )
    if effects and base_power <= 0:
        base_power = max(int(round(effect.magnitude)) for effect in effects)

    cast_time_ticks = _extract_ticks(
        metadata,
        tick_rate=tick_rate,
        tick_keys=("cast_time_ticks",),
        second_keys=("cast_time_seconds", "cast_time"),
    )
    cooldown_ticks = _seconds_to_ticks(
        _prefer_instance_value(
            getattr(hero_skill, "cooldown_value", None),
            getattr(catalog, "cooldown_base", None),
        ),
        tick_rate=tick_rate,
    )
    stamina_cost = _coerce_int(
        _prefer_instance_value(
            getattr(hero_skill, "stamina_cost_value", None),
            getattr(catalog, "stamina_cost_base", None),
        ),
        default=0,
    )
    radius_cm = _distance_to_cm(
        _prefer_instance_value(
            getattr(hero_skill, "radius_value", None),
            getattr(catalog, "radius_base", None),
        )
    )
    range_cm = _extract_range_cm(metadata)

    if passive_overrides:
        base_power += _coerce_int(passive_overrides.get("base_power_bonus"), default=0)
        cast_time_ticks = max(
            0,
            cast_time_ticks + _coerce_int(passive_overrides.get("cast_time_delta_ticks"), default=0),
        )
        cooldown_ticks = max(
            0,
            cooldown_ticks + _coerce_int(passive_overrides.get("cooldown_delta_ticks"), default=0),
        )
        radius_cm = max(
            0,
            radius_cm + _coerce_int(passive_overrides.get("radius_bonus_cm"), default=0),
        )
        range_cm = max(
            0,
            range_cm + _coerce_int(passive_overrides.get("range_bonus_cm"), default=0),
        )
        stamina_cost = max(
            0,
            stamina_cost + _coerce_int(passive_overrides.get("stamina_cost_delta"), default=0),
        )

    metadata.setdefault("duration_ticks", default_duration_ticks)
    metadata.setdefault("generation_level", int(getattr(hero_skill, "generation_level", 1) or 1))
    metadata.setdefault(
        "cost_generation_level",
        int(getattr(hero_skill, "cost_generation_level", 1) or 1),
    )
    metadata.setdefault("upgrade_count", int(getattr(hero_skill, "upgrade_count", 0) or 0))
    metadata.setdefault("is_signature", bool(getattr(hero_skill, "is_signature", False)))
    metadata.setdefault("has_kill_trigger", bool(getattr(catalog, "has_kill_trigger", False)))
    metadata = dict(sorted(metadata.items()))

    compiled = CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=int(getattr(catalog, "id", 0) or 0),
        skill_code=skill_code,
        name=_clean_display_text(getattr(catalog, "display_name", None), fallback=skill_code),
        family=_normalize_enum_text(getattr(catalog, "skill_family", None), fallback="COMBAT"),
        slot_index=int(getattr(hero_skill, "slot_index", 0) or 0),
        source_type=_normalize_enum_text(
            getattr(hero_skill, "source_type", None),
            fallback="GENERATION",
        ),
        target_type=_normalize_enum_text(getattr(catalog, "target_type", None), fallback="SINGLE"),
        target_team=_normalize_enum_text(getattr(catalog, "target_team", None), fallback="ENEMY"),
        cast_type=_normalize_enum_text(getattr(catalog, "cast_type", None), fallback="INSTANT"),
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=cooldown_ticks,
        stamina_cost=max(0, stamina_cost),
        range_cm=range_cm,
        radius_cm=radius_cm,
        requires_vision=bool(getattr(catalog, "requires_vision", True)),
        interruptible=bool(getattr(catalog, "is_interruptible", True)),
        redirectable=bool(getattr(catalog, "is_redirectable", False)),
        control_tier=_coerce_optional_int(getattr(catalog, "control_tier", None)),
        base_power=base_power,
        effects=effects,
        metadata=metadata,
    )
    return compiled, warnings


def compile_skill_effect(
    *,
    effect: HeroSkillEffect,
    tick_rate: int,
    hero_id: int | None = None,
    skill_instance_id: int | None = None,
    default_duration_ticks: int = 0,
    strict_metadata: bool = False,
) -> tuple[CompiledEffect | None, list[SkillCompileWarning]]:
    """Compile a single HeroSkillEffect into a deterministic effect definition."""

    warnings: list[SkillCompileWarning] = []
    effect_row_id = int(getattr(effect, "id", 0) or 0) or None
    effect_type = _normalize_code(getattr(effect, "effect_type", None))
    effect_target = _normalize_code(getattr(effect, "effect_target", None))
    if not effect_type or not effect_target:
        warnings.append(
            SkillCompileWarning(
                code="invalid_skill_effect_row",
                message="Dropping HeroSkillEffect with blank effect_type or effect_target.",
                hero_id=hero_id,
                skill_instance_id=skill_instance_id,
                effect_row_id=effect_row_id,
            )
        )
        return None, warnings

    scaling = _parse_json_mapping(
        getattr(effect, "effect_scaling_json", None),
        warnings=warnings,
        code="invalid_effect_scaling_json",
        message="Ignoring non-object effect_scaling_json during skill compilation.",
        hero_id=hero_id,
        skill_instance_id=skill_instance_id,
        effect_row_id=effect_row_id,
    )
    scaling, scaling_issues = normalize_effect_scaling_metadata(scaling, strict=strict_metadata)
    warnings.extend(
        _metadata_issues_as_compile_warnings(
            scaling_issues,
            hero_id=hero_id,
            skill_instance_id=skill_instance_id,
            effect_row_id=effect_row_id,
        )
    )
    duration_ticks = _extract_ticks(
        scaling,
        tick_rate=tick_rate,
        tick_keys=("duration_ticks",),
        second_keys=("duration_seconds", "duration"),
        default=default_duration_ticks,
    )
    tick_interval_ticks = _extract_ticks(
        scaling,
        tick_rate=tick_rate,
        tick_keys=("tick_interval_ticks",),
        second_keys=("tick_interval_seconds", "tick_interval"),
        default=0,
    )
    max_stacks = max(1, _coerce_int(scaling.get("max_stacks"), default=1))
    stack_policy = _normalize_stack_policy(scaling.get("stack_policy"))
    payload = {
        key: value
        for key, value in scaling.items()
        if key
        not in {
            "duration",
            "duration_seconds",
            "duration_ticks",
            "tick_interval",
            "tick_interval_seconds",
            "tick_interval_ticks",
            "max_stacks",
            "stack_policy",
        }
    }

    compiled = CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=float(getattr(effect, "effect_value", 0.0) or 0.0),
        duration_ticks=max(0, duration_ticks),
        tick_interval_ticks=tick_interval_ticks if tick_interval_ticks > 0 else None,
        max_stacks=max_stacks,
        stack_policy=stack_policy,
        payload=dict(sorted(payload.items())),
    )
    return compiled, warnings


def _parse_json_mapping(
    raw: Any,
    *,
    warnings: list[SkillCompileWarning],
    code: str,
    message: str,
    hero_id: int | None,
    skill_instance_id: int | None,
    effect_row_id: int | None = None,
) -> dict[str, Any]:
    if raw in (None, "", {}):
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str):
        warnings.append(
            SkillCompileWarning(
                code=code,
                message=message,
                hero_id=hero_id,
                skill_instance_id=skill_instance_id,
                effect_row_id=effect_row_id,
            )
        )
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        warnings.append(
            SkillCompileWarning(
                code=code,
                message=message,
                hero_id=hero_id,
                skill_instance_id=skill_instance_id,
                effect_row_id=effect_row_id,
            )
        )
        return {}
    if isinstance(parsed, Mapping):
        return dict(parsed)
    warnings.append(
        SkillCompileWarning(
            code=code,
            message=message,
            hero_id=hero_id,
            skill_instance_id=skill_instance_id,
            effect_row_id=effect_row_id,
        )
    )
    return {}


def _fallback_effect_from_catalog_power(
    *,
    hero_skill: HeroSkill,
    catalog,
    skill_instance_id: int,
) -> CompiledEffect | None:
    target_team = _normalize_enum_text(getattr(catalog, "target_team", None), fallback="ENEMY")
    target_type = _normalize_enum_text(getattr(catalog, "target_type", None), fallback="SINGLE")
    family = _normalize_enum_text(getattr(catalog, "skill_family", None), fallback="COMBAT")
    if target_team != "ENEMY" or target_type not in {"SINGLE", "AOE"}:
        return None
    if family not in {"COMBAT", "CONTROL", "DEBUFF"}:
        return None
    magnitude = _coerce_int(
        _prefer_instance_value(
            getattr(hero_skill, "power_value", None),
            getattr(catalog, "power_base", None),
        ),
        default=0,
    )
    if magnitude <= 0:
        return None
    return CompiledEffect(
        effect_row_id=None,
        effect_type="damage",
        effect_target="health",
        magnitude=float(magnitude),
        duration_ticks=0,
        tick_interval_ticks=None,
        max_stacks=1,
        stack_policy="refresh",
        payload={"derived_from": "catalog_power", "source_skill_id": int(skill_instance_id)},
    )


def _extract_passive_skill_overrides(
    *,
    passive_context: Mapping[str, Any] | None,
    skill_code: str,
) -> dict[str, Any]:
    if not isinstance(passive_context, Mapping):
        return {}
    raw_overrides = passive_context.get("skill_overrides")
    if not isinstance(raw_overrides, Mapping):
        return {}
    scoped = raw_overrides.get(skill_code) or raw_overrides.get("*")
    if not isinstance(scoped, Mapping):
        return {}
    normalized: dict[str, Any] = {}
    for key, value in scoped.items():
        norm_key = _normalize_code(key)
        if norm_key in _RECOGNIZED_PASSIVE_OVERRIDE_KEYS and isinstance(value, (int, float)):
            normalized[norm_key] = value
    return normalized


def _metadata_issues_as_compile_warnings(
    issues,
    *,
    hero_id: int | None,
    skill_instance_id: int | None,
    effect_row_id: int | None = None,
) -> list[SkillCompileWarning]:
    return [
        SkillCompileWarning(
            code=str(issue.code),
            message=str(issue.message),
            hero_id=hero_id,
            skill_instance_id=skill_instance_id,
            effect_row_id=effect_row_id,
        )
        for issue in issues
    ]


def _prefer_instance_value(instance_value: Any, fallback_value: Any) -> Any:
    if instance_value not in (None, "", 0, 0.0):
        return instance_value
    return fallback_value


def _normalize_code(raw: Any) -> str:
    if raw is None:
        return ""
    return str(raw).strip().lower()


def _normalize_enum_text(raw: Any, *, fallback: str) -> str:
    if raw is None:
        return fallback
    value = raw.value if hasattr(raw, "value") else raw
    text = str(value).strip().upper()
    return text or fallback


def _clean_display_text(raw: Any, *, fallback: str) -> str:
    text = str(raw).strip() if raw not in (None, "") else ""
    return text or fallback


def _seconds_to_ticks(raw: Any, *, tick_rate: int) -> int:
    try:
        seconds = float(raw or 0.0)
    except (TypeError, ValueError):
        return 0
    if seconds <= 0.0:
        return 0
    return max(0, int(round(seconds * float(tick_rate))))


def _distance_to_cm(raw: Any) -> int:
    try:
        distance = float(raw or 0.0)
    except (TypeError, ValueError):
        return 0
    if distance <= 0.0:
        return 0
    return max(0, int(round(distance * 100.0)))


def _extract_ticks(
    data: Mapping[str, Any],
    *,
    tick_rate: int,
    tick_keys: tuple[str, ...],
    second_keys: tuple[str, ...],
    default: int = 0,
) -> int:
    for key in tick_keys:
        if key in data:
            return max(0, _coerce_int(data.get(key), default=default))
    for key in second_keys:
        if key in data:
            return _seconds_to_ticks(data.get(key), tick_rate=tick_rate)
    return max(0, default)


def _extract_range_cm(data: Mapping[str, Any]) -> int:
    for key in ("range_cm", "cast_range_cm"):
        if key in data:
            return max(0, _coerce_int(data.get(key), default=0))
    for key in ("range_m", "range_meters", "range", "cast_range", "cast_range_m"):
        if key in data:
            return _distance_to_cm(data.get(key))
    return 0


def _normalize_stack_policy(raw: Any) -> str:
    policy = _normalize_code(raw)
    if policy in {"refresh", "stack", "replace_stronger", "unique_source"}:
        return policy
    return "refresh"


def _coerce_int(raw: Any, *, default: int) -> int:
    try:
        return int(round(float(raw)))
    except (TypeError, ValueError):
        return default


def _coerce_optional_int(raw: Any) -> int | None:
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


__all__ = [
    "SkillCompileWarning",
    "compile_hero_skill",
    "compile_hero_skills",
    "compile_skill_effect",
]
