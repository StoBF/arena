"""Pure legacy hero resolution; no ORM, session, clock or catalog reads.

Profile selection is internal. Existing snapshot serialization stays unchanged.
The PvP compiler/numeric stages intentionally preserve distinct legacy stat views.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.core.derived_stats import compute_derived_for_hero
from app.core.item_stat_map import equipment_stat_totals
from app.services.combat_v2.anatomy_policy import healthy_state
from app.services.combat_v2.hero_combat_input import (
    FrozenMap, HeroCombatInput, PVP_LEGACY, RAID_LEGACY,
    PvpProjectionContext, RaidProjectionContext, freeze, thaw,
)
from app.services.combat_v2.perk_modifiers import (
    PerkModifierNumericError, apply_modifier_totals,
    build_perk_modifier_totals, resolve_perk_modifier_totals,
)
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.stat_coupling import (
    BASIC_MELEE_ATTACK_RANGE_CM, compute_attack_power, compute_basic_attack_interval_ticks,
    compute_move_speed_cm_per_tick, compute_vision_range_cm,
)


class CombatSnapshotBuildError(RuntimeError):
    """Raised when Combat V2 cannot produce a valid initial battle snapshot."""


_CORE_STAT_KEYS = (
    "health",
    "stamina",
    "defense",
    "vision",
    "speed",
    "agility",
    "luck",
    "willpower",
)
_ROLE_BASIC_RANGE_CM = {
    "VANGUARD": BASIC_MELEE_ATTACK_RANGE_CM,
    "STRIKER": BASIC_MELEE_ATTACK_RANGE_CM,
    "CONTROLLER": BASIC_MELEE_ATTACK_RANGE_CM,
    "SUPPORT": BASIC_MELEE_ATTACK_RANGE_CM,
    "TRANSFER": BASIC_MELEE_ATTACK_RANGE_CM,
}
_ROLE_PREFERRED_RANGE_CM = {
    "VANGUARD": 180,
    "STRIKER": 220,
    "CONTROLLER": 650,
    "SUPPORT": 700,
    "TRANSFER": 500,
}


class LegacyPvpProjection:
    """Legacy numeric/compiler projection shared by the service facade and resolver."""

    def _project_pvp(self, *, hero: Any, context: PvpProjectionContext, build_warnings: list[str]) -> CombatantSnapshot:
        order = thaw(context.order)
        team_id, slot_index = context.team_id, context.slot_index
        team_directive = context.team_directive.materialize()
        if hero.stats is None:
            raise CombatSnapshotBuildError(
                f"Hero {hero.id} is missing HeroStats and cannot join Combat V2."
            )

        from app.services.combat_v2.hit_location_runtime import equipment_coverage
        equipment_bonus = self._sorted_int_map(equipment_stat_totals(hero.equipment_items or []))
        perk_modifiers = build_perk_modifier_totals(hero.perks or [], hero_id=int(hero.id))
        perk_modifiers, numeric = resolve_perk_modifier_totals(
            perk_modifiers, hero_id=int(hero.id),
            evaluate=lambda totals: self._compute_perk_snapshot_values(
                hero=hero, equipment_bonus=equipment_bonus, perk_modifiers=totals,
            ),
        )
        build_warnings.extend(warning.as_text() for warning in perk_modifiers.warnings)
        derived, max_hp, move_speed, attack_power, basic_attack_interval_ticks, vision_range_cm = numeric
        base_role = self._normalize_role(getattr(hero, "primary_role", None))
        secondary_role = self._normalize_role(getattr(hero, "secondary_role", None), allow_none=True)

        compiled_skills, skill_warnings = compile_hero_skills(
            hero=hero,
            tick_rate=context.tick_rate,
        )
        build_warnings.extend(warning.as_text() for warning in skill_warnings)
        skill_compile_errors = [warning.as_text() for warning in skill_warnings]
        skill_compile_codes = [warning.code for warning in skill_warnings]
        role_preferred_range_cm = self._default_preferred_range_cm(base_role)
        basic_attack_range_cm = self._default_basic_range_cm(base_role)
        preferred_range = self._effective_preferred_range(
            role_preferred_range_cm=role_preferred_range_cm,
            basic_attack_range_cm=basic_attack_range_cm,
            skills=compiled_skills,
        )
        preferred_range_reason = self._preferred_range_reason(
            role_preferred_range_cm=role_preferred_range_cm,
            effective_preferred_range_cm=preferred_range,
            basic_attack_range_cm=basic_attack_range_cm,
            skills=compiled_skills,
        )
        has_ranged_action = self._has_ranged_action(
            basic_attack_range_cm=basic_attack_range_cm,
            skills=compiled_skills,
        )
        has_melee_action = basic_attack_range_cm > 0

        spawn = context.spawn
        starting_stamina = int(hero.stats.stamina or 0)

        if order is None:
            build_warnings.append(
                f"[missing_hero_order hero={hero.id}] No HeroOrder row found; using default attack/basic_attack order."
            )
        hero_order_loaded = order is not None
        active_perks = [perk for perk in list(hero.perks or []) if bool(getattr(perk, "is_active", True))]
        perk_compile_errors = [warning.as_text() for warning in perk_modifiers.warnings]

        return CombatantSnapshot(
            **healthy_state(),
            combatant_id=context.combatant_id,
            hero_id=int(hero.id),
            user_id=int(hero.owner_id),
            team_id=team_id,
            slot_index=slot_index,
            display_name=str(hero.name).strip(),
            primary_role=base_role,
            secondary_role=secondary_role,
            health_base=int(hero.stats.health or 0),
            stamina_base=int(hero.stats.stamina or 0),
            defense_base=int(hero.stats.defense or 0),
            vision_base=int(hero.stats.vision or 0),
            speed_base=int(hero.stats.speed or 0),
            agility_base=int(hero.stats.agility or 0),
            luck_base=int(hero.stats.luck or 0),
            willpower_base=int(hero.stats.willpower or 0),
            equipment_coverage=equipment_coverage(hero.equipment_items or []),
            equipment_bonus=equipment_bonus,
            perk_bonus=perk_modifiers.snapshot_bonus_map(),
            max_hp=max_hp,
            starting_hp=max_hp,
            starting_stamina=starting_stamina,
            accuracy=int(derived.accuracy),
            evasion=int(derived.evasion),
            critical_chance_pct=float(derived.critical_chance),
            critical_resistance_pct=float(derived.critical_resistance),
            armor_efficiency=float(derived.armor_efficiency),
            trauma_resistance_pct=float(derived.trauma_resistance),
            recovery_speed=float(derived.recovery_speed),
            initiative=int(derived.initiative),
            vision_range_cm=int(vision_range_cm),
            attack_power=attack_power,
            move_speed_cm_per_tick=move_speed,
            basic_attack_range_cm=basic_attack_range_cm,
            basic_attack_interval_ticks=basic_attack_interval_ticks,
            preferred_range_cm=preferred_range,
            occupancy_radius_cm=60,
            spawn_x_cm=spawn.x_cm,
            spawn_z_cm=spawn.z_cm,
            spawn_facing_deg=spawn.facing_deg,
            order_stance=self._normalize_order_stance(order),
            order_primary_action=self._normalize_order_primary_action(order),
            order_primary_target=self._normalize_optional_text(order.primary_target if order else None),
            order_fallback_rule=self._normalize_optional_text(order.fallback_rule if order else None),
            order_reactive_trigger=self._normalize_optional_text(order.reactive_trigger if order else None),
            team_directive=dict(team_directive),
            trust_by_ally_combatant_id=context.trust_by_ally.materialize(),
            tag_codes=self._normalize_tag_codes(hero.tags or []),
            passive_modifiers=self._build_passive_modifiers(hero=hero),
            skills=compiled_skills,
            snapshot_diagnostics={
                "hero_id": int(hero.id),
                "combatant_id": context.combatant_id,
                "loadout_source": self._loadout_source(hero),
                "skills_loaded": [
                    {
                        "skill_id": int(skill.skill_instance_id),
                        "skill_code": skill.skill_code,
                        "skill_name": skill.name,
                        "range_cm": int(skill.range_cm),
                        "target_team": skill.target_team,
                        "cast_type": skill.cast_type,
                        "effect_count": len(skill.effects),
                    }
                    for skill in compiled_skills
                ],
                "skills_expected_from_catalog": [
                    {
                        "skill_id": int(getattr(skill, "id", 0) or 0),
                        "skill_code": str(getattr(skill, "skill_code", "") or ""),
                        "catalog_loaded": getattr(skill, "catalog_entry", None) is not None,
                        "source_type": self._enum_text(getattr(skill, "source_type", None)),
                        "active": self._skill_row_active(skill),
                        "effect_rows": len(list(getattr(skill, "effects", None) or [])),
                    }
                    for skill in sorted(
                        list(hero.skills or []),
                        key=lambda item: (
                            int(getattr(item, "slot_index", 0) or 0),
                            int(getattr(item, "id", 0) or 0),
                        ),
                    )
                ],
                "skill_load_failure_reasons": self._skill_load_failure_reasons(
                    hero=hero,
                    compiled_skill_count=len(compiled_skills),
                    skill_compile_errors=skill_compile_errors,
                    skill_compile_codes=skill_compile_codes,
                ),
                "skills_compile_errors": skill_compile_errors,
                "perks_loaded": [
                    {
                        "hero_perk_id": int(getattr(hero_perk, "id", 0) or 0),
                        "perk_id": int(getattr(hero_perk, "perk_id", 0) or 0),
                        "level": int(getattr(hero_perk, "level", 1) or 1),
                    }
                    for hero_perk in active_perks
                ],
                "perks_compile_errors": perk_compile_errors,
                "hero_order_loaded": hero_order_loaded,
                "role_preferred_range_cm": role_preferred_range_cm,
                "effective_preferred_range_cm": preferred_range,
                "preferred_range_reason": preferred_range_reason,
                "has_ranged_action": has_ranged_action,
                "has_melee_action": has_melee_action,
            },
        )


    def _compute_perk_snapshot_values(self, *, hero: Any, equipment_bonus, perk_modifiers):
        """Existing formulas, evaluated before accepting perk totals into state."""
        stat_bonus = self._merge_stat_bonus_maps(
            hero=hero, equipment_bonus=equipment_bonus, perk_modifiers=perk_modifiers,
        )
        derived = compute_derived_for_hero(hero, stat_bonus)
        if any(isinstance(value, float) and not math.isfinite(value)
               for value in vars(derived).values()):
            raise PerkModifierNumericError("nonfinite_computed_perk_modifier", "snapshot_application")
        max_hp = self._compute_max_hp(
            hero=hero, derived_max_hp=int(derived.max_hp), perk_modifiers=perk_modifiers,
        )
        move_speed = self._compute_move_speed(hero=hero, stat_bonus=stat_bonus)
        attack_power = self._compute_attack_power(
            hero=hero, stat_bonus=stat_bonus, perk_modifiers=perk_modifiers,
        )
        speed_total = int(hero.stats.speed or 0) + int(stat_bonus.get("speed", 0))
        agility_total = int(hero.stats.agility or 0) + int(stat_bonus.get("agility", 0))
        vision_total = int(hero.stats.vision or 0) + int(stat_bonus.get("vision", 0))
        basic_attack_interval_ticks = compute_basic_attack_interval_ticks(
            primary_role=self._normalize_role(getattr(hero, "primary_role", None)),
            speed_total=speed_total, agility_total=agility_total,
        )
        vision_range_cm = compute_vision_range_cm(vision_base=vision_total, vision_bonus=0)
        return derived, max_hp, move_speed, attack_power, basic_attack_interval_ticks, vision_range_cm


    def _merge_stat_bonus_maps(
        self,
        *,
        hero: Any,
        equipment_bonus: Mapping[str, int],
        perk_modifiers,
    ) -> dict[str, int]:
        merged: dict[str, int] = {}
        for stat_key in _CORE_STAT_KEYS:
            base_value = int(getattr(hero.stats, stat_key, 0) or 0)
            final_value = apply_modifier_totals(
                float(base_value) + float(int(equipment_bonus.get(stat_key, 0) or 0)),
                totals=perk_modifiers,
                flat_keys=(stat_key,),
                percent_keys=(f"{stat_key}_pct",),
            )
            bonus = int(round(final_value)) - base_value
            if bonus:
                merged[stat_key] = bonus
        return dict(sorted((key, value) for key, value in merged.items() if value))


    def _build_passive_modifiers(self, *, hero: Any) -> dict[str, float]:
        return {
            "affinity_bias": float(getattr(hero, "affinity_bias", 0.0) or 0.0),
            "control_susceptibility": float(getattr(hero, "control_susceptibility", 1.0) or 1.0),
            "execution_resonance": float(getattr(hero, "execution_resonance", 1.0) or 1.0),
            "hero_coherence": float(getattr(hero, "hero_coherence", 1.0) or 1.0),
            "stability": float(getattr(hero, "stability", 1.0) or 1.0),
            "transfer_conductivity": float(getattr(hero, "transfer_conductivity", 1.0) or 1.0),
        }


    def _compute_max_hp(
        self,
        *,
        hero: Any,
        derived_max_hp: int,
        perk_modifiers,
    ) -> int:
        if getattr(hero, "max_hp_override", None):
            return max(1, int(hero.max_hp_override))

        result = apply_modifier_totals(
            float(derived_max_hp),
            totals=perk_modifiers,
            flat_keys=("max_hp", "hp"),
            percent_keys=("max_hp_pct",),
        )
        return max(1, int(round(result)))


    def _compute_attack_power(
        self,
        *,
        hero: Any,
        stat_bonus: Mapping[str, int],
        perk_modifiers,
    ) -> int:
        stats = hero.stats
        stamina_total = int(stats.stamina or 0) + int(stat_bonus.get("stamina", 0))
        base_attack_power = compute_attack_power(stamina_total=stamina_total)
        attack_power = apply_modifier_totals(
            float(base_attack_power),
            totals=perk_modifiers,
            flat_keys=("attack",),
            percent_keys=("attack_pct",),
        )
        return max(1, int(round(attack_power)))


    def _compute_move_speed(
        self,
        *,
        hero: Any,
        stat_bonus: Mapping[str, int],
    ) -> int:
        stats = hero.stats
        speed_total = int(stats.speed or 0) + int(stat_bonus.get("speed", 0))
        agility_total = int(stats.agility or 0) + int(stat_bonus.get("agility", 0))
        return compute_move_speed_cm_per_tick(
            speed_total=speed_total,
            agility_total=agility_total,
        )


    def _default_basic_range_cm(self, role: str) -> int:
        return _ROLE_BASIC_RANGE_CM.get(role, BASIC_MELEE_ATTACK_RANGE_CM)


    def _default_preferred_range_cm(self, role: str) -> int:
        return _ROLE_PREFERRED_RANGE_CM.get(role, 220)


    def _effective_preferred_range(
        self,
        *,
        role_preferred_range_cm: int,
        basic_attack_range_cm: int,
        skills: list[Any],
    ) -> int:
        ranged_skill_range = self._best_ranged_skill_range(
            basic_attack_range_cm=basic_attack_range_cm,
            skills=skills,
        )
        if ranged_skill_range > 0:
            return max(int(role_preferred_range_cm), ranged_skill_range)
        return max(0, int(basic_attack_range_cm))


    def _preferred_range_reason(
        self,
        *,
        role_preferred_range_cm: int,
        effective_preferred_range_cm: int,
        basic_attack_range_cm: int,
        skills: list[Any],
    ) -> str:
        if self._best_ranged_skill_range(basic_attack_range_cm=basic_attack_range_cm, skills=skills) > 0:
            return "ranged_skill_available"
        if int(role_preferred_range_cm) > int(basic_attack_range_cm):
            return "melee_only_no_ranged_skills"
        return "role_preferred_range_compatible"


    def _has_ranged_action(self, *, basic_attack_range_cm: int, skills: list[Any]) -> bool:
        return self._best_ranged_skill_range(
            basic_attack_range_cm=basic_attack_range_cm,
            skills=skills,
        ) > 0


    def _best_ranged_skill_range(self, *, basic_attack_range_cm: int, skills: list[Any]) -> int:
        threshold = max(int(basic_attack_range_cm), 180) + 50
        ranges = [
            int(getattr(skill, "range_cm", 0) or 0)
            for skill in skills
            if str(getattr(skill, "target_team", "")).strip().upper() == "ENEMY"
            and int(getattr(skill, "range_cm", 0) or 0) > threshold
        ]
        return max(ranges, default=0)


    def _loadout_source(self, hero: Any) -> str:
        skill_sources = {
            self._enum_text(getattr(skill, "source_type", None)).lower()
            for skill in list(getattr(hero, "skills", None) or [])
            if self._enum_text(getattr(skill, "source_type", None))
        }
        if not skill_sources:
            return "none"
        if len(skill_sources) == 1:
            return next(iter(skill_sources))
        return "mixed"


    def _skill_load_failure_reasons(
        self,
        *,
        hero: Any,
        compiled_skill_count: int,
        skill_compile_errors: list[str],
        skill_compile_codes: list[str] | None = None,
    ) -> list[str]:
        raw_skill_rows = getattr(hero, "skills", None)
        if raw_skill_rows is None:
            return ["loadout_not_found"]
        skill_rows = list(raw_skill_rows or [])
        if compiled_skill_count > 0:
            return []
        if not skill_rows:
            return ["no_hero_skills_rows"]
        codes = set(skill_compile_codes or [])
        if "inactive_skill" in codes:
            return ["inactive_skill"]
        if any(getattr(skill, "catalog_entry", None) is None for skill in skill_rows):
            return ["skill_catalog_missing"]
        if "skill_compile_error" in codes or any("skill_compile_error" in error for error in skill_compile_errors):
            return ["compile_error"]
        if skill_compile_errors:
            return ["unsupported_skill_type"]
        return ["unknown"]


    def _skill_row_active(self, skill: Any) -> bool:
        if hasattr(skill, "is_active"):
            return bool(getattr(skill, "is_active"))
        return True


    def _enum_text(self, raw: Any) -> str:
        if raw is None:
            return ""
        value = raw.value if hasattr(raw, "value") else raw
        return str(value).strip()


    def _normalize_role(self, raw: Any, *, allow_none: bool = False) -> str | None:
        if raw is None:
            return None if allow_none else "VANGUARD"
        value = raw.value if hasattr(raw, "value") else raw
        text = str(value).strip().upper()
        if not text:
            return None if allow_none else "VANGUARD"
        return text


    def _normalize_order_stance(self, order: Any | None) -> str:
        raw = getattr(order, "stance", None)
        if raw is None:
            return "attack"
        value = raw.value if hasattr(raw, "value") else raw
        text = str(value).strip().lower()
        return text or "attack"


    def _normalize_order_primary_action(self, order: Any | None) -> str:
        raw = getattr(order, "primary_action", None)
        text = str(raw).strip().lower() if raw not in (None, "") else ""
        return text or "basic_attack"


    def _normalize_tag_codes(self, tags: Iterable[Any]) -> list[str]:
        codes = {
            str(getattr(tag, "tag_code", "")).strip().lower()
            for tag in tags
            if str(getattr(tag, "tag_code", "")).strip()
        }
        return sorted(codes)


    def _normalize_optional_text(self, raw: Any) -> str | None:
        if raw in (None, ""):
            return None
        text = str(raw).strip()
        return text or None


    def _sorted_int_map(self, raw: Mapping[str, Any]) -> dict[str, int]:
        out: dict[str, int] = {}
        for key, value in raw.items():
            try:
                numeric = int(value)
            except (TypeError, ValueError):
                continue
            if numeric:
                out[str(key)] = numeric
        return dict(sorted(out.items()))


def _project_raid(hero: Any, context: RaidProjectionContext) -> CombatantSnapshot:
    stats = getattr(hero, "stats", None)
    health = int(getattr(stats, "health", 100) or 100)
    stamina = int(getattr(stats, "stamina", 100) or 100)
    defense = int(getattr(stats, "defense", 10) or 10)
    raw_role = getattr(hero, "primary_role", "VANGUARD")
    role = str(getattr(raw_role, "value", raw_role))
    role_name = str(role).upper()
    from app.services.combat_v2.anatomy_policy import healthy_state
    snapshot = CombatantSnapshot(
        **healthy_state(),
        combatant_id=f"hero:{hero.id}", hero_id=int(hero.id), user_id=int(hero.owner_id), team_id="a", slot_index=context.slot_index,
        display_name=str(hero.name), primary_role=role_name, secondary_role=None,
        health_base=health, stamina_base=stamina, defense_base=defense,
        vision_base=int(getattr(stats, "vision", 10) or 10), speed_base=int(getattr(stats, "speed", 10) or 10),
        agility_base=int(getattr(stats, "agility", 10) or 10), luck_base=int(getattr(stats, "luck", 5) or 5), willpower_base=int(getattr(stats, "willpower", 5) or 5),
        equipment_bonus={}, perk_bonus={}, max_hp=int(getattr(hero, "max_hp_override", None) or health),
        starting_hp=min(int(getattr(hero, "current_hp", health) or health), int(getattr(hero, "max_hp_override", None) or health)),
        starting_stamina=stamina, accuracy=100, evasion=0, critical_chance_pct=0.0,
        critical_resistance_pct=0.0, armor_efficiency=1.0, trauma_resistance_pct=0.0,
        recovery_speed=1.0, initiative=0, vision_range_cm=1000, attack_power=max(1, health // 10),
        move_speed_cm_per_tick=20, basic_attack_range_cm=180, basic_attack_interval_ticks=10,
        preferred_range_cm=220, occupancy_radius_cm=45, order_stance="attack", order_primary_action="engage",
        snapshot_diagnostics={"actor_type": "player_hero", "source": "raid_room_lock", "clan_id": context.clan_id},
    )
    return snapshot


@dataclass(frozen=True, slots=True)
class ResolvedHeroCombat:
    """Immutable resolved payload; each consumer gets an independent snapshot."""
    profile: str
    payload: FrozenMap
    warnings: tuple[str, ...]

    def to_snapshot(self) -> CombatantSnapshot:
        return CombatantSnapshot.model_validate(self.payload.materialize())


def resolve_hero_combat(
    captured: HeroCombatInput,
    context: PvpProjectionContext | RaidProjectionContext,
) -> ResolvedHeroCombat:
    warnings: list[str] = []
    hero = captured.hero.materialize()
    if captured.profile == PVP_LEGACY and isinstance(context, PvpProjectionContext):
        snapshot = LegacyPvpProjection()._project_pvp(hero=hero, context=context, build_warnings=warnings)
    elif captured.profile == RAID_LEGACY and isinstance(context, RaidProjectionContext):
        snapshot = _project_raid(hero, context)
    elif captured.profile in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2") and isinstance(context, RaidProjectionContext):
        from app.services.combat_v2.raid_hero_resolver import project_raid_full
        from app.services.combat_v2.raid_profile_contract import RaidAdmissionError
        try:
            snapshot = project_raid_full(hero, context, precision=captured.profile != "raid_full_hero_v2", rational=captured.profile == "raid_full_hero_v2_precision_v2")
        except (ValueError, TypeError, OverflowError) as exc:
            if isinstance(exc, RaidAdmissionError): raise
            raise RaidAdmissionError("INVALID_HERO_INPUT", str(exc)) from exc
    else:
        raise ValueError('Unsupported hero combat profile/context combination')
    return ResolvedHeroCombat(captured.profile, freeze(snapshot.model_dump(mode='python')), tuple(warnings))
