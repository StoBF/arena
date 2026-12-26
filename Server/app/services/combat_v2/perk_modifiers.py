"""Deterministic Combat V2 perk modifier specification and accumulation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Literal, Mapping, TypeVar


PerkModifierType = Literal["flat", "percent"]

_SUPPORTED_PERK_MODIFIERS: dict[str, PerkModifierType] = {
    "health": "flat",
    "stamina": "flat",
    "defense": "flat",
    "vision": "flat",
    "speed": "flat",
    "agility": "flat",
    "luck": "flat",
    "willpower": "flat",
    "health_pct": "percent",
    "stamina_pct": "percent",
    "defense_pct": "percent",
    "vision_pct": "percent",
    "speed_pct": "percent",
    "agility_pct": "percent",
    "luck_pct": "percent",
    "willpower_pct": "percent",
    "max_hp": "flat",
    "hp": "flat",
    "max_hp_pct": "percent",
    "knockdown_power_pct": "percent",
    "knockdown_threshold_reduction": "flat",
    "knockdown_threshold": "flat",
    "knockdown_resistance_pct": "percent",
    "downed_duration_pct": "percent",
    "get_up_speed_pct": "percent",
    "knockdown_immunity_ticks": "flat",
    "wall_impact_amplification_pct": "percent",
    "impact_power": "flat",
    "impact_resistance": "flat",
    "impact_power_pct": "percent",
    "impact_resistance_pct": "percent",
    "knockback_pct": "percent",
    "knockback_received_pct": "percent",
    "stagger_duration_pct": "percent",
    "stagger_received_pct": "percent",
    "cast_interrupt_threshold": "flat",
    "cast_interrupt_power": "flat",
    "attack": "flat",
    "attack_pct": "percent",
}


@dataclass(frozen=True, slots=True)
class PerkModifierWarning:
    """Structured warning for ignored or malformed Combat V2 perk modifiers."""

    code: str
    message: str
    hero_id: int | None = None
    perk_id: int | None = None
    hero_perk_id: int | None = None
    modifier_key: str | None = None
    stage: str | None = None

    def as_text(self) -> str:
        tags: list[str] = [self.code]
        if self.hero_id is not None:
            tags.append(f"hero={self.hero_id}")
        if self.perk_id is not None:
            tags.append(f"perk={self.perk_id}")
        if self.hero_perk_id is not None:
            tags.append(f"hero_perk={self.hero_perk_id}")
        return f"[{' '.join(tags)}] {self.message}"


@dataclass(frozen=True, slots=True)
class PerkModifierTotals:
    """Deterministic accumulated perk modifier totals."""

    flat_totals: dict[str, float]
    percent_multipliers: dict[str, float]
    warnings: tuple[PerkModifierWarning, ...] = ()

    def flat(self, key: str) -> float:
        return float(self.flat_totals.get(key, 0.0) or 0.0)

    def percent_factor(self, key: str) -> float:
        return float(self.percent_multipliers.get(key, 1.0) or 1.0)

    def snapshot_bonus_map(self) -> dict[str, float]:
        out = {key: float(value) for key, value in self.flat_totals.items() if float(value)}
        for key, multiplier in self.percent_multipliers.items():
            pct_value = float(multiplier) - 1.0
            if pct_value:
                out[key] = pct_value
        return dict(sorted(out.items()))


class PerkModifierNumericError(ValueError):
    """Internal numeric rejection; never includes raw catalog values."""

    def __init__(self, code: str, stage: str):
        self.code = code
        self.stage = stage
        super().__init__(f"{code} at {stage}")


def _finite(value: float, *, stage: str) -> float:
    if not math.isfinite(value):
        raise PerkModifierNumericError("nonfinite_computed_perk_modifier", stage)
    return value


def _scaled_modifier(raw: Any, level: int) -> float:
    # Keep the production int/float contract: no string/Decimal coercion.
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise PerkModifierNumericError("non_numeric_perk_modifier", "input")
    try:
        value = float(raw)
        if not math.isfinite(value):
            raise PerkModifierNumericError("nonfinite_perk_modifier", "input")
        numeric_level = float(level)
    except (OverflowError, TypeError, ValueError) as error:
        if isinstance(error, PerkModifierNumericError):
            raise
        raise PerkModifierNumericError("invalid_perk_modifier_conversion", "conversion") from None
    return _finite(value * numeric_level, stage="level_scaling")


def _numeric_warning(error: PerkModifierNumericError, key: str, **identity: Any) -> PerkModifierWarning:
    return PerkModifierWarning(
        code=error.code, modifier_key=key, stage=error.stage,
        message=f"Ignoring perk modifier '{key}': {error.code} at {error.stage}.",
        **identity,
    )


def build_perk_modifier_totals(
    hero_perks: Iterable[Any],
    *,
    hero_id: int,
) -> PerkModifierTotals:
    """Normalize and accumulate all active perk modifiers for one hero."""

    warnings: list[PerkModifierWarning] = []
    flat_totals: dict[str, float] = {}
    percent_multipliers: dict[str, float] = {}

    ordered_hero_perks = sorted(
        list(hero_perks),
        key=lambda row: (
            int(getattr(row, "perk_id", 0) or 0),
            int(getattr(row, "id", 0) or 0),
        ),
    )

    for hero_perk in ordered_hero_perks:
        if not bool(getattr(hero_perk, "is_active", True)):
            continue

        perk = getattr(hero_perk, "perk", None)
        if perk is None:
            warnings.append(
                PerkModifierWarning(
                    code="missing_perk_relationship",
                    message="Ignoring HeroPerk row without joined Perk.",
                    hero_id=hero_id,
                    hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
                )
            )
            continue

        raw_modifiers: dict[str, Any] = {}
        perk_modifiers = getattr(perk, "modifiers", None)
        if isinstance(perk_modifiers, Mapping):
            raw_modifiers.update(dict(perk_modifiers))

        payload_overrides = _parse_json_mapping(
            getattr(hero_perk, "payload_json", None),
            hero_id=hero_id,
            perk_id=_optional_int(getattr(perk, "id", None)),
            hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
            warnings=warnings,
        )
        raw_modifiers.update(payload_overrides)

        level = max(1, int(getattr(hero_perk, "level", 1) or 1))
        for raw_key, raw_value in sorted(raw_modifiers.items(), key=lambda item: _normalize_key(item[0])):
            key = _normalize_key(raw_key)
            modifier_type = _SUPPORTED_PERK_MODIFIERS.get(key)
            if modifier_type is None:
                warnings.append(
                    PerkModifierWarning(
                        code="unknown_perk_modifier",
                        message=f"Ignoring unsupported perk modifier '{key}'.",
                        hero_id=hero_id,
                        perk_id=_optional_int(getattr(perk, "id", None)),
                        hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
                    )
                )
                continue

            try:
                scaled_value = _scaled_modifier(raw_value, level)
                if modifier_type == "flat":
                    candidate = _finite(flat_totals.get(key, 0.0) + scaled_value, stage="flat_aggregation")
                else:
                    factor = _finite(1.0 + scaled_value, stage="percent_factor")
                    # Preserve the existing nonpositive-factor rejection before
                    # attempting aggregation (which could itself overflow).
                    if factor > 0.0:
                        candidate = _finite(percent_multipliers.get(key, 1.0) * factor, stage="percent_aggregation")
            except PerkModifierNumericError as error:
                warnings.append(
                    _numeric_warning(
                        error, key,
                        hero_id=hero_id,
                        perk_id=_optional_int(getattr(perk, "id", None)),
                        hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
                    )
                )
                continue

            if modifier_type == "flat":
                flat_totals[key] = candidate
                continue

            if factor <= 0.0:
                warnings.append(
                    PerkModifierWarning(
                        code="invalid_percent_perk_modifier",
                        message=(
                            f"Ignoring perk modifier '{key}' because its percent factor "
                            f"would be non-positive ({scaled_value})."
                        ),
                        hero_id=hero_id,
                        perk_id=_optional_int(getattr(perk, "id", None)),
                        hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
                        modifier_key=key,
                        stage="percent_factor",
                    )
                )
                continue
            percent_multipliers[key] = candidate

    return PerkModifierTotals(
        flat_totals=dict(sorted(flat_totals.items())),
        percent_multipliers=dict(sorted(percent_multipliers.items())),
        warnings=tuple(warnings),
    )


def apply_modifier_totals(
    base_value: float,
    *,
    totals: PerkModifierTotals,
    flat_keys: Iterable[str] = (),
    percent_keys: Iterable[str] = (),
) -> float:
    """Apply perk flats first, then explicit percent multipliers."""

    result = float(base_value)
    for key in flat_keys:
        result = _finite(result + totals.flat(key), stage="snapshot_application")
    for key in percent_keys:
        result = _finite(result * totals.percent_factor(key), stage="snapshot_application")
    return result


_Resolved = TypeVar("_Resolved")


def resolve_perk_modifier_totals(
    totals: PerkModifierTotals,
    *,
    evaluate: Callable[[PerkModifierTotals], _Resolved],
    hero_id: int,
) -> tuple[PerkModifierTotals, _Resolved]:
    """Reject totals that overflow the existing snapshot formulas, without caps.

    Evaluate the complete map first: safe final results (including cancellation)
    keep exactly their old arithmetic. Only on numeric failure, admit aggregate
    keys in lexical order against the same formulas. Rejected keys retain a
    warning; independent safe bonuses survive. The base hero must itself work.
    """
    try:
        return totals, evaluate(totals)
    except (OverflowError, PerkModifierNumericError):
        pass

    accepted = PerkModifierTotals({}, {}, totals.warnings)
    result = evaluate(accepted)  # Never hide invalid base/equipment data.
    warnings = list(totals.warnings)
    for key in sorted(totals.flat_totals.keys() | totals.percent_multipliers.keys()):
        flat = dict(accepted.flat_totals)
        percent = dict(accepted.percent_multipliers)
        if key in totals.flat_totals:
            flat[key] = totals.flat_totals[key]
        else:
            percent[key] = totals.percent_multipliers[key]
        candidate = PerkModifierTotals(flat, percent)
        try:
            candidate_result = evaluate(candidate)
        except (OverflowError, PerkModifierNumericError):
            warnings.append(_numeric_warning(
                PerkModifierNumericError("nonfinite_computed_perk_modifier", "snapshot_application"),
                key, hero_id=hero_id,
            ))
            continue
        accepted, result = candidate, candidate_result
    return PerkModifierTotals(accepted.flat_totals, accepted.percent_multipliers, tuple(warnings)), result


def _parse_json_mapping(
    raw: Any,
    *,
    hero_id: int,
    perk_id: int | None,
    hero_perk_id: int | None,
    warnings: list[PerkModifierWarning],
) -> dict[str, Any]:
    if raw in (None, "", {}):
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str):
        warnings.append(
            PerkModifierWarning(
                code="invalid_perk_payload_json",
                message="Ignoring non-string perk payload_json.",
                hero_id=hero_id,
                perk_id=perk_id,
                hero_perk_id=hero_perk_id,
            )
        )
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        warnings.append(
            PerkModifierWarning(
                code="invalid_perk_payload_json",
                message="Ignoring malformed perk payload_json.",
                hero_id=hero_id,
                perk_id=perk_id,
                hero_perk_id=hero_perk_id,
            )
        )
        return {}
    if isinstance(parsed, Mapping):
        return dict(parsed)
    warnings.append(
        PerkModifierWarning(
            code="invalid_perk_payload_json",
            message="Ignoring perk payload_json because it is not an object.",
            hero_id=hero_id,
            perk_id=perk_id,
            hero_perk_id=hero_perk_id,
        )
    )
    return {}


def _normalize_key(raw: Any) -> str:
    return str(raw).strip().lower() if raw not in (None, "") else ""


def _optional_int(raw: Any) -> int | None:
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


__all__ = [
    "PerkModifierNumericError",
    "PerkModifierTotals",
    "PerkModifierWarning",
    "apply_modifier_totals",
    "build_perk_modifier_totals",
    "resolve_perk_modifier_totals",
]
