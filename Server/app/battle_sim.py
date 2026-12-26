"""
Tactical Battle Simulator — consumes planning orders + team directives.

- **Discipline** (derived, no DB column): poise + training; affects sticking to orders vs drift.
- **Phases**: Engagement (1–4), Mid-fight (5–8), Fatigue / Execution (9+); fatigue degrades damage stability.
- **Team directives** (`board_markers` from planning): bias target selection toward focus / protect context.
- **RNG**: seeded from `room_id` so the same room replays identically for debugging.

Notes on log lines are human-readable reasons (directive, discipline, fatigue, reactive, etc.).
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.domain.hero_synergy import tier_from_points
from app.domain.tactical_marker_categories import (
    AGGRESSIVE_PRESS,
    ALLY_DEATH_SHOCK,
    BROKEN_WILL,
    CAUTIOUS_REGROUP,
    DIRECTIVE_FOCUS,
    FATIGUE,
    INTERCEPT,
    LOYALTY_STEADY,
    PANIC,
    PLAN_BREAK,
    PLAN_FOLLOW,
    PROTECT,
    PROTECTIVE_INSTINCT,
    REACTION_TRIGGER,
    SUPPORT_HEAL,
    TARGET_SHIFT,
    TRUST_ASSIST,
    VENGEANCE_SURGE,
)
from app.domain.temperament import (
    AGGRESSIVE,
    CAUTIOUS,
    DEFAULT,
    LOYAL,
    PROTECTIVE,
    STEADFAST,
    UNSTABLE,
    VENGEFUL,
)

STANCE_MULTIPLIERS = {
    "attack":    1.3,
    "defense":   0.7,
    "control":   0.8,
    "support":   0.6,
    "intercept": 0.9,
    "reserve":   0.5,
}

STANCE_STAMINA_COST = {
    "attack":    8,
    "defense":   4,
    "control":   10,
    "support":   6,
    "intercept": 7,
    "reserve":   2,
}

MAX_ROUNDS = 12

# Trust (pair tier 0–3) tweaks coordination only — not baseline damage scaling.
# Tune these together; discipline + directives remain the main levers.
TRUST_STICK_TO_ORDER_PER_TIER = 0.020
TRUST_DIRECTIVE_ROLL_WITH_PROTECT_BOND_PER_TIER = 0.050
TRUST_REVENGE_DRIFT_DAMPEN_PER_TIER = 0.058
TRUST_PANIC_DRIFT_DAMPEN_PER_TIER = 0.100
TRUST_HEAL_BOND_MULT_PER_TIER = 0.035
SKILL_RX_COORD_MULT = 1.10


def derive_discipline(willpower: int, agility: int, defense_val: int) -> int:
    """MVP discipline 4–18: derived from will + agility + defense (no DB column)."""
    raw = 6 + (willpower + agility) // 4 + max(0, defense_val) // 6
    return max(4, min(18, int(raw)))


def battle_phase_name(round_num: int) -> str:
    if round_num <= 4:
        return "Engagement"
    if round_num <= 8:
        return "Mid-fight"
    return "Fatigue"


def _phase_stress_multiplier(round_num: int) -> float:
    """Late rounds amplify mistakes and fatigue (multiplier on drift / panic checks)."""
    if round_num <= 4:
        return 1.0
    if round_num <= 8:
        return 1.12
    return 1.28


def _phase_damage_multiplier(round_num: int) -> float:
    """Engagement (1–4), Mid-fight (5–8), Fatigue (9+) — base damage tone."""
    if round_num <= 4:
        return 1.05
    if round_num <= 8:
        return 1.0
    return 0.88


def _fatigue_stability_factor(hero: "CombatHero", round_num: int) -> float:
    """Fatigue phase: low stamina reduces action quality (visible in damage variance)."""
    if round_num < 9:
        return 1.0
    sp = _sta_pct(hero)
    # 100% sta → 1.0 ; 20% sta → ~0.72
    return 0.55 + 0.45 * (sp / 100.0)


def _bm_int(bm: Dict[str, Any], key: str) -> int:
    if not bm or key not in bm:
        return -1
    v = bm[key]
    if isinstance(v, int):
        return v if v > 0 else -1
    s = str(v).strip()
    return int(s) if s.isdigit() else -1


def _hp_pct(hero: "CombatHero") -> float:
    return 100.0 * hero.hp / max(1, hero.max_hp)


def _sta_pct(hero: "CombatHero") -> float:
    # Stamina loaded from stats without a separate max; treat 100 as baseline cap.
    cap = max(100, hero.stamina)
    return 100.0 * hero.stamina / cap


def _will_pct(hero: "CombatHero") -> float:
    cap = max(20, hero.willpower * 4)
    return 100.0 * hero.willpower / cap


def _threshold_met(thr: str, pct: float) -> bool:
    if thr == "below_70":
        return pct < 70.0
    if thr == "below_50":
        return pct < 50.0
    if thr == "below_30":
        return pct < 30.0
    if thr == "at_zero":
        return pct <= 0.0
    if thr == "any":
        return True
    return False


def _phase_matches(thr: str, rnd: int) -> bool:
    if thr == "phase_opening":
        return rnd <= 4
    if thr == "phase_mid":
        return 5 <= rnd <= 8
    if thr == "phase_fatigue":
        return rnd >= 9
    return False


def _ally_under_focus_applies(
    hero: "CombatHero",
    allies: List["CombatHero"],
    thr_m: str,
    round_damage: Dict[int, int],
    round_hits: Dict[int, int],
) -> bool:
    """
    MVP: an ally (not self) is "focus-fired" if they took 2+ enemy hits this round
    or lost ~12%+ max HP from damage this round (same-round pressure).
    """
    if thr_m != "any":
        return False
    others = [a for a in allies if a.hero_id != hero.hero_id and a.alive]
    if not others:
        return False
    for a in others:
        hid = a.hero_id
        hits = int(round_hits.get(hid, 0))
        dmg = int(round_damage.get(hid, 0))
        if hits <= 0 and dmg <= 0:
            continue
        hp_lost_pct = 100.0 * dmg / max(1, a.max_hp)
        if hits >= 2 or hp_lost_pct >= 12.0:
            return True
    return False


def _parse_reactive_rest(hero: "CombatHero") -> bool:
    """
    Legacy: hp_below:<threshold>=rest
    """
    raw = (hero.reactive_trigger or "").strip()
    if not raw or "=" not in raw:
        return False
    left, action = raw.split("=", 1)
    left, action = left.strip().lower(), action.strip().lower()
    if not left.startswith("hp_below:") or action != "rest":
        return False
    try:
        thresh = float(left.split(":", 1)[1])
    except (IndexError, ValueError):
        return False
    return _hp_pct(hero) <= thresh


def _parse_rx1_effect(
    hero: "CombatHero",
    allies: List["CombatHero"],
    enemies: List["CombatHero"],
    rnd: int,
    *,
    round_damage: Optional[Dict[int, int]] = None,
    round_hits: Optional[Dict[int, int]] = None,
) -> Tuple[Optional[str], int]:
    """
    Structured reactive: rx1:<condition>:<threshold>:<action>[:ref_hero_id]

    Returns ``(effect_token, ref_hero_id)``. Optional 5th segment is a numeric hero id
    (ally target for ``protect_ally`` / skill hook for ``use_skill``).
    """
    raw = (hero.reactive_trigger or "").strip()
    if not raw.startswith("rx1:"):
        return None, 0
    parts = raw.split(":")
    if len(parts) < 4:
        return None, 0
    cond, thr, act = parts[1], parts[2], parts[3]
    ref_id = 0
    if len(parts) >= 5:
        tail = parts[4].strip()
        if tail.isdigit():
            ref_id = int(tail)

    cond_m = cond.strip().lower()
    thr_m = thr.strip().lower()
    act_m = act.strip().lower()

    rd = round_damage if round_damage is not None else {}
    rh = round_hits if round_hits is not None else {}

    applies = False
    if cond_m == "self_hp":
        applies = _threshold_met(thr_m, _hp_pct(hero))
    elif cond_m == "self_stamina":
        applies = _threshold_met(thr_m, _sta_pct(hero))
    elif cond_m == "self_will":
        applies = _threshold_met(thr_m, _will_pct(hero))
    elif cond_m == "ally_hp":
        if allies:
            lowest = min(_hp_pct(a) for a in allies)
            applies = _threshold_met(thr_m, lowest)
    elif cond_m == "ally_defeated":
        applies = any(not a.alive for a in allies) if allies else False
    elif cond_m == "ally_under_focus":
        applies = _ally_under_focus_applies(hero, allies, thr_m, rd, rh)
    elif cond_m == "enemy_low_hp":
        if enemies:
            lowest_e = min(_hp_pct(e) for e in enemies)
            applies = _threshold_met(thr_m, lowest_e)
    elif cond_m == "enemy_will_broken":
        if enemies and thr_m == "any":
            applies = any(e.alive and e.is_will_broken() for e in enemies)
    elif cond_m == "phase_change":
        applies = _phase_matches(thr_m, rnd)

    if not applies:
        return None, 0

    if act_m in ("rest", "conserve_stamina", "conserve"):
        return "rest", ref_id
    if act_m == "switch_defense":
        return "switch_defense", ref_id
    if act_m == "switch_attack":
        return "switch_attack", ref_id
    if act_m == "protect_ally":
        return "protect_ally", ref_id
    if act_m == "intercept_attacker":
        return "intercept", ref_id
    if act_m == "switch_target_support":
        return "support_pivot", 0
    if act_m == "use_skill":
        return "skill_strike", ref_id
    return None, 0


@dataclass
class CombatHero:
    hero_id:   int
    user_id:   int
    team:      str          # "a" or "b"
    name:      str

    # Stats
    hp:        int
    max_hp:    int
    stamina:   int
    willpower: int
    strength:  int
    agility:   int
    defense:   int
    discipline: int = 10  # derived at load; affects plan/target adherence

    # Order
    stance:           str = "attack"
    primary_action:   str = "basic_attack"
    primary_target:   Optional[str] = None
    fallback_rule:    Optional[str] = None
    reactive_trigger: Optional[str] = None

    alive: bool = True
    # Cumulative pressure from taking hits; used for reactive "enemy will broken" checks.
    will_shock: int = 0
    last_hit_by_hero_id: Optional[int] = None
    # Temperament: derived at load from tags/role. bond_ally_id set each round from trust.
    temperament: str = DEFAULT
    bond_ally_id: Optional[int] = None

    def plan_adherence_probability(self) -> float:
        """Stick to primary target / action — discipline and will are the base; trust adds a small bonus elsewhere."""
        p = 0.28 + 0.035 * self.discipline + 0.03 * self.willpower
        return max(0.18, min(0.92, p))

    def is_following_plan(self, rng: random.Random) -> bool:
        return rng.random() <= self.plan_adherence_probability()

    def take_damage(self, dmg: int, attacker_hero_id: Optional[int] = None) -> int:
        dmg = max(1, dmg)
        self.hp = max(0, self.hp - dmg)
        if self.hp == 0:
            self.alive = False
        if attacker_hero_id is not None and attacker_hero_id > 0:
            self.last_hit_by_hero_id = attacker_hero_id
        # Strain from incoming damage — models morale / control break without a separate will pool.
        self.will_shock += max(1, dmg // 3)
        return dmg

    def is_will_broken(self) -> bool:
        """True when accumulated shock exceeds resilience (reactive trigger condition)."""
        threshold = max(10, self.willpower + 8)
        return self.will_shock >= threshold

    def drain_stamina(self, cost: int):
        self.stamina = max(0, self.stamina - cost)


@dataclass
class RoundEvent:
    round_num: int
    actor_id:  int
    actor_name: str
    action:    str
    target_id: Optional[int]
    target_name: Optional[str]
    damage:    int = 0
    note:      str = ""


class BattleSimulator:
    """
    Simulate a single battle between team_a and team_b.

    team_directives: normalized team JSON from planning (see normalize_ally_directive), keys "a"/"b".
    """

    def __init__(
        self,
        team_a: List[CombatHero],
        team_b: List[CombatHero],
        *,
        team_directives: Optional[Dict[str, Dict[str, Any]]] = None,
        room_id: int = 0,
        trust_scores: Optional[Dict[Tuple[int, int], int]] = None,
    ):
        self.teams: Dict[str, List[CombatHero]] = {"a": team_a, "b": team_b}
        self.log: List[RoundEvent] = []
        self._team_directives: Dict[str, Dict[str, Any]] = team_directives or {}
        self._round_damage: Dict[int, int] = {}
        self._round_hits: Dict[int, int] = {}
        self._trust: Dict[Tuple[int, int], int] = dict(trust_scores or {})
        seed = (room_id * 10007 + 13) if room_id else 42
        self._rng: random.Random = random.Random(seed)
        self._tactical_markers: List[Dict[str, Any]] = []
        self._current_rnd: int = 1
        self._alive_at_round_start: set = set()

    def _assign_bond_allies(self) -> None:
        """Set ``bond_ally_id`` to the living ally with highest trust points (MVP loyalty anchor)."""
        for team_key in ("a", "b"):
            for hero in self.teams[team_key]:
                allies = [
                    h
                    for h in self.teams[team_key]
                    if h.alive and h.hero_id != hero.hero_id
                ]
                best_id: Optional[int] = None
                best_pts = -1
                for a in allies:
                    p = self._trust_pts(hero.hero_id, a.hero_id)
                    if p > best_pts:
                        best_pts = p
                        best_id = a.hero_id
                hero.bond_ally_id = best_id if best_pts > 0 else None

    def _hero_by_id(self, hid: int) -> Optional[CombatHero]:
        for h in self.teams["a"] + self.teams["b"]:
            if h.hero_id == hid:
                return h
        return None

    def _roll_plan_follow(self, hero: CombatHero, allies: List[CombatHero]) -> Tuple[bool, bool]:
        """Returns (following_plan, emit_loyalty_steady_marker)."""
        p = hero.plan_adherence_probability()
        steady_bonus = False
        if hero.temperament == STEADFAST:
            for a in allies:
                if a.alive and _hp_pct(a) < 36:
                    p = min(0.94, p + 0.07)
                    steady_bonus = True
                    break
        using = self._rng.random() < p
        return using, steady_bonus and using

    def _apply_ally_death_shock_end_of_round(self) -> None:
        """After all turns, survivors absorb shock when teammates died this round."""
        alive_now = {h.hero_id for h in self.teams["a"] + self.teams["b"] if h.alive}
        dead_ids = self._alive_at_round_start - alive_now
        rnd = self._current_rnd
        for did in dead_ids:
            victim = self._hero_by_id(did)
            if victim is None:
                continue
            team = victim.team
            killer = int(victim.last_hit_by_hero_id or 0)
            for h in self.teams[team]:
                if not h.alive or h.hero_id == did:
                    continue
                shock = 8 if h.temperament == UNSTABLE else 4
                h.will_shock += shock
                self._emit_marker(
                    rnd=rnd,
                    category=ALLY_DEATH_SHOCK,
                    actor_id=h.hero_id,
                    target_id=did,
                    meta={
                        "fallen_ally_id": did,
                        "killer_hero_id": killer,
                        "will_shock_added": shock,
                    },
                    text="Ally death shock — cohesion frayed",
                )

    def _emit_marker(
        self,
        *,
        rnd: int,
        category: str,
        actor_id: int,
        target_id: Optional[int] = None,
        tags: Optional[List[str]] = None,
        meta: Optional[Dict[str, Any]] = None,
        text: Optional[str] = None,
        phase: Optional[str] = None,
    ) -> None:
        """Append a compact structured marker for tactical recap (stable category + optional text)."""
        row: Dict[str, Any] = {
            "round": rnd,
            "phase": phase or battle_phase_name(rnd),
            "category": category,
            "actor_id": int(actor_id),
        }
        if target_id is not None:
            row["target_id"] = int(target_id)
        if tags:
            row["tags"] = tags
        if meta:
            row["meta"] = meta
        if text:
            row["text"] = text
        self._tactical_markers.append(row)

    def _trust_pts(self, h1: int, h2: int) -> int:
        a, b = (h1, h2) if h1 < h2 else (h2, h1)
        return int(self._trust.get((a, b), 0))

    def _bond_tier_with_allies(self, hero_id: int, allies: List[CombatHero]) -> int:
        best = 0
        for a in allies:
            best = max(best, self._trust_pts(hero_id, a.hero_id))
        return tier_from_points(best)

    def _trust_tier_pair_ids(self, h1: int, h2: int) -> int:
        return tier_from_points(self._trust_pts(h1, h2))

    def _directive_board_markers(self, team: str) -> Dict[str, Any]:
        raw = self._team_directives.get(team) or {}
        bm = raw.get("board_markers") if isinstance(raw, dict) else None
        return dict(bm) if isinstance(bm, dict) else {}

    # ── public entry point ────────────────────────────────────────────────
    def run(self) -> Dict[str, Any]:
        for rnd in range(1, MAX_ROUNDS + 1):
            if not self._any_alive("a") or not self._any_alive("b"):
                break
            self._run_round(rnd)

        winner = self._determine_winner()
        return {
            "winner_team": winner,
            "rounds":      rnd,
            "log":         [self._event_to_dict(e) for e in self.log],
            "tactical_markers": list(self._tactical_markers),
            "survivors": {
                "a": [h.hero_id for h in self.teams["a"] if h.alive],
                "b": [h.hero_id for h in self.teams["b"] if h.alive],
            },
        }

    # ── round simulation ──────────────────────────────────────────────────
    def _run_round(self, rnd: int):
        self._current_rnd = rnd
        self._assign_bond_allies()
        self._alive_at_round_start = {
            h.hero_id
            for h in self.teams["a"] + self.teams["b"]
            if h.alive
        }
        self._round_damage.clear()
        self._round_hits.clear()
        # Alternate initiative by agility jitter
        all_heroes = (
            [(h, "a") for h in self.teams["a"] if h.alive] +
            [(h, "b") for h in self.teams["b"] if h.alive]
        )
        all_heroes.sort(key=lambda x: x[0].agility + self._rng.randint(0, 5), reverse=True)

        for hero, team in all_heroes:
            if not hero.alive:
                continue
            enemies = [h for h in self.teams[self._enemy(team)] if h.alive]
            allies  = [h for h in self.teams[team] if h.alive and h.hero_id != hero.hero_id]
            if not enemies:
                break

            event = self._act(hero, team, enemies, allies, rnd)
            self.log.append(event)

        self._apply_ally_death_shock_end_of_round()

    def _record_targeted_damage(self, target_id: int, dmg: int) -> None:
        if dmg <= 0:
            return
        self._round_damage[target_id] = self._round_damage.get(target_id, 0) + dmg
        self._round_hits[target_id] = self._round_hits.get(target_id, 0) + 1

    def _act(self, hero: CombatHero, team: str, enemies: List[CombatHero],
             allies: List[CombatHero], rnd: int) -> RoundEvent:
        phase = battle_phase_name(rnd)
        stress = _phase_stress_multiplier(rnd)

        if hero.stamina < 10:
            hero.drain_stamina(2)
            self._emit_marker(
                rnd=rnd,
                category=FATIGUE,
                actor_id=hero.hero_id,
                text="Stamina gate — too exhausted to act",
            )
            return RoundEvent(
                rnd,
                hero.hero_id,
                hero.name,
                "rest",
                None,
                None,
                note=f"{phase} · exhausted · low stamina",
            )

        if hero.temperament == CAUTIOUS and rnd >= 9 and _sta_pct(hero) < 42 and hero.stance == "attack":
            if self._rng.random() < 0.13:
                hero.stance = "defense"
                self._emit_marker(
                    rnd=rnd,
                    category=CAUTIOUS_REGROUP,
                    actor_id=hero.hero_id,
                    text="Cautious temperament — safer footing under fatigue",
                )

        rx_effect, rx_ref = _parse_rx1_effect(
            hero,
            allies,
            enemies,
            rnd,
            round_damage=self._round_damage,
            round_hits=self._round_hits,
        )
        forced_target_id: Optional[int] = None
        intercept_ward_id = 0
        legacy_rest = False
        if rx_effect is None and _parse_reactive_rest(hero):
            rx_effect = "rest"
            legacy_rest = True

        if rx_effect == "switch_defense":
            hero.stance = "defense"
        elif rx_effect == "switch_attack":
            hero.stance = "attack"
        elif rx_effect == "support_pivot":
            hero.stance = "support"

        if rx_effect == "rest":
            hero.drain_stamina(3)
            rest_src = "legacy hp rule" if legacy_rest else "rx1"
            self._emit_marker(
                rnd=rnd,
                category=REACTION_TRIGGER,
                actor_id=hero.hero_id,
                meta={"rest_source": rest_src},
                text="Reactive rest / conserve stamina",
            )
            return RoundEvent(
                rnd,
                hero.hero_id,
                hero.name,
                "rest",
                None,
                None,
                note=f"{phase} · reactive ({rest_src}) · rest/conserve stamina",
            )

        if rx_effect == "protect_ally":
            hero.stance = "defense"
            hero.drain_stamina(5)
            if allies:
                bm = self._directive_board_markers(team)
                prot = _bm_int(bm, "protect_hero_id")
                heal_target = min(allies, key=lambda h: h.hp)
                tag = "weakest ally"
                if rx_ref > 0:
                    for a in allies:
                        if a.hero_id == rx_ref and a.alive:
                            heal_target = a
                            tag = "rx1 ally #%d" % rx_ref
                            break
                elif prot > 0:
                    for a in allies:
                        if a.hero_id == prot and a.alive:
                            heal_target = a
                            tag = "directive protect"
                            break
                heal = max(
                    4,
                    int(hero.willpower * 1.5 * _fatigue_stability_factor(hero, rnd)),
                )
                t_prot = self._trust_tier_pair_ids(hero.hero_id, heal_target.hero_id)
                bond_note = ""
                if t_prot >= 1:
                    heal = int(heal * (1.0 + TRUST_HEAL_BOND_MULT_PER_TIER * min(t_prot, 3)))
                    bond_note = " · trust · guard bolstered (bond with target · coordination)"
                    self._emit_marker(
                        rnd=rnd,
                        category=TRUST_ASSIST,
                        actor_id=hero.hero_id,
                        target_id=heal_target.hero_id,
                        meta={"trust_tier": t_prot, "context": "protect_heal"},
                        text="Trust bolstered reactive protect heal",
                    )
                self._emit_marker(
                    rnd=rnd,
                    category=PROTECT,
                    actor_id=hero.hero_id,
                    target_id=heal_target.hero_id,
                    meta={"tag": tag},
                    text="Reactive protect ally heal",
                )
                heal_target.hp = min(heal_target.max_hp, heal_target.hp + heal)
                return RoundEvent(
                    rnd,
                    hero.hero_id,
                    hero.name,
                    "heal",
                    heal_target.hero_id,
                    heal_target.name,
                    damage=-heal,
                    note=f"{phase} · reactive · protect_ally · {tag}{bond_note}",
                )
            hero.drain_stamina(2)
            return RoundEvent(
                rnd,
                hero.hero_id,
                hero.name,
                "rest",
                None,
                None,
                note=f"{phase} · reactive · protect_ally (no ally)",
            )

        if rx_effect == "intercept":
            intercept_ward_id = int(rx_ref) if rx_ref > 0 else 0
            lh: Optional[int] = None
            if intercept_ward_id > 0:
                ward = next(
                    (a for a in allies if a.hero_id == intercept_ward_id and a.alive),
                    None,
                )
                if ward is not None and ward.last_hit_by_hero_id:
                    cand = int(ward.last_hit_by_hero_id)
                    if any(e.alive and e.hero_id == cand for e in enemies):
                        lh = cand
            if lh is None:
                lh2 = hero.last_hit_by_hero_id
                if lh2 and any(e.alive and e.hero_id == lh2 for e in enemies):
                    lh = int(lh2)
            if lh is not None:
                forced_target_id = lh
            hero.stance = "intercept"

        bond_tier = self._bond_tier_with_allies(hero.hero_id, allies)
        panic_note = ""
        panic_p = 0.14 * stress * (1.15 - hero.discipline / 18.0)
        panic_p *= max(0.52, 1.0 - TRUST_PANIC_DRIFT_DAMPEN_PER_TIER * min(bond_tier, 3))
        bm_loy = self._directive_board_markers(team)
        prot_loy = _bm_int(bm_loy, "protect_hero_id")
        if hero.temperament == LOYAL and prot_loy > 0:
            for a in allies:
                if a.hero_id == prot_loy and a.alive and _hp_pct(a) < 38:
                    panic_p *= 0.79
                    break
        if _hp_pct(hero) < 22 and self._rng.random() < panic_p:
            hero.stance = "defense"
            panic_note = "panic (low HP stress) · forced defense"
            self._emit_marker(
                rnd=rnd,
                category=PANIC,
                actor_id=hero.hero_id,
                text=panic_note,
            )
            if bond_tier >= 1:
                panic_note += " · trust softened drift"
                self._emit_marker(
                    rnd=rnd,
                    category=TRUST_ASSIST,
                    actor_id=hero.hero_id,
                    meta={"context": "panic_dampen"},
                    text="Trust softened panic drift",
                )

        st_cost = STANCE_STAMINA_COST.get(hero.stance, 5)
        hero.drain_stamina(st_cost)
        if rnd >= 9:
            hero.drain_stamina(1)

        using_plan, steady_story = self._roll_plan_follow(hero, allies)
        action = hero.primary_action if using_plan else (hero.fallback_rule or "basic_attack")

        plan_bits: List[str] = [phase]
        if panic_note:
            plan_bits.append(panic_note)
        if using_plan:
            plan_bits.append("followed plan")
            self._emit_marker(
                rnd=rnd,
                category=PLAN_FOLLOW,
                actor_id=hero.hero_id,
                text="Followed planned action (discipline check)",
            )
            if steady_story:
                self._emit_marker(
                    rnd=rnd,
                    category=LOYALTY_STEADY,
                    actor_id=hero.hero_id,
                    meta={"kind": "steadfast_cohesion"},
                    text="Steadfast temperament steadied the plan under ally pressure",
                )
        else:
            plan_bits.append("broke plan · using fallback")
            self._emit_marker(
                rnd=rnd,
                category=PLAN_BREAK,
                actor_id=hero.hero_id,
                text="Drifted from plan — fallback action",
            )
            if hero.is_will_broken():
                plan_bits.append("broken will")
                self._emit_marker(
                    rnd=rnd,
                    category=BROKEN_WILL,
                    actor_id=hero.hero_id,
                    text="Morale broken — chaos pressure",
                )

        if hero.stance == "support" and allies:
            bm = self._directive_board_markers(team)
            prot = _bm_int(bm, "protect_hero_id")
            heal_target = min(allies, key=lambda h: h.hp)
            note_extra = "weakest ally"
            if prot > 0:
                for a in allies:
                    if a.hero_id == prot and a.alive:
                        heal_target = a
                        note_extra = "protect directive"
                        break
            heal = max(5, int(hero.willpower * 2 * _fatigue_stability_factor(hero, rnd)))
            t_sup = self._trust_tier_pair_ids(hero.hero_id, heal_target.hero_id)
            heal_trust = ""
            if t_sup >= 1:
                heal = int(heal * (1.0 + TRUST_HEAL_BOND_MULT_PER_TIER * min(t_sup, 3)))
                heal_trust = " · trust steadied support"
                self._emit_marker(
                    rnd=rnd,
                    category=TRUST_ASSIST,
                    actor_id=hero.hero_id,
                    target_id=heal_target.hero_id,
                    meta={"trust_tier": t_sup, "context": "support_heal"},
                    text="Trust steadied support heal",
                )
            self._emit_marker(
                rnd=rnd,
                category=SUPPORT_HEAL,
                actor_id=hero.hero_id,
                target_id=heal_target.hero_id,
                meta={"heal_context": note_extra},
                text="Support stance heal",
            )
            heal_target.hp = min(heal_target.max_hp, heal_target.hp + heal)
            plan_bits.append(f"support · heal · {note_extra}{heal_trust}")
            return RoundEvent(
                rnd,
                hero.hero_id,
                hero.name,
                "heal",
                heal_target.hero_id,
                heal_target.name,
                damage=-heal,
                note=" · ".join(plan_bits),
            )

        skill_rx = rx_effect == "skill_strike"
        if skill_rx:
            plan_bits.append("reactive skill strike (coordination tempo)")
            self._emit_marker(
                rnd=rnd,
                category=REACTION_TRIGGER,
                actor_id=hero.hero_id,
                meta={"skill_coordination": True},
                text="Reactive skill strike (coordination tempo)",
            )

        target, tgt_reason = self._resolve_attack_target(
            hero,
            team,
            enemies,
            allies,
            using_plan,
            stress,
            rnd,
            forced_target_id=forced_target_id,
            intercept_ward_id=intercept_ward_id,
        )
        plan_bits.append(tgt_reason)

        mult = STANCE_MULTIPLIERS.get(hero.stance, 1.0) * _phase_damage_multiplier(rnd)
        mult *= _fatigue_stability_factor(hero, rnd)
        if skill_rx:
            mult *= SKILL_RX_COORD_MULT
        if rnd >= 9:
            mult *= 0.92 + 0.08 * self._rng.random()
        jitter = self._rng.uniform(0.84, 1.1) if rnd >= 9 else self._rng.uniform(0.88, 1.08)
        raw = int(hero.strength * mult * jitter)
        mitigation = max(1, raw - target.defense // 2)
        if hero.temperament == AGGRESSIVE and _hp_pct(hero) > 52:
            mitigation = int(mitigation * 1.045)
            self._emit_marker(
                rnd=rnd,
                category=AGGRESSIVE_PRESS,
                actor_id=hero.hero_id,
                target_id=target.hero_id,
                text="Aggressive temperament — pressed the advantage",
            )
        dmg = target.take_damage(mitigation, attacker_hero_id=hero.hero_id)
        self._record_targeted_damage(target.hero_id, dmg)

        plan_bits.append(f"dmg vs {target.name}")
        if rnd >= 9 and _sta_pct(hero) < 35:
            plan_bits.append("fatigue: unstable output")
            self._emit_marker(
                rnd=rnd,
                category=FATIGUE,
                actor_id=hero.hero_id,
                target_id=target.hero_id,
                meta={"kind": "shaky_output"},
                text="Fatigue phase — shaky damage output",
            )

        return RoundEvent(
            rnd,
            hero.hero_id,
            hero.name,
            action,
            target.hero_id,
            target.name,
            damage=dmg,
            note=" · ".join(plan_bits),
        )

    def _resolve_attack_target(
        self,
        hero: CombatHero,
        team: str,
        enemies: List[CombatHero],
        allies: List[CombatHero],
        using_plan: bool,
        stress: float,
        rnd: int,
        *,
        forced_target_id: Optional[int] = None,
        intercept_ward_id: int = 0,
    ) -> Tuple[CombatHero, str]:
        if forced_target_id and forced_target_id > 0:
            for e in enemies:
                if e.hero_id == forced_target_id and e.alive:
                    msg = "target · intercept (reactive · punish last hitter"
                    if intercept_ward_id > 0:
                        wnm = next(
                            (a.name for a in allies if a.hero_id == intercept_ward_id),
                            "",
                        )
                        if wnm:
                            msg += f" vs {wnm}"
                    else:
                        msg += " vs self"
                    msg += ")"
                    tier_w = (
                        self._trust_tier_pair_ids(hero.hero_id, intercept_ward_id)
                        if intercept_ward_id > 0
                        else 0
                    )
                    if tier_w >= 1:
                        msg += " · trust bond with ward · sharpened timing"
                    elif self._bond_tier_with_allies(hero.hero_id, allies) >= 1:
                        msg += " · trust sharpened timing (team bond)"
                    if hero.temperament == PROTECTIVE and intercept_ward_id > 0 and tier_w >= 1:
                        self._emit_marker(
                            rnd=rnd,
                            category=PROTECTIVE_INSTINCT,
                            actor_id=hero.hero_id,
                            target_id=e.hero_id,
                            meta={"ward_hero_id": intercept_ward_id},
                            text="Protective temperament — answered threat to bonded ward",
                        )
                    return e, msg

        bm = self._directive_board_markers(team)
        dir_focus = _bm_int(bm, "primary_target_hero_id")
        prot_id = _bm_int(bm, "protect_hero_id")
        tier_prot = self._trust_tier_pair_ids(hero.hero_id, prot_id) if prot_id > 0 else 0
        order_tid = (hero.primary_target or "").strip()
        order_id = int(order_tid) if order_tid.isdigit() else -1

        drift = (stress - 1.0) * 0.18 + max(0, hero.will_shock - 4) / 85.0
        p_stick = hero.plan_adherence_probability() * max(0.15, 1.0 - drift)
        bond_tier = self._bond_tier_with_allies(hero.hero_id, allies)
        p_stick *= 1.0 + TRUST_STICK_TO_ORDER_PER_TIER * min(bond_tier, 3)
        if not using_plan:
            p_stick *= 0.55
        stick_order = order_id > 0 and self._rng.random() < p_stick
        if stick_order:
            for e in enemies:
                if e.hero_id == order_id and e.alive:
                    msg = "target · order lock (discipline)"
                    if bond_tier >= 1:
                        msg += " · trust steadied line"
                    if bond_tier >= 1:
                        self._emit_marker(
                            rnd=rnd,
                            category=TRUST_ASSIST,
                            actor_id=hero.hero_id,
                            target_id=e.hero_id,
                            meta={"context": "order_stick"},
                            text="Trust steadied aim on order target",
                        )
                    return e, msg

        w_dir = 0.18 + 0.58 * (hero.discipline / 18.0) * (0.85 if using_plan else 0.55)
        w_dir *= 1.0 + TRUST_DIRECTIVE_ROLL_WITH_PROTECT_BOND_PER_TIER * min(tier_prot, 3)
        if dir_focus > 0 and self._rng.random() < w_dir:
            for e in enemies:
                if e.hero_id == dir_focus and e.alive:
                    msg = "target · team focus (directive priority)"
                    if tier_prot >= 1:
                        msg += " · trust with protect-mark ally"
                    elif bond_tier >= 2:
                        msg += " · strong bonds held focus (trust)"
                    self._emit_marker(
                        rnd=rnd,
                        category=DIRECTIVE_FOCUS,
                        actor_id=hero.hero_id,
                        target_id=e.hero_id,
                        meta={"directive": "team_focus"},
                        text="Team directive focus target",
                    )
                    if tier_prot >= 1 or bond_tier >= 2:
                        self._emit_marker(
                            rnd=rnd,
                            category=TRUST_ASSIST,
                            actor_id=hero.hero_id,
                            target_id=e.hero_id,
                            meta={"context": "directive_focus"},
                            text="Trust helped hold directive focus",
                        )
                    return e, msg

        rev_p = (0.08 + 0.18 * (1.0 - hero.discipline / 18.0)) * (1.15 if hero.will_shock > 10 else 0.85)
        rev_p *= max(0.48, 1.0 - TRUST_REVENGE_DRIFT_DAMPEN_PER_TIER * min(bond_tier, 3))
        if hero.temperament == VENGEFUL:
            rev_p *= 1.38
        if hero.last_hit_by_hero_id and self._rng.random() < rev_p:
            for e in enemies:
                if e.hero_id == hero.last_hit_by_hero_id and e.alive:
                    self._emit_marker(
                        rnd=rnd,
                        category=TARGET_SHIFT,
                        actor_id=hero.hero_id,
                        target_id=e.hero_id,
                        meta={"kind": "revenge_drift"},
                        text="Revenge drift — stress bias",
                    )
                    if hero.temperament == VENGEFUL:
                        self._emit_marker(
                            rnd=rnd,
                            category=VENGEANCE_SURGE,
                            actor_id=hero.hero_id,
                            target_id=e.hero_id,
                            meta={"kind": "vengeful_focus"},
                            text="Vengeful temperament locked onto last attacker",
                        )
                    return e, "target · revenge drift (stress · low discipline bias)"

        if hero.is_will_broken() and self._rng.random() < 0.28:
            alive_e = [e for e in enemies if e.alive]
            if alive_e:
                ch = self._rng.choice(alive_e)
                self._emit_marker(
                    rnd=rnd,
                    category=BROKEN_WILL,
                    actor_id=hero.hero_id,
                    target_id=ch.hero_id,
                    meta={"kind": "chaos_target"},
                    text="Chaos target — will broken",
                )
                return ch, "target · chaos pick (will broken)"

        pick = min(enemies, key=lambda h: h.hp)
        self._emit_marker(
            rnd=rnd,
            category=TARGET_SHIFT,
            actor_id=hero.hero_id,
            target_id=pick.hero_id,
            meta={"kind": "pressure_lowest_hp"},
            text="Pressure pick — lowest HP threat",
        )
        return pick, "target · focus fire (pressure · lowest HP)"

    def _enemy(self, team: str) -> str:
        return "b" if team == "a" else "a"

    def _any_alive(self, team: str) -> bool:
        return any(h.alive for h in self.teams[team])

    def _determine_winner(self) -> str:
        a_alive = self._any_alive("a")
        b_alive = self._any_alive("b")
        if a_alive and not b_alive:
            return "a"
        if b_alive and not a_alive:
            return "b"
        # Tiebreak: team with more surviving HP
        hp_a = sum(h.hp for h in self.teams["a"] if h.alive)
        hp_b = sum(h.hp for h in self.teams["b"] if h.alive)
        if hp_a > hp_b:
            return "a"
        if hp_b > hp_a:
            return "b"
        return "draw"

    @staticmethod
    def _event_to_dict(e: RoundEvent) -> Dict[str, Any]:
        return {
            "round":       e.round_num,
            "actor_id":    e.actor_id,
            "actor_name":  e.actor_name,
            "action":      e.action,
            "target_id":   e.target_id,
            "target_name": e.target_name,
            "damage":      e.damage,
            "note":        e.note,
        }
