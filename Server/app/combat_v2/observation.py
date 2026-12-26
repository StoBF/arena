"""Private, read-only combat observations. Never feed an outcome back into a choice.

Version 1 assesses only telegraphed basic attacks. Projectiles, skills and
counters require distinct causal identities and are intentionally not guessed.
The actor-facing observation is separated from all post-decision evidence.
"""
from __future__ import annotations

from copy import deepcopy
import json

from app.services.combat_v2 import defense_config as rules

OBSERVATION_SCHEMA = "combat_observation_v1"
MAX_RECORDS = 128
MAX_BYTES = 96 * 1024


def _kind(event):
    return getattr(event.event_type, "value", event.event_type)


def observation_view(actor, tick, *, seen_now):
    """Only copy published team memory and the actor's own immediately known state.

    In particular, a last-known position isn't a read of an invisible enemy's
    current position. Never serialize the runtime object or its pending actions.
    """
    memory = (actor.perception_state or {}).get("last_known_enemy_positions", {})
    known = []
    for cid in sorted(memory)[:10]:
        point = memory[cid]
        if "x" in point and "z" in point:
            known.append({"combatant_id": cid, "x_cm": int(point["x"]), "z_cm": int(point["z"]),
                          "visible_now": cid in seen_now})
    return {"tick": int(tick), "actor": actor.snapshot.combatant_id, "hp": int(actor.hp),
            "stamina": float(actor.stamina), "posture": float(actor.posture_current),
            "guard": bool(actor.guard_active), "downed": bool(actor.is_downed),
            "x_cm": int(actor.position_x_cm), "z_cm": int(actor.position_z_cm),
            "known": known}


