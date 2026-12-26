from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.domain.tactical_marker_categories import SUPPORT_HEAL, TARGET_SHIFT


@dataclass
class Skill:
    id: int
    type: str
    power: float
    cooldown: float
    target_type: str
    priority: int = 0


@dataclass
class Perk:
    id: int
    passive_modifiers: Dict[str, float] = field(default_factory=dict)


@dataclass
class CombatEntity:
    hero_id: int
    hp: float
    max_hp: float
    attack: float
    defense: float
    speed: float
    skills: List[Skill] = field(default_factory=list)
    perks: List[Perk] = field(default_factory=list)
    cooldowns: Dict[int, float] = field(default_factory=dict)
    alive: bool = True
    team: str = "a"
    user_id: int = 0
    name: str = ""
    x: float = 0.0
    z: float = 0.0
    next_action_t: float = 0.0
    attack_mod: float = 1.0
    defense_mod: float = 1.0

    @property
    def hp_ratio(self) -> float:
        return self.hp / max(1.0, self.max_hp)


class TacticalBattleSimulationEngine:
    def __init__(
        self,
        team_a: List[CombatEntity],
        team_b: List[CombatEntity],
        *,
        room_id: int,
        step_seconds: float = 0.5,
        max_actions: int = 400,
    ):
        self.team_a = list(team_a)
        self.team_b = list(team_b)
        self.entities = self.team_a + self.team_b
        self.room_id = int(room_id)
        self.step_seconds = max(0.1, float(step_seconds))
        self.max_actions = max(20, int(max_actions))
        self.rng = random.Random(self.room_id * 7919 + 17)
        self.timeline: List[Dict[str, Any]] = []
        self.tactical_markers: List[Dict[str, Any]] = []
        self.time_cursor = 0.0
        self.round = 0

        self._apply_perks()

    def run(self) -> Dict[str, Any]:
        self._emit_initial_positions()
        actions = 0

        while self._team_alive("a") and self._team_alive("b") and actions < self.max_actions:
            actor = self._next_actor()
            if actor is None:
                break
            if not actor.alive:
                continue

            self.round += 1
            self._act(actor)
            actor.next_action_t += self._actor_delay(actor)
            actions += 1

        winner = self._winner()
        return {
            "winner_team": winner,
            "rounds": self.round,
            "log": self.timeline,
            "tactical_markers": list(self.tactical_markers),
            "survivors": {
                "a": [int(e.hero_id) for e in self.team_a if e.alive],
                "b": [int(e.hero_id) for e in self.team_b if e.alive],
            },
        }

    def _phase_name(self, round_num: int) -> str:
        if round_num <= 4:
            return "Engagement"
        if round_num <= 8:
            return "Mid-fight"
        return "Fatigue"

    def _emit_marker(
        self,
        *,
        category: str,
        actor_id: int,
        target_id: Optional[int] = None,
        text: str = "",
    ) -> None:
        row: Dict[str, Any] = {
            "round": int(self.round),
            "phase": self._phase_name(int(self.round)),
            "category": category,
            "actor_id": int(actor_id),
        }
        if target_id is not None:
            row["target_id"] = int(target_id)
        if text:
            row["text"] = text
        self.tactical_markers.append(row)

    def _team_alive(self, team: str) -> bool:
        source = self.team_a if team == "a" else self.team_b
        return any(e.alive for e in source)

    def _winner(self) -> str:
        a_alive = self._team_alive("a")
        b_alive = self._team_alive("b")
        if a_alive and not b_alive:
            return "a"
        if b_alive and not a_alive:
            return "b"
        hp_a = sum(max(0.0, e.hp) for e in self.team_a if e.alive)
        hp_b = sum(max(0.0, e.hp) for e in self.team_b if e.alive)
        if hp_a > hp_b:
            return "a"
        if hp_b > hp_a:
            return "b"
        return "draw"

    def _next_actor(self) -> Optional[CombatEntity]:
        alive = [e for e in self.entities if e.alive]
        if not alive:
            return None
        alive.sort(key=lambda e: (e.next_action_t, -e.speed, e.hero_id))
        actor = alive[0]
        self.time_cursor = max(self.time_cursor, actor.next_action_t)
        return actor

    def _actor_delay(self, actor: CombatEntity) -> float:
        return max(0.2, 1.5 / max(1.0, actor.speed))

    def _act(self, actor: CombatEntity) -> None:
        enemies = [e for e in self.entities if e.alive and e.team != actor.team]
        allies = [e for e in self.entities if e.alive and e.team == actor.team and e.hero_id != actor.hero_id]
        if not enemies:
            return

        decision = self._decide_action(actor, enemies, allies)
        if decision[0] == "skill" and decision[1] is not None:
            self._use_skill(actor, decision[1], enemies, allies)
        else:
            target = self._pick_lowest_hp(enemies)
            if target is None:
                return
            self._basic_attack(actor, target)

        self.time_cursor += self.step_seconds

    def _decide_action(
        self,
        actor: CombatEntity,
        enemies: List[CombatEntity],
        allies: List[CombatEntity],
    ) -> Tuple[str, Optional[Skill]]:
        ready_skills = [s for s in actor.skills if self._skill_ready(actor, s)]
        if not ready_skills:
            return ("basic", None)

        heal_candidates = [s for s in ready_skills if s.type == "heal"]
        if heal_candidates:
            lowest_ally = self._lowest_ratio([actor] + allies)
            if actor.hp_ratio < 0.40 or (lowest_ally is not None and lowest_ally.hp_ratio < 0.35):
                heal_candidates.sort(key=lambda s: (s.priority, s.power, -s.cooldown), reverse=True)
                return ("skill", heal_candidates[0])

        damage_candidates = [s for s in ready_skills if s.type == "damage"]
        if damage_candidates:
            damage_candidates.sort(key=lambda s: (s.priority, s.power, -s.cooldown), reverse=True)
            return ("skill", damage_candidates[0])

        buff_candidates = [s for s in ready_skills if s.type == "buff"]
        if buff_candidates:
            buff_candidates.sort(key=lambda s: (s.priority, s.power, -s.cooldown), reverse=True)
            return ("skill", buff_candidates[0])

        return ("basic", None)

    def _skill_ready(self, actor: CombatEntity, skill: Skill) -> bool:
        return self.time_cursor >= float(actor.cooldowns.get(skill.id, 0.0))

    def _use_skill(
        self,
        actor: CombatEntity,
        skill: Skill,
        enemies: List[CombatEntity],
        allies: List[CombatEntity],
    ) -> None:
        target: Optional[CombatEntity]
        value = 0.0
        action = "skill"

        if skill.type == "heal":
            target = self._lowest_ratio([actor] + allies)
            if target is None:
                return
            amount = max(1.0, skill.power)
            before = target.hp
            target.hp = min(target.max_hp, target.hp + amount)
            value = target.hp - before
            self._emit("skill_used", actor, target, value, action="heal_skill", skill_id=skill.id)
            self._emit("heal", actor, target, value, action="heal", skill_id=skill.id)
            self._emit_marker(
                category=SUPPORT_HEAL,
                actor_id=actor.hero_id,
                target_id=target.hero_id,
                text="Heal skill used",
            )

        elif skill.type == "buff":
            target = actor
            buff_ratio = max(0.01, skill.power / 100.0)
            actor.attack_mod = min(2.5, actor.attack_mod + buff_ratio)
            value = round(buff_ratio, 4)
            self._emit("skill_used", actor, target, value, action="buff_skill", skill_id=skill.id)

        else:
            target = self._pick_lowest_hp(enemies)
            if target is None:
                return
            self._emit("skill_used", actor, target, skill.power, action="damage_skill", skill_id=skill.id)
            dmg = self._compute_damage(actor, target, skill_power=skill.power)
            actual = self._apply_damage(actor, target, dmg)
            value = actual
            self._emit("damage", actor, target, actual, action="skill_damage", skill_id=skill.id)
            self._emit_marker(
                category=TARGET_SHIFT,
                actor_id=actor.hero_id,
                target_id=target.hero_id,
                text="Damage skill pressure target",
            )
            if not target.alive:
                self._emit("death", actor, target, 0.0, action="death")

        actor.cooldowns[skill.id] = self.time_cursor + max(0.0, float(skill.cooldown))

    def _basic_attack(self, actor: CombatEntity, target: CombatEntity) -> None:
        self._emit("attack", actor, target, 0.0, action="basic_attack")
        dmg = self._compute_damage(actor, target, skill_power=0.0)
        actual = self._apply_damage(actor, target, dmg)
        self._emit("damage", actor, target, actual, action="basic_damage")
        self._emit_marker(
            category=TARGET_SHIFT,
            actor_id=actor.hero_id,
            target_id=target.hero_id,
            text="Basic attack pressure target",
        )
        if not target.alive:
            self._emit("death", actor, target, 0.0, action="death")

    def _compute_damage(self, source: CombatEntity, target: CombatEntity, *, skill_power: float) -> float:
        attack_value = max(1.0, source.attack * source.attack_mod + skill_power)
        defense_value = max(0.0, target.defense * target.defense_mod)
        damage = attack_value - defense_value * 0.5
        return max(1.0, damage)

    def _apply_damage(self, source: CombatEntity, target: CombatEntity, damage: float) -> float:
        dmg = max(1.0, float(damage))
        before = target.hp
        target.hp = max(0.0, target.hp - dmg)
        if target.hp <= 0.0:
            target.alive = False
        return before - target.hp

    def _pick_lowest_hp(self, entities: List[CombatEntity]) -> Optional[CombatEntity]:
        alive = [e for e in entities if e.alive]
        if not alive:
            return None
        alive.sort(key=lambda e: (e.hp, e.hero_id))
        return alive[0]

    def _lowest_ratio(self, entities: List[CombatEntity]) -> Optional[CombatEntity]:
        alive = [e for e in entities if e.alive]
        if not alive:
            return None
        alive.sort(key=lambda e: (e.hp_ratio, e.hp, e.hero_id))
        return alive[0]

    def _emit_initial_positions(self) -> None:
        payload = {
            str(e.hero_id): {
                "x": round(float(e.x), 3),
                "z": round(float(e.z), 3),
                "team": e.team,
            }
            for e in sorted(self.entities, key=lambda h: h.hero_id)
        }
        self.timeline.append(
            {
                "t": 0.0,
                "type": "initial_positions",
                "source": 0,
                "target": 0,
                "value": 0,
                "positions": payload,
                "round": 0,
                "action": "initial_positions",
            }
        )

    def _emit(
        self,
        event_type: str,
        source: CombatEntity,
        target: Optional[CombatEntity],
        value: float,
        *,
        action: str,
        skill_id: Optional[int] = None,
    ) -> None:
        row: Dict[str, Any] = {
            "t": round(self.time_cursor, 3),
            "type": event_type,
            "source": int(source.hero_id),
            "target": int(target.hero_id) if target is not None else 0,
            "value": round(float(value), 3),
            "round": int(self.round),
            "action": action,
            "actor_id": int(source.hero_id),
            "target_id": int(target.hero_id) if target is not None else None,
            "actor_name": source.name,
            "target_name": target.name if target is not None else None,
            "damage": round(float(value), 3) if event_type == "damage" else 0,
            "source_hp": round(float(source.hp), 3),
            "target_hp": round(float(target.hp), 3) if target is not None else None,
            "source_pos": {"x": round(source.x, 3), "z": round(source.z, 3)},
            "target_pos": ({"x": round(target.x, 3), "z": round(target.z, 3)} if target is not None else None),
        }
        if skill_id is not None:
            row["skill_id"] = int(skill_id)
        self.timeline.append(row)

    def _apply_perks(self) -> None:
        for entity in self.entities:
            for perk in entity.perks:
                mods = perk.passive_modifiers if isinstance(perk.passive_modifiers, dict) else {}
                atk_pct = float(mods.get("attack_pct", 0.0))
                def_pct = float(mods.get("defense_pct", 0.0))
                spd_pct = float(mods.get("speed_pct", 0.0))
                hp_pct = float(mods.get("max_hp_pct", 0.0))
                atk_flat = float(mods.get("attack", 0.0))
                def_flat = float(mods.get("defense", 0.0))
                spd_flat = float(mods.get("speed", 0.0))
                hp_flat = float(mods.get("max_hp", 0.0)) + float(mods.get("hp", 0.0))

                if atk_pct:
                    entity.attack *= 1.0 + atk_pct
                if def_pct:
                    entity.defense *= 1.0 + def_pct
                if spd_pct:
                    entity.speed *= 1.0 + spd_pct
                if hp_pct:
                    entity.max_hp *= 1.0 + hp_pct
                    entity.hp = min(entity.max_hp, entity.hp)

                entity.attack += atk_flat
                entity.defense += def_flat
                entity.speed += spd_flat
                if hp_flat:
                    entity.max_hp += hp_flat
                    entity.hp = min(entity.max_hp, entity.hp + hp_flat)

                entity.attack = max(1.0, entity.attack)
                entity.defense = max(0.0, entity.defense)
                entity.speed = max(0.5, entity.speed)
                entity.max_hp = max(1.0, entity.max_hp)
                entity.hp = min(entity.max_hp, max(0.0, entity.hp))
