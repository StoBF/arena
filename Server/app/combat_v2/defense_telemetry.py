"""Read-only defense measurements; never consulted by action selection."""
from collections import Counter, defaultdict


class DefenseTelemetry:
    def __init__(self):
        self.counts = Counter()
        self.by_variant = defaultdict(Counter)
        self.guard_ticks = set()
        self.guard_deadlines = {}
        self.alive_actor_ticks = 0
        self.hits_since_stable = Counter()
        self.break_postures = []
        self.break_hits = []
        self.last_exit = {}
        self.chains = Counter()
        self.dodge_until = {}
        self.last_damage_tick = 0
        self.defense_since_damage = False
        self.ordering = []

    def observe_resolution(self, *, context, source, target, resolution, attack_type, skill_id=None):
        """Call immediately before the unchanged guard resolver (audit harness only)."""
        from app.services.combat_v2.guard_runtime import _facing_attack
        if not resolution.hit or not target.guard_active:
            return
        if not _facing_attack(source, target):
            self.counts["outside_arc_guard_bypasses"] += 1
        seen = target.incoming_attack_observed.get(f"{source.snapshot.combatant_id}:{source.attack_started_tick}")
        self.ordering.append({"tick": context.current_tick, "source": source.snapshot.combatant_id,
            "target": target.snapshot.combatant_id, "attack_type": attack_type,
            "attack_variant": "counter" if attack_type == "counter" else source.last_basic_attack_variant,
            "attack_start_tick": source.attack_started_tick if attack_type == "basic" else None,
            "active_tick": source.attack_active_tick if attack_type == "basic" else None,
            "observed_since_tick": seen, "guard_enter_tick": target.guard_started_tick,
            "front_arc": _facing_attack(source, target), "event_seq_before_resolution": len(context.events)})

    def observe_tick(self, context, before_guard, alive_count, events):
        tick = context.current_tick
        self.alive_actor_ticks += alive_count
        for cid in before_guard:
            self.guard_ticks.add((tick, cid))
        positive_damage = False
        defensive = bool(before_guard)
        for event in events:
            kind, p = event.event_type.value, event.payload
            actor = event.actor_combatant_id
            target = p.get("target_id", event.target_ids[0] if event.target_ids else actor)
            if kind == "GUARD_ENTER":
                self.guard_deadlines[actor] = p["guard_until_tick"]
                self.counts["guard_entries"] += 1
                self.guard_ticks.add((tick, actor))
                defensive = True
                self.chains[actor] = self.chains[actor] + 1 if actor in self.last_exit and tick - self.last_exit[actor] <= 4 else 1
                self.counts["longest_guard_reentry_chain"] = max(self.counts["longest_guard_reentry_chain"], self.chains[actor])
            elif kind == "GUARD_EXIT":
                self.counts["guard_exits"] += 1
                self.last_exit[actor] = tick
                if p.get("reason") == "guard_budget_expired" and tick < self.guard_deadlines.get(actor, tick):
                    self.counts["guard_stamina_exhaustions"] += 1
            elif kind in {"BLOCK", "PERFECT_BLOCK"}:
                key = "perfect_blocks" if kind == "PERFECT_BLOCK" else "normal_blocks"
                self.counts[key] += 1
                self.counts["front_arc_blocks"] += 1
                variant = "counter" if p["attack_variant"] == "counter_punch" else p["attack_variant"]
                self.by_variant[variant][key] += 1
                self.hits_since_stable[target] += 1
                self.guard_ticks.add((tick, target))
                defensive = True
            elif kind == "POSTURE_DAMAGE":
                self.counts["posture_damage_total"] += p["amount"]
            elif kind == "POSTURE_RECOVERED" and p["posture_after"] >= p["posture_max"]:
                self.hits_since_stable[target] = 0
            elif kind == "GUARD_BREAK":
                defensive = True
                if p["reason"] == "posture_depleted":
                    self.counts["posture_breaks"] += 1
                    self.break_postures.append(p["posture_before"])
                    self.break_hits.append(self.hits_since_stable[target])
                else:
                    self.counts["guard_stamina_exhaustions"] += 1
                    self.counts["guard_stamina_exhaustion_breaks"] += 1
                self.hits_since_stable[target] = 0
                self.chains[target] = 0
            elif kind == "STAMINA_SPENT":
                reason = p.get("reason", "")
                if reason in {"guard_enter", "guard_drain", "block", "block_perfect"}:
                    self.counts["guard_stamina_spent"] += float(p.get("amount", 0))
                if reason == "dodge_attempt":
                    self.counts["dodge_attempts"] += 1
                    self.dodge_until[actor] = tick + 2
                    defensive = True
            elif kind == "DODGE":
                self.counts["successful_dodges"] += 1
                self.counts["successful_active_dodges"] += int(tick < self.dodge_until.get(target, -1))
                defensive = True
            elif kind == "COUNTER_WINDOW_OPEN" and p.get("reason") == "perfect_block":
                self.counts["counter_windows_from_perfect_block"] += 1
            elif kind == "COUNTER_ATTACK" and p.get("counter_trigger_reason") == "perfect_block":
                self.counts["counters_attempted_from_perfect_block"] += 1
                self.counts["counters_landed_from_perfect_block"] += int(p.get("outcome") in {"hit", "block", "perfect_block"})
            if kind in {"DAMAGE", "HAZARD_DAMAGE"} and p.get("amount", 0) > 0:
                positive_damage = True
        if positive_damage:
            self.last_damage_tick, self.defense_since_damage = tick, False
        else:
            self.defense_since_damage |= defensive
            if self.defense_since_damage:
                self.counts["longest_no_damage_defensive_exchange"] = max(self.counts["longest_no_damage_defensive_exchange"], tick - self.last_damage_tick)

    def result(self, total_ticks):
        keys = ("guard_entries guard_exits normal_blocks perfect_blocks posture_damage_total posture_breaks "
                "guard_stamina_spent guard_stamina_exhaustions guard_stamina_exhaustion_breaks dodge_attempts successful_dodges successful_active_dodges "
                "counter_windows_from_perfect_block counters_attempted_from_perfect_block counters_landed_from_perfect_block "
                "front_arc_blocks outside_arc_guard_bypasses longest_guard_reentry_chain longest_no_damage_defensive_exchange").split()
        result = {key: round(self.counts[key], 6) for key in keys}
        result.update(total_ticks=total_ticks, alive_actor_ticks=self.alive_actor_ticks,
            guard_uptime_ticks=len(self.guard_ticks),
            guard_uptime_percent=round(100 * len(self.guard_ticks) / max(1, self.alive_actor_ticks), 4),
            perfect_block_rate=round(self.counts["perfect_blocks"] / max(1, self.counts["normal_blocks"] + self.counts["perfect_blocks"]), 6),
            posture_breaks_per_1000_ticks=round(1000 * self.counts["posture_breaks"] / max(1, total_ticks), 6),
            average_posture_before_break=sum(self.break_postures) / len(self.break_postures) if self.break_postures else None,
            average_hits_to_guard_break=sum(self.break_hits) / len(self.break_hits) if self.break_hits else None)
        result["perfect_block_rate_by_attack_variant"] = {}
        for variant in sorted(set(self.by_variant) | {"jab", "cross", "hook", "heavy", "counter"}):
            counts = self.by_variant[variant]
            total = counts["normal_blocks"] + counts["perfect_blocks"]
            result["perfect_block_rate_by_attack_variant"][variant] = dict(normal_blocks=counts["normal_blocks"],
                perfect_blocks=counts["perfect_blocks"], rate=counts["perfect_blocks"] / total if total else None)
        return result