class CombatObservation:
    """One bounded collector per kernel run; ordinary gameplay events remain untouched."""

    def __init__(self, *, max_records=MAX_RECORDS):
        if type(max_records) is not int or not 1 <= max_records <= MAX_RECORDS:
            raise ValueError("Invalid combat observation bound")
        self.limit = max_records
        self.reset(None)

    def reset(self, battle_uuid):
        self.battle_uuid = battle_uuid
        self._rows = {}
        self.truncated = False

    def signal(self, *, actor, enemy_id, tick, attack, seen_now, reaction_delay, guard, dodge):
        """Use only the existing public windup, not attack queues, combos or rolls."""
        cid = actor.snapshot.combatant_id
        if (enemy_id not in seen_now or _kind(attack) != "ATTACK_START"
                or attack.actor_combatant_id != enemy_id or cid not in attack.target_ids
                or attack.payload.get("attack_type") != "basic"):
            return
        due = attack.payload.get("active_tick")
        if type(due) is not int or tick < attack.tick or tick > due:
            return
        key = (cid, attack.seq)
        if key not in self._rows:
            if len(self._rows) >= self.limit:
                self.truncated = True
                return
            self._rows[key] = {
                "id": f"{attack.seq}:{cid}", "source": enemy_id,
                "signal": {"seq": attack.seq, "tick": attack.tick, "observed_tick": tick,
                           "variant": attack.payload.get("attack_variant"), "active_tick": due},
                "view": observation_view(actor, tick, seen_now=seen_now),
                "delay_ticks": reaction_delay, "opportunity": None, "intent": None,
                "start": None, "refusal": None, "interruption": None, "outcome": None,
            }
        row = self._rows[key]
        if row["start"] or row["interruption"]:
            return
        first = row["signal"]["observed_tick"]
        if first + reaction_delay > due:
            row["refusal"] = {"tick": tick, "reason": "late_reaction"}
        elif tick >= first + reaction_delay:
            row["opportunity"] = {"tick": tick, "active_guard": bool(guard), "active_dodge": bool(dodge),
                                  "stamina": float(actor.stamina)}
            if not guard:
                reason = "insufficient_stamina" if actor.stamina < rules.GUARD_MIN_STAMINA else "guard_unavailable"
                row["refusal"] = {"tick": tick, "reason": reason}
            else:
                row["refusal"] = None

    def intent(self, *, actor_id, seq, tick, choice):
        row = self._rows.get((actor_id, seq))
        if not row or row["start"] or (row["opportunity"] or {}).get("tick") != tick:
            return
        if choice in ("no_guard", "wait_for_perfect"):
            row["refusal"] = {"tick": tick, "reason": choice}
            return
        name = "active_dodge" if choice == "dodge" else "active_guard"
        row["intent"] = {"tick": tick, "action": name}
        row["refusal"] = None

    def started(self, *, actor, seq, tick, events):
        row = self._rows.get((actor.snapshot.combatant_id, seq))
        if not row or not row["intent"] or row["start"] or row["intent"]["tick"] != tick:
            return
        dodge = row["intent"]["action"] == "active_dodge"
        reason = "dodge_attempt" if dodge else "guard_enter"
        spend = next((e for e in events if _kind(e) == "STAMINA_SPENT"
                      and e.actor_combatant_id == actor.snapshot.combatant_id and e.tick == tick
                      and e.payload.get("reason") == reason), None)
        if spend is None:
            row["refusal"] = {"tick": tick, "reason": "start_rejected"}
            return
        row["start"] = {"tick": tick, "seq": spend.seq, "cost": float(spend.payload["amount"]),
                        "until_exclusive": actor.dodge_until_tick if dodge else actor.guard_until_tick}

    def guard_exited(self, event):
        for (defender, _), row in reversed(self._rows.items()):
            if (defender == event.actor_combatant_id and row["start"] and not row["interruption"]
                    and not row["outcome"] and row["intent"]["action"] == "active_guard"
                    and row["start"]["tick"] <= event.tick <= row["start"]["until_exclusive"]):
                row["interruption"] = {"tick": event.tick, "seq": event.seq,
                                       "reason": event.payload.get("reason") or "unknown"}
                return

    def cancelled(self, *, actor_id, seq, event):
        row = self._rows.get((actor_id, seq))
        if row and row["source"] == event.actor_combatant_id:
            row["interruption"] = {"tick": event.tick, "seq": event.seq,
                                   "reason": event.payload.get("reason") or "unknown"}

    def resolved(self, *, attack_seq, event, source, target, resolution, rational):
        """Diagnosis only. The same incoming hit would have landed without
        the bonus is a stricter test than merely finding DODGE near a spend.
        """
        row = self._rows.get((target.snapshot.combatant_id, attack_seq))
        if (not row or row["source"] != event.actor_combatant_id or row["outcome"]
                or event.tick != row["signal"]["active_tick"]
                or target.snapshot.combatant_id not in event.target_ids):
            return
        action = row["intent"]["action"] if row["start"] else None
        active = (action and not row["interruption"] and
                  row["start"]["tick"] <= event.tick < row["start"]["until_exclusive"])
        credited = False
        if active and action == "active_guard" and target.guard_started_tick == row["start"]["tick"]:
            credited = resolution.outcome in ("block", "perfect_block")
        elif (active and action == "active_dodge" and _kind(event) == "DODGE"
              and target.dodge_until_tick == row["start"]["until_exclusive"]):
            # Private diagnostic calculation. No new roll, no hypothetical
            # state transition, and neither threshold nor roll is exported.
            from app.services.combat_v2.stat_formulas import compute_hit_chance
            from app.services.combat_v2.damage_resolution import BACKPEDAL_EVASION_MULTIPLIER
            if rational:
                from app.services.combat_v2 import rational_runtime as rr
                multiplier = rr.C("direct.backpedal") if resolution.backpedal_evasion_bonus_applied else rr.F(1)
                without = rr.hit_chance(source.snapshot, target.snapshot, multiplier)
            else:
                multiplier = BACKPEDAL_EVASION_MULTIPLIER if resolution.backpedal_evasion_bonus_applied else 1.0
                without = compute_hit_chance(source.snapshot, target.snapshot, target_evasion_multiplier=multiplier)
            credited = resolution.hit_roll < without
        row["outcome"] = {"tick": event.tick, "seq": event.seq, "event": _kind(event),
                          "resolution": resolution.outcome, "credited_to": action if credited else None}

    def export(self):
        rows = []
        size = 0
        truncated = self.truncated
        for row in self._rows.values():
            size += len(json.dumps(row, ensure_ascii=True, allow_nan=False).encode()) + 2
            if size > MAX_BYTES - 1024:
                truncated = True
                break
            rows.append(deepcopy(row))
        return {"schema": OBSERVATION_SCHEMA, "battle_uuid": self.battle_uuid,
                "records": rows, "truncated": truncated}
