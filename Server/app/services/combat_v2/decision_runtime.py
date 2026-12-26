"""Deterministic Combat V2 tactical decision helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from dataclasses import dataclass

from app.services.combat_v2.runtime_models import CombatantRuntime, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_coupling import effective_cast_time_ticks
from app.services.combat_v2.skill_runtime import (
    SkillActionSelection,
    SkillClassification,
    can_cast_skill,
    choose_skill_target,
    classify_skill,
    diagnose_skill_candidate,
)
from app.services.combat_v2.targeting_runtime import (
    score_ally_target,
    score_enemy_target,
    select_best_enemy_target,
)


@dataclass(frozen=True, slots=True)
class CombatDecision:
    """Deterministic per-tick combat decision for one combatant."""

    enemy_target_id: str | None
    skill_action: SkillActionSelection | None = None


@causal_producer
def decide_combat_action(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
) -> CombatDecision:
    """Return the best deterministic target/skill decision for the current tick."""

    preferred_target = _current_live_target(context=context, caster=caster)
    if context.arena_tactics is not None:
        enemy_target = context.arena_tactics.target(context, caster, preferred_target, _enemy_target_purpose(caster))
    else:
        enemy_target = select_best_enemy_target(
            context=context,
            actor=caster,
            preferred_target=preferred_target,
            purpose=_enemy_target_purpose(caster),
        )
    skill_action = select_best_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=enemy_target,
    )
    if skill_action is not None:
        selected_target = context.combatants_by_id.get(skill_action.target_id)
        if (
            selected_target is not None
            and selected_target.snapshot.team_id != caster.snapshot.team_id
        ):
            enemy_target = selected_target
    return CombatDecision(
        enemy_target_id=enemy_target.snapshot.combatant_id if enemy_target is not None else None,
        skill_action=skill_action,
    )


@causal_producer
def select_best_skill_action(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    current_enemy_target: CombatantRuntime | None,
) -> SkillActionSelection | None:
    """Choose the highest-scoring castable supported skill for the combatant."""

    candidates: list[tuple[tuple[int, int, int, str, str], SkillActionSelection]] = []
    diagnostics: list[dict] = []
    for skill in _ordered_skills(caster):
        classification = classify_skill(skill)
        if classification is None:
            diagnostics.append(
                diagnose_skill_candidate(
                    context=context,
                    caster=caster,
                    skill=skill,
                    classification=None,
                    target=None,
                )
            )
            continue
        target = choose_skill_target(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            current_enemy_target=current_enemy_target,
        )
        if target is None:
            diagnostics.append(
                {
                    **diagnose_skill_candidate(
                        context=context,
                        caster=caster,
                        skill=skill,
                        classification=classification,
                        target=None,
                    ),
                    "rejected_reason": "no_target",
                }
            )
            continue
        diagnostic = diagnose_skill_candidate(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            target=target,
        )
        if not can_cast_skill(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            target=target,
        ):
            diagnostics.append(diagnostic)
            continue
        selection = SkillActionSelection(
            skill=skill,
            classification=classification,
            target_id=target.snapshot.combatant_id,
        )
        score = _skill_action_score(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            target=target,
            current_enemy_target=current_enemy_target,
        )
        diagnostic["score"] = int(score)
        diagnostics.append(diagnostic)
        candidates.append(
            (
                (
                    -int(score),
                    int(skill.slot_index),
                    int(skill.skill_instance_id),
                    skill.skill_code,
                    target.snapshot.combatant_id,
                ),
                selection,
            )
        )
    selected: SkillActionSelection | None = None
    if candidates:
        selected = sorted(candidates, key=lambda item: item[0])[0][1]

    for diagnostic in diagnostics:
        if diagnostic.get("rejected_reason") is not None:
            continue
        if selected is None:
            diagnostic["rejected_reason"] = "lower_score_than_basic"
            continue
        if int(diagnostic.get("skill_id") or 0) != int(selected.skill.skill_instance_id):
            diagnostic["rejected_reason"] = "lower_score_than_selected"

    _record_action_selection_trace(
        context=context,
        caster=caster,
        enemy_target=current_enemy_target,
        selected=selected,
        diagnostics=diagnostics,
    )
    if selected is None:
        return None
    return selected


def _record_action_selection_trace(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    enemy_target: CombatantRuntime | None,
    selected: SkillActionSelection | None,
    diagnostics: list[dict],
) -> None:
    if context.decision_trace_recorder is None:
        return
    available_actions: list[str] = []
    if enemy_target is not None:
        available_actions.append("basic_attack")
    for diagnostic in diagnostics:
        if diagnostic.get("rejected_reason") is None:
            available_actions.append("skill:%s" % str(diagnostic.get("skill_code") or diagnostic.get("skill_id")))
    chosen_action = "cast_skill" if selected is not None else ("basic_attack" if enemy_target is not None else "none")
    selected_combat_action = "skill" if selected is not None else ("basic_attack" if enemy_target is not None else "none")
    rejected_actions = [
        {
            "action": "skill",
            "skill_id": int(diagnostic.get("skill_id") or 0),
            "skill_name": str(diagnostic.get("skill_name") or ""),
            "rejected_reason": str(diagnostic.get("rejected_reason") or "unknown"),
        }
        for diagnostic in diagnostics
        if diagnostic.get("rejected_reason") is not None
    ]
    target_id = (
        selected.target_id
        if selected is not None
        else (enemy_target.snapshot.combatant_id if enemy_target is not None else None)
    )
    context.record_decision_trace(
        actor=caster,
        event_type="DECISION",
        reason="action_selection",
        movement_intent="hold",
        target=target_id,
        available_actions=available_actions,
        chosen_action=chosen_action,
        selected_combat_action=selected_combat_action,
        combat_action_ready=bool(selected is not None or enemy_target is not None),
        chosen_skill_id=int(selected.skill.skill_instance_id) if selected is not None else None,
        chosen_skill_name=selected.skill.name if selected is not None else None,
        rejected_actions=rejected_actions,
        skill_candidates=diagnostics,
        raw_payload={
            "available_actions": available_actions,
            "chosen_action": chosen_action,
            "chosen_skill_id": int(selected.skill.skill_instance_id) if selected is not None else None,
            "chosen_skill_name": selected.skill.name if selected is not None else None,
            "rejected_actions": rejected_actions,
            "skill_candidates": diagnostics,
        },
    )


def _skill_action_score(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
    target: CombatantRuntime,
    current_enemy_target: CombatantRuntime | None,
) -> int:
    base = _base_skill_weight(classification.kind)
    stance_bonus = _stance_bonus(caster=caster, classification=classification)
    effective_ct = effective_cast_time_ticks(
        baseline_ticks=int(skill.cast_time_ticks),
        snapshot=caster.snapshot,
        metadata=skill.metadata,
    )
    cast_time_penalty = int(effective_ct) * 6
    projectile_penalty = 10 if classification.projectile_profile is not None else 0
    if target.snapshot.team_id != caster.snapshot.team_id:
        target_score = score_enemy_target(
            context=context,
            actor=caster,
            target=target,
            preferred_target=current_enemy_target,
            purpose=_purpose_for_skill_kind(classification.kind),
        ).total
    else:
        target_score = score_ally_target(
            context=context,
            actor=caster,
            target=target,
            purpose=_ally_purpose_for_skill_kind(classification.kind),
        ).total
    return int(base + min(220, target_score // 2) + stance_bonus - cast_time_penalty - projectile_penalty)


def _ordered_skills(caster: CombatantRuntime) -> list[CompiledSkill]:
    return sorted(
        list(caster.snapshot.skills),
        key=lambda skill: (
            int(skill.slot_index),
            int(skill.skill_instance_id),
            skill.skill_code,
        ),
    )


def _current_live_target(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
) -> CombatantRuntime | None:
    if caster.current_target_id in (None, ""):
        return None
    target = context.combatants_by_id.get(caster.current_target_id)
    if target is None:
        return None
    if target.snapshot.team_id == caster.snapshot.team_id:
        return None
    if target.state == "dead" or int(target.hp) <= 0:
        return None
    perception = getattr(context, "perception_runtime", None)
    if (
        perception is not None
        and perception.has_evaluated_team(caster.snapshot.team_id)
        and not perception.is_enemy_visible(actor=caster, enemy=target)
    ):
        return None
    return target


def _purpose_for_skill_kind(kind: str):
    if kind in {"control_single_target", "control_area"}:
        return "control"
    return "attack"


def _ally_purpose_for_skill_kind(kind: str):
    if kind in {"healing_single_target", "healing_area"}:
        return "heal"
    return "buff"


def _enemy_target_purpose(caster: CombatantRuntime):
    role = str(caster.snapshot.primary_role or "").strip().upper()
    if role == "CONTROLLER" or caster.snapshot.order_stance == "control":
        return "control"
    return "attack"


def _base_skill_weight(kind: str) -> int:
    if kind in {"healing_single_target", "healing_area"}:
        return 260
    if kind in {"offensive_single_target", "offensive_area"}:
        return 240
    if kind in {"control_single_target", "control_area"}:
        return 225
    if kind in {"debuff_single_target", "debuff_area"}:
        return 205
    return 150


def _stance_bonus(
    *,
    caster: CombatantRuntime,
    classification: SkillClassification,
) -> int:
    stance = str(caster.snapshot.order_stance or "").strip().lower()
    kind = classification.kind
    if stance == "attack" and kind in {"offensive_single_target", "offensive_area", "debuff_single_target", "debuff_area"}:
        return 45
    if stance == "control" and kind in {"control_single_target", "control_area", "debuff_single_target", "debuff_area"}:
        return 45
    if stance == "support" and kind in {"healing_single_target", "healing_area", "buff_single_target", "buff_area"}:
        return 60
    if stance == "defense" and kind in {"healing_single_target", "healing_area", "buff_single_target", "buff_area", "control_single_target", "control_area"}:
        return 35
    return 0


__all__ = [
    "CombatDecision",
    "decide_combat_action",
    "select_best_skill_action",
]
