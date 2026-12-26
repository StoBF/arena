"""Exact, source-typed modifier compiler used only by the precision profile."""
from dataclasses import dataclass
from fractions import Fraction
from collections.abc import Mapping
import json

from app.services.combat_v2.perk_modifiers import _SUPPORTED_PERK_MODIFIERS
from app.services.combat_v2.precision_numeric import (
    PrecisionError, bounded, source_number, integer, ratio, SOURCE_LIMIT,
)


@dataclass(frozen=True)
class ExactPerkTotals:
    flat_totals: dict
    percent_multipliers: dict
    provenance: tuple
    warnings: tuple = ()

    def flat(self, key):
        return self.flat_totals.get(key, Fraction(0))

    def percent_factor(self, key):
        return self.percent_multipliers.get(key, Fraction(1))

    def snapshot_bonus_map(self):
        result = {k: ratio(v) for k, v in self.flat_totals.items() if v}
        result.update({k: ratio(v - 1) for k, v in self.percent_multipliers.items() if v != 1})
        return dict(sorted(result.items()))


def build_exact_perks(rows, *, hero_id):
    ordered = []
    identities = set()
    for row in rows:
        if type(getattr(row, "is_active", True)) is not bool:
            raise PrecisionError("INVALID_PHYSICAL_INPUT", "perk.active")
        if not getattr(row, "is_active", True):
            continue
        identity = (integer(row.perk_id, "perk.id"), integer(row.id, "hero_perk.id"))
        if identity in identities:
            raise PrecisionError("DUPLICATE_SOURCE_IDENTITY", "perk")
        identities.add(identity)
        ordered.append((identity, row))
    flats, percents, provenance = {}, {}, []
    for identity, row in sorted(ordered, key=lambda entry: entry[0]):
        level = integer(row.level, "perk.level", maximum=SOURCE_LIMIT)
        if level < 1 or not isinstance(getattr(getattr(row, "perk", None), "modifiers", None), Mapping):
            raise PrecisionError("INVALID_PHYSICAL_INPUT", "perk.source")
        values = dict(row.perk.modifiers)
        payload = getattr(row, "payload_json", None)
        if payload not in (None, "", {}):
            if isinstance(payload, str):
                try:
                    # Existing JSON deserialization semantics: integer or binary64.
                    payload = json.loads(payload)
                except ValueError:
                    raise PrecisionError("INVALID_PHYSICAL_INPUT", "perk.payload") from None
            if not isinstance(payload, Mapping):
                raise PrecisionError("INVALID_PHYSICAL_INPUT", "perk.payload")
            values.update(payload)
        normalized = set()
        for raw_key, raw in sorted(values.items(), key=lambda item: str(item[0]).strip().lower()):
            key = str(raw_key).strip().lower()
            if key not in _SUPPORTED_PERK_MODIFIERS or key in normalized:
                raise PrecisionError("UNSUPPORTED_CAPABILITY", "perk." + key)
            normalized.add(key)
            exact, origin = source_number(raw, "perk." + key)
            scaled = bounded(exact * level, "perk.level_product")
            if _SUPPORTED_PERK_MODIFIERS[key] == "flat":
                flats[key] = bounded(flats.get(key, Fraction(0)) + scaled, "perk.flat_sum")
            else:
                if 1 + scaled <= 0:
                    raise PrecisionError("INVALID_PHYSICAL_INPUT", "perk.percent_factor")
                percents[key] = bounded(percents.get(key, Fraction(1)) * (1 + scaled), "perk.percent_product")
            provenance.append(dict(perk_id=identity[0], hero_perk_id=identity[1], key=key,
                                   level=str(level), source=origin, scaled=ratio(scaled)))
    return ExactPerkTotals(dict(sorted(flats.items())), dict(sorted(percents.items())), tuple(provenance))


def restore_provenance(records):
    """Strictly round-trip source types and recompute totals; hashes aren't authority."""
    from decimal import Decimal
    from types import SimpleNamespace as NS
    rows = {}
    for record in records:
        if type(record) is not dict or set(record) != {'perk_id','hero_perk_id','key','level','source','scaled'}:
            raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','source fields')
        origin = record['source']
        if type(origin) is not dict or set(origin) != {'kind','source','numerator','denominator'}:
            raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','number fields')
        try:
            if type(origin['source']) is not str or len(origin['source']) > 256:
                raise ValueError()
            parse = {'integer': int, 'exact_decimal': Decimal, 'stored_binary64': float.fromhex}[origin['kind']]
            value = parse(origin['source'])
            exact, restored = source_number(value)
            if restored != origin:
                raise ValueError()
            level = int(record['level'])
            if str(level) != record['level']:
                raise ValueError()
        except (ValueError, TypeError, KeyError, ArithmeticError):
            raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','source encoding') from None
        identity = (integer(record['perk_id'],'perk.id'),integer(record['hero_perk_id'],'hero_perk.id'))
        row = rows.setdefault(identity, NS(perk_id=identity[0],id=identity[1],level=level,perk=NS(modifiers={}),is_active=True))
        if row.level != level or record['key'] in row.perk.modifiers:
            raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','duplicate source')
        row.perk.modifiers[record['key']] = value
    totals = build_exact_perks(list(rows.values()),hero_id=0)
    if list(totals.provenance) != records:
        raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','source order or scaling')
    return totals
