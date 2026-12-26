from app.services.combat_v2.runtime_models import CompiledEffect, CompiledSkill
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.combat_v2.stat_coupling import BASIC_MELEE_ATTACK_RANGE_CM


def _builder() -> CombatSnapshotBuilder:
    return CombatSnapshotBuilder(session=None)  # type: ignore[arg-type]


def _skill(*, range_cm: int) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=1,
        catalog_skill_id=1,
        skill_code="fireball",
        name="Fireball",
        family="COMBAT",
        slot_index=0,
        source_type="GENERATION",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="INSTANT",
        cast_time_ticks=0,
        cooldown_ticks=10,
        stamina_cost=5,
        range_cm=range_cm,
        radius_cm=0,
        requires_vision=False,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=20,
        effects=[CompiledEffect(effect_type="damage", effect_target="health", magnitude=20.0)],
        metadata={"range_cm": range_cm},
    )


def test_melee_only_controller_effective_preferred_range_uses_basic_attack_range() -> None:
    builder = _builder()
    effective = builder._effective_preferred_range(
        role_preferred_range_cm=700,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        skills=[],
    )
    reason = builder._preferred_range_reason(
        role_preferred_range_cm=700,
        effective_preferred_range_cm=effective,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        skills=[],
    )

    assert effective == BASIC_MELEE_ATTACK_RANGE_CM
    assert reason == "melee_only_no_ranged_skills"


def test_ranged_skill_preserves_ranged_effective_preferred_range() -> None:
    builder = _builder()
    fireball = _skill(range_cm=1200)
    effective = builder._effective_preferred_range(
        role_preferred_range_cm=700,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        skills=[fireball],
    )
    reason = builder._preferred_range_reason(
        role_preferred_range_cm=700,
        effective_preferred_range_cm=effective,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        skills=[fireball],
    )

    assert effective == 1200
    assert reason == "ranged_skill_available"
