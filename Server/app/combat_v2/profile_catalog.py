"""Content-addressed publication for combat cards, not a second execution registry.

A release is immutable canonical bytes. References are typed semantic IDs, expanded
to exact dependency revisions at publication. Legacy rows still use their own
compiler and fallback rules; names are never executable identities.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import get_args

from app.services.combat_v2.skill_runtime import SupportedSkillKind
from app.services.combat_v2.perk_modifiers import _SUPPORTED_PERK_MODIFIERS

MODES = frozenset(("one_v_one", "five_v_five", "raid_lock_v1_legacy", "raid_full_hero_v2"))
REFS = {
    "action": {"effect"}, "effect": set(), "modifier": set(),
    "grant": {"action", "grant", "modifier"}, "item": {"grant", "modifier"},
    "set": {"item", "grant", "modifier"}, "recipe": {"item"},
    "drop": {"item", "recipe"}, "boss": {"action", "drop", "grant"},
}
EXECUTORS = frozenset(("active_dodge", "active_guard", "basic_attack", *get_args(SupportedSkillKind)))
ASSESSABLE = frozenset(("active_dodge", "active_guard"))
UNITS = {"sta", "ticks", "cm", "points", "ratio", "count", "seconds"}
PRESENTATION = {
    "basic_attack": ("Базова атака", "Atak podstawowy", "Basic attack"),
    "active_dodge": ("Активне ухилення", "Aktywny unik", "Active dodge"),
    "active_guard": ("Активний блок", "Aktywna garda", "Active guard"),
    "mvp_short_pulse": ("Короткий імпульс", "Krótki impuls", "Short Pulse"),
    "mvp_force_pulse": ("Силовий імпульс", "Impuls siły", "Force Pulse"),
    "mvp_concentrated_pulse": ("Зосереджений імпульс", "Skupiony impuls", "Concentrated Pulse"),
}


def labels(code, fallback=None):
    text = PRESENTATION.get(code)
    if not text:
        if not fallback:
            raise ValueError("CATALOG_LOCALIZATION_REQUIRED")
        text = (fallback,) * 3  # Legacy proper name; never a handler lookup.
    return dict(zip(("uk", "pl", "en"), text))


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def number(value):
    if (type(value) not in (int, float) or abs(value) > 2**53-1
            or not math.isfinite(value)):
        raise ValueError("CATALOG_INVALID_NUMBER")
    return value


@dataclass(frozen=True)
class Publication:
    data: bytes

    @property
    def revision(self):
        return hashlib.sha256(self.data).hexdigest()

    def records(self):
        return json.loads(self.data)


def publish(entries, *, previous: Publication | None = None):
    """Compile a whole revision; no mutable links or implicit revision upgrades."""
    raw, pinned, visiting, aliases = {}, {}, set(), set()
    prior = previous.records() if previous else {}
    for entry in entries:
        obj = json.loads(encode(entry))
        kind, code, major = obj["kind"], obj["code"], obj["major"]
        if (kind not in REFS or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,95}", code)
                or type(major) is not int or major < 1):
            raise ValueError("CATALOG_IDENTITY")
        key = f"{kind}:{code}@{major}"
        if key in raw:
            raise ValueError("CATALOG_DUPLICATE")
        if "legacy_id" in obj:
            alias = (kind, obj["legacy_id"])
            if type(alias[1]) is not int or alias[1] < 1 or alias in aliases:
                raise ValueError("CATALOG_LEGACY_ALIAS")
            aliases.add(alias)
        if set(obj) - {"kind","code","major","labels","modes","refs","legacy_id","executor",
                       "target","assessable","parameters","predicate","modifier","unit"}:
            raise ValueError("CATALOG_UNKNOWN_ATTRIBUTE")
        names = obj.get("labels", {})
        if set(names) != {"uk","pl","en"} or any(not isinstance(n,str) or not n.strip() for n in names.values()):
            raise ValueError("CATALOG_LOCALIZATION_REQUIRED")
        if not obj["modes"] or not set(obj["modes"]) <= MODES:
            raise ValueError("CATALOG_MODE")
        if kind == "action":
            handler = obj.get("executor")
            if handler not in EXECUTORS:
                raise ValueError("CATALOG_HANDLER")
            if obj.get("target") not in {"SELF","SINGLE","AOE"} or (
                    handler in ASSESSABLE and obj["target"] != "SELF"):
                raise ValueError("CATALOG_TARGET")
            if obj.get("assessable") and handler not in ASSESSABLE:
                raise ValueError("CATALOG_NO_EVALUATOR")
        elif any(k in obj for k in ("executor","assessable","target")):
            raise ValueError("CATALOG_ILLEGAL_HANDLER")
        if kind == "grant" and (not obj.get("refs") or obj.get("predicate") not in {"equipped","complete_set","active"}):
            raise ValueError("CATALOG_GRANT")
        if kind == "modifier" and obj.get("modifier") not in _SUPPORTED_PERK_MODIFIERS:
            raise ValueError("CATALOG_MODIFIER")
        if "unit" in obj and obj["unit"] not in UNITS:
            raise ValueError("CATALOG_UNIT")
        for parameter, spec in obj.get("parameters", {}).items():
            if not isinstance(spec, dict) or set(spec) != {"unit", "value"} or spec["unit"] not in UNITS:
                raise ValueError("CATALOG_UNIT")
            value = number(spec["value"])
            if (spec["unit"] in {"ticks","count","sta","cm"} and (type(value) is not int or value < 0)
                    or parameter in {"duration","interval","quantity"} and value <= 0):
                raise ValueError("CATALOG_RANGE")
        semantics = {k:v for k,v in obj.items() if k not in ("labels","parameters","legacy_id")}
        semantics["units"] = {name:spec["unit"] for name,spec in obj.get("parameters", {}).items()}
        if key in prior and prior[key]["semantics"] != digest(semantics):
            raise ValueError("CATALOG_NEW_MAJOR_REQUIRED")
        raw[key] = (obj, digest(semantics))

    def resolve(key):
        if key in visiting:
            raise ValueError("CATALOG_CYCLE")
        if key in pinned:
            return pinned[key]["revision"]
        if key not in raw:
            raise ValueError("CATALOG_MISSING_REFERENCE")
        visiting.add(key)
        obj, semantics = raw[key]
        refs = {}
        for ref in obj.get("refs", []):
            revision = resolve(ref)
            dependency = raw[ref][0]
            if (ref in refs or dependency["kind"] not in REFS[obj["kind"]]
                    or not set(obj["modes"]) <= set(dependency["modes"])):
                raise ValueError("CATALOG_ILLEGAL_REFERENCE")
            refs[ref] = revision
        visiting.remove(key)
        pinned[key] = dict(entry=obj, semantics=semantics, dependencies=refs,
                           parameter_revision=digest(obj.get("parameters", {})),
                           revision=digest([obj, refs]))
        return pinned[key]["revision"]

    for key in sorted(raw):
        resolve(key)
    return Publication(encode(pinned))


def publish_actions(actions):
    # Multiple learned copies of a skill can have independent costs. Publish
    # its identity once and pin each copy's parameters on the holder instead.
    records = {}
    for row in actions:
        if row["executor"] is None:
            continue
        code = row["key"]
        if row["source"] == "skill":
            # Arbitrary legacy codes aren't identifiers in the core namespace.
            code = "skill." + digest([code, row["executor"], row["target"]])
        entry = dict(kind="action", code=code, major=row["semantic_major"], labels=row["labels"],
             executor=row["executor"], modes=row["modes"], target=row["target"],
             assessable=row["assessable"],
             parameters={"cost": {"unit":"sta", "value":row["cost"]},
                         "cooldown": {"unit":"ticks", "value":row["cooldown_ticks"]}})
        if row["source"] == "skill":
            entry["parameters"] = {}
        if code in records and entry != records[code]:
            raise ValueError("CATALOG_DUPLICATE")
        records[code] = entry
        row["capability"] = f"action:{code}@{entry['major']}"
    return publish(records.values())


def published_pulses(definitions):
    """Validate the actual opt-in bootstrap, without auto-installing any content."""
    entries = []
    for skill in definitions:
        code = skill["skill_code"]
        if (skill["skill_family"],skill["target_type"],skill["target_team"],skill["cast_type"]) != (
                "COMBAT", "SINGLE", "ENEMY", "INSTANT") or skill["has_kill_trigger"]:
            raise ValueError("CATALOG_NEW_MAJOR_REQUIRED")
        if skill["power_base"] <= 0 or skill["cooldown_base"] < 0:
            raise ValueError("CATALOG_RANGE")
        metadata = json.loads(skill["metadata_json"])
        if set(metadata) != {"range_cm"}:
            raise ValueError("CATALOG_UNSUPPORTED_MECHANIC")
        identity = "skill." + digest([code,"offensive_single_target","SINGLE"])
        entries.append(dict(kind="action",code=identity,major=1,labels=labels(code),assessable=False,
            executor="offensive_single_target",target="SINGLE",modes=sorted(MODES-{ "raid_lock_v1_legacy" }),
            parameters={"cost":{"unit":"sta","value":skill["stamina_cost_base"]},
                        "cooldown":{"unit":"seconds","value":skill["cooldown_base"]},
                        "range":{"unit":"cm","value":metadata["range_cm"]},
                        "power":{"unit":"points","value":skill["power_base"]}}))
    return publish(entries)
