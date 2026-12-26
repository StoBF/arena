"""Bounded in-fight Arena plans. Never inspect a hidden command, seed or future roll.

Arena jobs recover by replaying the immutable initial state through the verified
event prefix (including these public commitments). This memory is rebuilt in
that pass; it is neither an account attribute nor an additional reward input.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

from app.services.arena_policy import COVER_TICKS, EXPOSURE_TICKS, PLAN_TICKS, VERSION
from app.services.combat_v2 import defense_config as defense
from app.services.combat_v2.effect_runtime import (
    can_basic_attack, current_basic_attack_range_cm, current_move_speed_cm_per_tick,
)
from app.services.combat_v2.parry_runtime import reaction_delay
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost, stamina_ratio


def _id(actor):
    return actor.snapshot.combatant_id


def _protect(actor):
    return actor.snapshot.order_stance in ("defense", "support", "reserve")


def _xy(actor):
    return {"x": actor.position_x_cm, "z": actor.position_z_cm}


def _distance(actor, target):
    return math.isqrt((actor.position_x_cm - target.position_x_cm) ** 2 +
                      (actor.position_z_cm - target.position_z_cm) ** 2)


def tag(reason, **values):
    return {"version": VERSION, "reason": reason, **values}


@dataclass(slots=True)
class Plan:
    target: str | None = None
    retain_until: int = -1
    impacts: list[int] = field(default_factory=list)
    resume: bool = False
    adapted: bool = False
    defense_cue: dict | None = None
    positions: list[tuple[int, int]] = field(default_factory=list)
    stuck: int = 0
    side_until: int = -1
    probe_after: int = -1
    side: int = 1
    switches: list[int] = field(default_factory=list)

    def exposed(self, tick):
        return len(self.impacts) == 2 and tick - self.impacts[0] <= EXPOSURE_TICKS

    def expire(self, tick):
        was_active = len(self.impacts) == 2
        self.impacts = [t for t in self.impacts if tick - t <= EXPOSURE_TICKS]
        if was_active and len(self.impacts) < 2:
            self.resume = self.adapted
            self.adapted = False
            return True
        return False


class ArenaTactics:
    """One bounded record per actor plus one announced danger per enemy."""
    def __init__(self, context, *, route_memory=False):
        self.plans = {cid: Plan() for cid in context.ordered_combatant_ids}
        self.alerts = {}
        self.team = len(self.plans) > 2
        self.route_memory = route_memory and self.team

    def observe(self, context):
        tick = context.current_tick
        seen = {}
        for actor in context.combatants_by_id.values():
            if actor.snapshot.team_id not in seen:
                seen[actor.snapshot.team_id] = context.perception_runtime.seen_this_tick(actor, tick)
        for cid, plan in self.plans.items():
            actor = context.combatants_by_id[cid]
            if actor.hp <= 0:
                self.alerts.pop(cid, None)
                continue
            if plan.expire(tick):
                context.record_decision_trace(actor=actor, reason="arena_exposure_expired")
            # Grace keeps a *position* for search. It must not reveal a new
            # windup, attack on an ally or a moving target behind an obstacle.
            actor.visible_target_ids = sorted(seen[actor.snapshot.team_id])
            actor.target_visible = actor.current_target_id in actor.visible_target_ids
            if not actor.target_visible:
                actor.primary_target_id = None
            if not self.team:
                continue
            old = self.alerts.get(cid)
            if old and tick > old[2]:
                del self.alerts[cid]
            # Publish only a windup actually seen on the defending team.
            if cid not in seen[context.enemy_team_id(actor.snapshot.team_id)]:
                continue
            if actor.attack_phase != "startup" or actor.attack_start_seq is None:
                continue
            strike = context.events[actor.attack_start_seq]
            if not strike.target_ids:
                continue
            ally = context.combatants_by_id.get(strike.target_ids[0])
            if not ally or cid not in seen[ally.snapshot.team_id]:
                continue
            if not old or old[3] != strike.seq:
                self.alerts[cid] = (_id(ally), tick, strike.payload["active_tick"] + COVER_TICKS, strike.seq)

    def damage(self, actor, tick, amount, outcome):
        if amount > 0 and outcome not in ("block", "perfect_block"):
            plan = self.plans[_id(actor)]
            # Simultaneous hits are a single exchange, not independent samples.
            if not plan.impacts or tick - plan.impacts[-1] >= 3:
                plan.impacts = [*plan.impacts[-1:], tick]
                if plan.exposed(tick):
                    plan.resume = False

    def cover(self, context, actor, target):
        alert = self.alerts.get(_id(target))
        if (not alert or alert[0] == _id(actor) or _id(target) not in actor.visible_target_ids
                or not alert[1] + reaction_delay(actor) <= context.current_tick <= alert[2]):
            return None
        ally = context.combatants_by_id[alert[0]]
        if ally.hp <= 0 or ally.snapshot.team_id != actor.snapshot.team_id:
            return None
        if _distance(ally, target) > current_basic_attack_range_cm(target) + 60:
            return None
        return ally

    def _route_target(self, context, actor, ranked, contacts):
        """A stalled body's alternative plan needs an actionable foothold.

        No line-of-sight grace or private opponent plan participates. This
        prefilter sees only current contacts and teammates. The authoritative
        movement path still rechecks the full world and owns all payments.
        """
        from types import SimpleNamespace
        from app.services.combat_v2.effect_runtime import can_move
        from app.services.combat_v2.footprint_navigation import blocked, blocked_by_actors
        from app.services.combat_v2.stamina_runtime import (
            movement_stamina_cost, can_spend_movement_stamina_with_attack_reserve,
        )
        tick = context.current_tick
        plan = self.plans[_id(actor)]
        current = plan.target
        if plan.stuck < 3 or not any(cid == current for _, _, cid in ranked):
            return ranked[0][2]
        if contacts:
            # Immediate action outranks route hysteresis. Loss or defeat of
            # the previous target also bypasses this gate above.
            return next(cid for _, _, cid in ranked if cid in contacts)
        if tick < plan.probe_after or not can_move(actor, tick):
            return current
        plan.probe_after = tick + PLAN_TICKS
        speed = int(current_move_speed_cm_per_tick(actor))
        if speed < 1:
            return current
        occupants = SimpleNamespace(combatants_by_id={
            cid: other for cid, other in context.combatants_by_id.items()
            if other.snapshot.team_id == actor.snapshot.team_id or cid in actor.visible_target_ids
        })
        start = _xy(actor)
        radius = actor.snapshot.occupancy_radius_cm
        for _, _, cid in ranked:
            enemy = occupants.combatants_by_id[cid]
            dx, dz = enemy.position_x_cm - start["x"], enemy.position_z_cm - start["z"]
            norm = max(1, math.isqrt(dx * dx + dz * dz) + 1)
            distance = min(speed, max(1, norm - current_basic_attack_range_cm(actor)))
            step_x, step_z = int(distance * dx / norm), int(distance * dz / norm)
            if not (step_x or step_z):
                continue
            end = {"x": start["x"] + step_x, "z": start["z"] + step_z}
            if ((end["x"], end["z"]) in plan.positions
                    or blocked(context.arena_runtime, start, end, radius)
                    or blocked_by_actors(occupants, start, end, radius, _id(actor))
                    or context.arena_runtime.is_passable(end).hazard_risk > 0):
                continue
            cost = movement_stamina_cost(round(math.hypot(step_x, step_z)))
            if can_spend_movement_stamina_with_attack_reserve(actor, cost):
                return cid
        return current

    def target(self, context, actor, preferred, purpose):
        from app.services.combat_v2.targeting_runtime import score_enemy_target
        tick = context.current_tick
        plan = self.plans[_id(actor)]
        reach = current_basic_attack_range_cm(actor)
        speed = max(1, current_move_speed_cm_per_tick(actor))
        role = actor.snapshot.primary_role.lower()
        defender = role in ("vanguard", "guardian", "support", "tank") or _protect(actor)
        plan.switches = [t for t in plan.switches if tick - t < 12]
        options = []
        contacts = set()
        for cid in actor.visible_target_ids:
            enemy = context.combatants_by_id[cid]
            if enemy.hp <= 0 or enemy.snapshot.team_id == actor.snapshot.team_id:
                continue
            distance = _distance(actor, enemy)
            clear = context.arena_runtime.has_melee_line_or_contact(_xy(actor), _xy(enemy))
            eta = max(0, distance - reach + speed - 1) // speed
            in_contact = clear and distance <= reach
            # Retain ordinary orders, designated ally, accumulated threat and
            # equipped skill priorities. Soft retention may lose to immediate danger.
            base = score_enemy_target(context=context, actor=actor, target=enemy,
                                      preferred_target=preferred, purpose=purpose)
            weight = base.total - 12 * min(25, eta) - 260 * (not clear)
            if in_contact:
                contacts.add(cid)
                weight += 360 if stamina_ratio(actor) >= .25 else 470
            if cid == plan.target:
                weight += 115 * (tick < plan.retain_until) + 100 * (len(plan.switches) >= 2)
                if plan.stuck >= 3:
                    weight -= 360
            elif not in_contact:
                weight -= 16 * sum(1 for friend in context.alive_combatants(actor.snapshot.team_id)
                                   if friend is not actor and friend.current_target_id == cid)
            ally = self.cover(context, actor, enemy)
            if ally and clear and eta <= 6:
                weight += (245 if defender else 75) + 100 * (2 * ally.hp < ally.snapshot.max_hp)
                weight += 110 * _protect(actor)
            if self.opening(context, actor, enemy):
                weight += 155 if role in ("striker", "duelist") else 70
            options.append((-weight, eta, cid))
        if not options:
            plan.target = None
            return None
        chosen = (self._route_target(context, actor, sorted(options), contacts)
                  if self.route_memory else min(options)[2])
        if chosen != plan.target:
            if plan.target:
                plan.switches = [*plan.switches[-2:], tick]
            why = ("target_lost" if plan.target not in actor.visible_target_ids else
                   "blocked_route" if plan.stuck >= 3 else "better_intercept")
            if context.decision_trace_recorder:
                context.record_decision_trace(actor=actor, target=chosen, reason="arena_replan",
                    raw_payload={"previous":plan.target,"reason":why,"ranked":sorted(options)})
            plan.target, plan.retain_until = chosen, tick + PLAN_TICKS
            # A different name is not progress. Remember the stationary
            # trajectory until a real step or a paid attack occurs.
            if not self.route_memory or chosen in contacts:
                plan.stuck = 0
                plan.positions.clear()
        return context.combatants_by_id[chosen]

    @staticmethod
    def opening(context, actor, target):
        if target.attack_phase != "recovery" or target.attack_recovery_until_tick <= context.current_tick:
            return False
        key = f"{_id(target)}:{target.attack_started_tick}:{target.attack_recovery_until_tick}"
        seen = actor.recovery_observed.get(key)
        return seen is not None and context.current_tick >= seen + reaction_delay(actor)

    def attack(self, context, actor, target):
        ally = self.cover(context, actor, target)
        plan = self.plans[_id(actor)]
        if self.route_memory:
            plan.stuck = 0
            plan.positions.clear()
        if ally:
            return tag("screen_ally", ally_id=_id(ally), attack_seq=self.alerts[_id(target)][3])
        if self.opening(context, actor, target):
            return tag("exploit_opening")
        if plan.resume:
            plan.resume = False
            return tag("resume_pressure")
        return tag("press")

    def confirmed_defense(self, actor, source):
        cue = self.plans[_id(actor)].defense_cue
        if cue and cue["attack_seq"] == source.attack_start_seq and cue["source_id"] == _id(source):
            return {"arena_tactic": cue}
        return {}

    def intercept(self, context, actor, source):
        # A visible launch is observed by the parry subsystem on the launch
        # tick. Guard first polls next tick. Do not lose that earlier window,
        # or use it to start guard before guard's own reaction delay.
        from app.services.combat_v2 import parry_runtime as parry
        tick = context.current_tick
        if (source.attack_active_tick != tick + 1 or actor.next_basic_attack_tick <= tick + 2
                or actor.injuries or actor.hp * 2 <= actor.snapshot.max_hp or _protect(actor)
                or actor.active_traversal is not None or tick < actor.traversal_recovery_until_tick
                or stamina_ratio(actor) < .24 or _id(source) not in actor.visible_target_ids):
            return False
        signal = parry.incoming_attack(source)
        if parry.unavailable_reason(context, actor, source, signal) is not None:
            return False
        cue = tag("parry_window", source_id=_id(source), attack_seq=signal["seq"])
        if not parry.start_parry(context=context, actor=actor, source=source, tactic=cue):
            return False
        self.plans[_id(actor)].defense_cue = cue
        return True

    def exit_chain(self, context, actor, costs):
        # A chain *offer* is optional. Once the actual debit occurs nothing
        # here can cancel it. A threatened, tired protector can decline.
        if not _protect(actor) or not costs:
            return False
        danger = self.plans[_id(actor)].exposed(context.current_tick) or actor.hp * 2 <= actor.snapshot.max_hp
        return danger and actor.stamina - min(costs) < defense.GUARD_MIN_STAMINA

    def defend(self, context, actor, enemy, active, first_seen, delay, threats):
        """Rank ONLY already-reactable signals, then revalidate through the executors."""
        from app.services.combat_v2 import guard_runtime as guard, parry_runtime as parry
        tick = context.current_tick
        if tick < first_seen + delay or not parry.contact(context, enemy, actor):
            return
        signal = parry.incoming_attack(enemy)
        if not signal or signal["target_id"] != _id(actor):
            return
        if signal["seq"] is None or signal["active_tick"] != active:
            return
        remaining = active - tick
        if remaining < 0 or remaining > 1:
            return
        if actor.active_traversal is not None or tick < actor.traversal_recovery_until_tick:
            return
        stance = _protect(actor)
        worn = 2 * actor.hp <= actor.snapshot.max_hp or bool(actor.injuries)
        tired = stamina_ratio(actor) < .24
        pressure = (tick + defense.GUARD_MAX_TICKS // 2 >= actor.next_basic_attack_tick and can_basic_attack(actor, tick)
                    and actor.stamina >= basic_attack_stamina_cost("jab"))
        evidence = self.plans[_id(actor)].exposed(tick)
        # Committing a new attack now could displace a legal defense. A fresh
        # attacker may still trade; a threatened protector prefers a block.
        risk = 2 * stance + 2 * worn + tired + (len(threats) > 1)
        prior = 2 if pressure else 0
        adapt = evidence and risk < prior
        choice = "press"
        if guard.can_dodge(actor, tick) and actor.posture_current <= .28 * actor.posture_max:
            choice = "dodge"
        elif (remaining == 1 and not stance and not worn and not tired and not adapt
              and parry.unavailable_reason(context, actor, enemy, signal) is None):
            choice = "parry"
        elif (risk >= prior or adapt) and guard._facing_attack(enemy, actor):
            if remaining == 0 or pressure or len(threats) > 1:
                choice = "guard"
        reason = {"guard":"adapt_guard" if adapt else "cover_threat",
                  "parry":"parry_window", "dodge":"evade_pressure", "press":"press"}[choice]
        cue = tag(reason, source_id=_id(enemy), attack_seq=signal["seq"])
        before = len(context.events)
        if choice == "guard":
            committed = guard.enter_guard(context=context, actor=actor, reason="defensive_choice", tactic=cue)
        elif choice == "dodge":
            committed = guard.enter_dodge(context=context, actor=actor, tactic=cue)
        elif choice == "parry":
            committed = parry.start_parry(context=context, actor=actor, source=enemy, tactic=cue)
        else:
            committed = False
        if committed:
            plan = self.plans[_id(actor)]
            plan.defense_cue = cue
            if reason == "adapt_guard":
                plan.adapted = True
        if context.observation is not None and choice != "parry":
            context.observation.intent(actor_id=_id(actor), seq=signal["seq"], tick=tick,
                                       choice=choice if committed else "no_guard")
            if committed:
                context.observation.started(actor=actor, seq=signal["seq"], tick=tick, events=context.events[before:])
        if context.decision_trace_recorder:
            context.record_decision_trace(actor=actor, target=_id(enemy), reason="arena_response",
                selected_combat_action=choice if committed else None,
                raw_payload={"cue":cue,"seen":first_seen,"delay":delay,"active":active,
                             "risk":risk,"pressure":prior,"recent_impacts":list(self.plans[_id(actor)].impacts)})

    def sidestep(self, context, actor, destination, x, z, speed):
        """Four full-radius sweeps, plus four short ones on sustained team obstruction."""
        from app.services.combat_v2.footprint_navigation import active, blocked, blocked_by_actors
        if not active(context.arena_runtime) or actor.active_traversal is not None:
            return None
        tick = context.current_tick
        plan = self.plans[_id(actor)]
        start = _xy(actor)
        here = (start["x"], start["z"])
        plan.positions = [*plan.positions[-3:], here]
        stalled = (x,z) == here or (len(plan.positions) >= 2 and (x,z) == plan.positions[-2])
        plan.stuck = min(6, plan.stuck + 1) if stalled else 0
        if not stalled or speed < 1:
            return None
        if tick >= plan.side_until:
            plan.side = -plan.side
            plan.side_until = tick + 4
        dx, dz = destination["x"] - here[0], destination["z"] - here[1]
        radius = actor.snapshot.occupancy_radius_cm
        strides = (speed, max(1, speed // 2)) if self.route_memory and plan.stuck >= 3 else (speed,)
        for stride in strides:
            for side, forward in ((plan.side, 1), (plan.side, 0), (-plan.side, 1), (-plan.side, 0)):
                ax, az = forward * dx - side * dz, forward * dz + side * dx
                length = max(1, math.isqrt(ax * ax + az * az) + 1)
                point = {"x":here[0] + int(stride * ax / length), "z":here[1] + int(stride * az / length)}
                if ((point["x"], point["z"]) in plan.positions or
                        blocked(context.arena_runtime, start, point, radius) or
                        blocked_by_actors(context, start, point, radius, _id(actor)) or
                        context.arena_runtime.is_passable(point).hazard_risk > 0):
                    continue
                plan.side = side
                return point["x"], point["z"]
        return None
