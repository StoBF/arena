"""Deterministic Combat V2 perk modifier specification and accumulation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping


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

            if not isinstance(raw_value, (int, float)):
                warnings.append(
                    PerkModifierWarning(
                        code="non_numeric_perk_modifier",
                        message=f"Ignoring perk modifier '{key}' because it is not numeric.",
                        hero_id=hero_id,
                        perk_id=_optional_int(getattr(perk, "id", None)),
                        hero_perk_id=_optional_int(getattr(hero_perk, "id", None)),
                    )
                )
                continue

            scaled_value = float(raw_value) * float(level)
            if modifier_type == "flat":
                flat_totals[key] = flat_totals.get(key, 0.0) + scaled_value
                continue

            factor = 1.0 + scaled_value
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
                    )
                )
                continue
            percent_multipliers[key] = percent_multipliers.get(key, 1.0) * factor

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
        result += totals.flat(key)
    for key in percent_keys:
        result *= totals.percent_factor(key)
    return result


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
    "PerkModifierTotals",
    "PerkModifierWarning",
    "apply_modifier_totals",
    "build_perk_modifier_totals",
]
