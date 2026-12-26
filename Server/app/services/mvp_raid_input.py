"""One provisional local Raid boss and a strict adapter for saved hero inputs.

No catalog publishing, ownership, progression or simulation lives here. The
existing full Raid resolver owns all stat formulas and executable abilities.
"""
from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

from app.core.mvp_pulse_catalogue import CATALOGUE_DEFINITIONS
from app.core.mvp_raid_profile import marker
from app.domain.management_health import management_maximum
from app.services.combat_v2.hero_combat_input import (
    RaidProjectionContext, capture_hero_combat_input,
)
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from app.services.combat_v2.raid_profile_contract import RAID_FULL, RaidAdmissionError


BOSS_CODE = "mvp_vault_warden"
CONTENT_REVISION = "mvp-vault-warden-r1"
PRESENTATION_KEY = "raid_boss.oscar_creature_v1"
BOSS_STATS = dict(health=180, stamina=90, defense=10, vision=12,
                  speed=9, agility=8, luck=3, willpower=8)
PULSE_CODES = frozenset(row["skill_code"] for row in CATALOGUE_DEFINITIONS)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def _provenance_metadata(value):
    try:
        return json.loads(value) if isinstance(value, str) else copy.deepcopy(value or {})
    except ValueError as exc:
        raise RaidAdmissionError("INVALID_CAPABILITY_METADATA", "Generated provenance JSON") from exc


def project_saved_hero(hero, context):
    """Keep generated parameters; separate two declared provenance fields.

    These fields are emitted by the accepted pulse generator, not mechanics.
    Only their exact known forms on the three authored generation pulses are
    removed from the detached compiler input. Every other unknown capability
    still reaches the existing strict Raid compiler and fails admission.
    """
    source = capture_hero_combat_input(hero, profile=RAID_FULL).hero.materialize()
    for skill in source.skills:
        if skill.skill_code not in PULSE_CODES or skill.source_type != "GENERATION":
            continue
        if skill.catalog_entry is None:
            raise RaidAdmissionError("REQUIRED_SKILL_UNSUPPORTED", str(skill.id))
        payload = _provenance_metadata(skill.payload_json)
        if isinstance(payload, dict) and "catalog_id" in payload:
            if type(payload["catalog_id"]) is not int or payload["catalog_id"] != skill.catalog_entry.id:
                raise RaidAdmissionError("GENERATED_PROVENANCE_MISMATCH", "catalog_id")
            payload.pop("catalog_id")
            skill.payload_json = json.dumps(payload)
        for effect in skill.effects:
            scaling = _provenance_metadata(effect.effect_scaling_json)
            if isinstance(scaling, dict) and scaling.get("derived_from") == "catalog_power":
                scaling.pop("derived_from")
                effect.effect_scaling_json = json.dumps(scaling)
    captured = capture_hero_combat_input(source, profile=RAID_FULL)
    return resolve_hero_combat(captured, context).to_snapshot()


def boss_combatant():
    """A synthetic, unowned actor; never inserts a player Hero row."""
    stats = SimpleNamespace(**BOSS_STATS)
    source = SimpleNamespace(id=900_000_001, owner_id=900_000_001,
        name="Vault Warden (local)", primary_role="VANGUARD", secondary_role=None,
        stats=stats, hero_generation_level=1, max_hp_override=None,
        current_hp=management_maximum(stats, 1), is_dead=False,
        is_permadead=False, is_deleted=False, is_on_auction=False,
        skills=[], perks=[], equipment_items=[], tags=[])
    raw = resolve_hero_combat(capture_hero_combat_input(source, profile=RAID_FULL),
        RaidProjectionContext(0, None)).to_snapshot().model_dump(mode="json")
    raw.update(combatant_id="local-vault-warden", team_id="b", primary_role="raid_boss")
    raw["snapshot_diagnostics"].update(actor_type="raid_boss",
        canonical_boss_code=BOSS_CODE, presentation_boss_key=PRESENTATION_KEY,
        content_revision=CONTENT_REVISION)
    return raw


def boss_definition(material_snapshot):
    """Canonical publisher input for exactly one explicitly local definition."""
    material = copy.deepcopy(material_snapshot)
    template_id = material.get("template_item_id")
    if type(template_id) is not int or template_id <= 0 or material.get("type") != "material":
        raise ValueError("Existing usable physical material snapshot required")
    policy = dict(local_profile=marker(), content_revision=CONTENT_REVISION,
        description="Provisional local cooperative guardian. Basic attacks only; defeat is nonfatal. No absorption or progression.",
        description_localized={
            "en": "Provisional local cooperative guardian. Basic attacks only; defeat is nonfatal. No absorption or progression.",
            "uk": "Попередній локальний кооперативний вартовий. Лише базові атаки; поразка не є остаточною смертю. Без поглинання та прогресії.",
            "pl": "Tymczasowy lokalny strażnik kooperacyjny. Tylko zwykłe ataki; porażka nie oznacza trwałej śmierci. Bez absorpcji i rozwoju.",
        },
        presentation_boss_key=PRESENTATION_KEY, boss_combatant=boss_combatant(),
        respawn_seconds=86400,
        reward_policy=dict(schema_version=1, version="mvp-raid-material-v1", local_profile=marker(),
            entries=[dict(key="participant_alloy", scope="PERSONAL", effect_type="PHYSICAL_ITEM",
                item_template_id=template_id, quantity=1, min_quantity=1, max_quantity=1,
                guaranteed=True, chance=1, contribution_scaled=False,
                display_name=material["name"], allocation="one_per_distinct_eligible_committed_account")],
            contribution_probability_cap=0.75, local_material=material,
            material_sha256=digest(material)),
        contribution_policy=dict(schema_version=1, version="raid-contribution-v1",
            weights=dict(damage=1.0, healing=0.6, prevented=0.7, control=1.0,
                buff=0.4, tanking=0.25, resurrection=1.0, survival=0.1),
            minimum_share=0.01))
    policy["content_sha256"] = digest(policy)
    return dict(canonical_code=BOSS_CODE, display_name="Vault Warden (local)",
        category="SOLO", max_clans=1, max_heroes=5, current_level=1,
        arena_family="solo", balance_policy_version=CONTENT_REVISION,
        policy_snapshot=policy)

