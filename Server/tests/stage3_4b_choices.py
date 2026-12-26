"""Exhaust the two *legal* decision times of the already inspected personal drills.

Never supplies a variant, roll, event, support bit or model to a learner. The only
extra intervention is the existing practice arm 'explore', in a private drill.
"""
from collections import Counter

from app.services.combat_v2 import dodge_learning as lesson, dodge_policy as policy
from app.services.combat_v2.observation import CombatObservation
from app.services.combat_v2.parry_runtime import preview_parry_decision
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.stage3_1_trace import install_trace, _name, _rng
from tests.stage3_3_dose import load, mask, status_checks

digest = policy.digest
CELLS = ("hook:0", "hook:1", "heavy:0", "heavy:1")
FRAME = ("tick visible delay remaining range_cm distance_cm stamina reserve guard dodge "
         "active_guard cooldown_until reason normal_choice choice parry phase recovery_until "
         "next_basic control dodge_until own_xy enemy_xy").split()


def schedule(root):
    """Data-only selection. Use the complete sealed split, never a filter on outcomes."""
    plan = load(root / "dose-protocol.json")
    assert tuple(policy.TIMED_CELLS) == CELLS
    result = []
    for i, member in plan["members"].items():
        path = root / "dose-raw" / i
        candidate = load(path / "decisions.json")["384"]["selected"]
        rows = load(path / "promotion.json")["384"]
        assert policy.validate_policy(candidate, member["hero_id"])
        for j, (spec, row) in enumerate(zip(member["groups"]["sealed"], rows, strict=True)):
            assert row["valid"] and row["split"] == "sealed" and row["seed"] == spec["seed"]
            detail = row["base"]["detail"]
            first = None if not detail else detail["active_tick"] - detail["opportunity_tick"]
            assert first in (None, 0, 1)
            result.append(dict(enrollment=i, index=j, spec=spec, snapshot=member["snapshot"],
                               uuid=row["battle_uuid"], input=row["input_digest"], first=first,
                               candidate=candidate["checksum"], original=digest(row)))
    assert len({r["input"] for r in result}) == len(result) == 576
    assert len({r["uuid"] for r in result}) == 576
    return result


def _play(initial, ticks, arm, model=None, *, restore=False):
    # The existing observer delegates all decisions to the engine ledger.
    # Do not use the test comparator or suppress a proposal, even in explore.
    kernel = CombatV2SimulationKernel(max_ticks=ticks)
    kernel.drill_arm = arm
    hid = initial.participants[0].hero_id
    kernel.dodge_policies = {hid: model}
    kernel.observation = CombatObservation()
    if restore:
        edge = {}
        process = kernel._process_tick

        def boundary(ctx):
            if not edge:
                edge.update(context=ctx, initial=_rng(ctx))
            return process(ctx)

        kernel._process_tick = boundary
    else:
        trace = install_trace(kernel, run=arm, hero_id=hid)
        signal = trace.signal

        def annotate(**kw):
            signal(**kw)
            a = kw["actor"]
            enemy = trace.context.combatants_by_id[kw["enemy_id"]]
            preview = preview_parry_decision(context=trace.context, actor=a, source=enemy)
            why = ("selected" if preview["selected"] else preview["parry_rejected_reason"]) if preview else None
            trace.rows[kw["attack"].seq]["frames"][-1].update(
                parry=why, phase=a.attack_phase, recovery_until=a.attack_recovery_until_tick,
                next_basic=a.next_basic_attack_tick, control=a.control_state, dodge_until=a.dodge_until_tick,
                own_xy=[a.position_x_cm, a.position_z_cm], enemy_xy=[enemy.position_x_cm, enemy.position_z_cm])

        trace.signal = annotate
    sim = kernel.run_battle(initial)
    events = [event.model_dump(mode="json") for event in sim.events]
    common = dict(events=digest(events), terminal=digest(sim.final_combatant_states),
                  ticks=sim.total_ticks, end=sim.end_reason, winner=sim.winner_team)
    if restore:
        edge["terminal"] = _rng(edge.pop("context"))
        return dict(common, rng=edge)
    view = trace.export(sim)
    ledger = kernel.dodge_counters[str(hid)]
    assert all(ledger[k] == view["totals"][k] for k in ("opportunities", "attempts", "confirmed"))
    assert ledger["unknown"] == 0
    common.update(rng=view["rng"], eligible=ledger["opportunities"], attempts=ledger["attempts"],
                  confirmed=ledger["confirmed"], guarded=ledger["guarded"], blocked=ledger["blocked"],
                  damage=sum(e.payload["amount"] for e in sim.events
                             if _name(e) == "DAMAGE" and "student" in e.target_ids),
                  stamina=view["totals"]["stamina"], threats=[], decisions=[],
                  # Named compact terminal fields in addition to the complete terminal hash.
                  final={key: [a.hp, a.stamina, a.position_x_cm, a.position_z_cm,
                               a.dodge_until_tick, a.dodge_cooldown_until_tick, a.attack_phase]
                         for key, a in trace.context.combatants_by_id.items()})
    for row in view["rows"]:
        frames = row["frames"]
        item = {k: row[k] for k in ("attack_seq", "signal_tick", "observed_tick", "variant",
                                     "active_tick", "reaction_delay", "reason", "start", "outcome")}
        item["frames"] = [[f.get(k) for k in FRAME] for f in frames]
        common["threats"].append(item)
        for f in frames:
            if "choice" not in f:
                continue
            assert (f["dodge"] and f["visible"] and f["reserve"] and not f["active_guard"]
                    and f["parry"] != "selected"
                    and f["normal_choice"] == "no_guard" and f["remaining"] in (0, 1)
                    and f["distance_cm"] <= f["range_cm"])
            common["decisions"].append(dict(
                seq=row["attack_seq"], tick=f["tick"], cell=f'{row["variant"]}:{f["remaining"]}',
                choice=f["choice"], before=[digest(events[:f["prefix_length"]]),
                                            f["state_sha256"], f["rng_sha256"]]))
    if common["decisions"]:
        # Identify any competing action, movement, displacement or regeneration
        # after the first free decision and before the matching contact.
        first = next(f for row in view["rows"] for f in row["frames"] if "choice" in f)
        contact = next(row["outcome"] for row in view["rows"] if row["eligible"])
        common["intervening"] = [[e.seq, e.tick, e.actor_combatant_id, _name(e),
                                  e.payload.get("reason"), e.payload.get("amount")]
                                 for e in sim.events[first["prefix_length"]:contact["seq"]]]
    return common


def _match(run, value):
    assert run["events"] == value["event_digest"]
    assert all(run[k] == value[k] for k in ("eligible", "attempts", "confirmed", "damage",
                                             "stamina", "blocked", "guarded"))
    detail = value["detail"]
    if not detail:
        assert not run["decisions"]
        return
    event = next(t for t in run["threats"] if t["attack_seq"] == detail["attack_seq"])
    out = event["outcome"]
    draw = digest([event["attack_seq"], "coach", "student", out["tick"], out["hit_roll"]])
    assert draw == detail["draw"] and detail["resolved"] and out["causal"] == bool(value["confirmed"])
    assert all(out[k] == v for k, v in detail["outcome"].items())
    assert all(event[k] == detail[k] for k in ("signal_tick", "observed_tick", "reaction_delay", "active_tick"))
    assert run["decisions"][-1]["tick"] == detail["decision_tick"]
    if value["attempts"]:
        assert all(event["start"][k] == v for k, v in detail["start"].items())
        assert event["start"]["policy"] and event["start"]["cost"] == 6 and out["in_window"]
        assert event["start"]["tick"] == detail["decision_tick"]
    run.update(draw=draw, hit_key=out["hit_key"], outcome=out["event"])


def route(decisions, enabled):
    """First YES commits. A NO never ends the search or consumes stamina."""
    for d in decisions:
        if d["cell"] in enabled:
            return "early" if d["cell"].endswith(":1") else "rule"
    return "base"


def _audit_paths(arms, support):
    a = arms["base"]
    decisions = a["decisions"]
    assert len({d["seq"] for d in decisions}) <= 1
    assert len(decisions) <= 2 and all(d["choice"] == "baseline" for d in decisions)
    for name, run in arms.items():
        if name == "base":
            continue
        # Compare *all* decisions up to and including the first changed choice.
        n = len(run["decisions"])
        assert n and n <= len(decisions)
        for j, d in enumerate(run["decisions"]):
            assert all(d[k] == decisions[j][k] for k in ("seq", "tick", "cell", "before"))
            assert d["choice"] == "baseline" or j == n - 1
        assert n == len(decisions) or run["attempts"] == 1
        assert run["rng"]["initial"] == a["rng"]["initial"]
        assert run["draw"] == a["draw"] and run["hit_key"] == a["hit_key"]
    if decisions:
        assert decisions[-1]["cell"].endswith(":0") and arms["rule"]["attempts"] == 1
        assert len(arms["rule"]["decisions"]) == len(decisions)
        if decisions[0]["cell"].endswith(":1"):
            assert len(decisions) == 2 and arms["early"]["attempts"] == 1
            assert len(arms["early"]["decisions"]) == 1
        # A mask is only an offline lookup over the verified physical transitions.
        equivalent = arms[route(decisions, support)]
        assert arms["candidate"] == equivalent


def run(root, frozen, emit, check):
    roster = load(root / "roster.json")
    for i in ("0", "1", "2"):
        folder = root / "dose-raw" / i
        artifact = load(folder / "decisions.json")["384"]["selected"]
        old = load(folder / "promotion.json")["384"]
        for p in (entry for entry in frozen if entry["enrollment"] == i):
            j, spec = p["index"], p["spec"]
            row = old[j]
            assert digest(row) == p["original"] and artifact["checksum"] == p["candidate"]
            initial = lesson.drill_initial(roster[int(i)], spec)
            assert initial.battle_uuid == p["uuid"] and digest(initial.model_dump(mode="json")) == p["input"]
            ticks = 8 if spec["pattern"] in ("step", "approach") else 6
            check(1)
            arms = {"base": _play(initial, ticks, "baseline")}
            _match(arms["base"], row["base"])
            if p["first"] is not None:
                for key, mode, model, ref in (("rule", "rule_contact", None, "rule"),
                                              ("candidate", "candidate", artifact, "after")):
                    check(1)
                    arms[key] = _play(initial, ticks, mode, model)
                    _match(arms[key], row[ref])
            else:
                assert row["base"] == row["rule"] == row["after"] and not arms["base"]["decisions"]
            early = None
            if p["first"] == 1:
                check(1)
                arms["early"] = _play(initial, ticks, "explore")
                # Uninstrumented paired validation, including the native exclusion rule.
                check(3)
                reference = lesson._episode_set(initial, spec, [
                    ("base", "baseline", None), ("rule", "rule_contact", None), ("after", "explore", None)])
                assert reference["valid"] and all(reference[k] == row[k] for k in ("base", "rule", "input_digest"))
                early = reference["after"]
                _match(arms["early"], early)
                check(1)
                restored = _play(initial, ticks, "baseline", restore=True)
                assert all(arms["base"][k] == v for k, v in restored.items())
            _audit_paths(arms, mask(artifact))
            assert digest(initial.model_dump(mode="json")) == p["input"]
            emit(dict(enrollment=i, index=j, arms=arms, early_value=early,
                      restored=restored if early else None, verified=True))


def summarize(root, records):
    """Do not search, refit or rank policies. Evaluate all masks in numeric order."""
    result = {}
    for i in ("0", "1", "2"):
        folder = root / "dose-raw" / i
        saved = load(folder / "decisions.json")
        rows = load(folder / "promotion.json")["384"]
        observations = {r["index"]: r for r in records if r["enrollment"] == i and r["verified"]}
        assert len(observations) == sum(r["enrollment"] == i for r in records)
        counts = Counter()
        totals = {name: Counter() for name in ("ordinary", "contact", "candidate", "earliest")}
        rescues = {name: [] for name in totals}
        bound = 0
        for j, ob in observations.items():
            arms = ob["arms"]
            a = arms["base"]
            ds = a["decisions"]
            counts["threats:" + str(len(a["threats"]))] += 1
            counts["first:" + (ds[0]["cell"] if ds else "none")] += 1
            counts["later_contact"] += int(len(ds) == 2)
            counts["decisions"] += len(ds)
            if not ds:
                for t in a["threats"]:
                    counts["no_action:" + t["reason"]] += 1
            for name, key in (("ordinary", "base"), ("contact", "rule"), ("candidate", "candidate"),
                              ("earliest", "early" if "early" in arms else "rule")):
                branch = arms.get(key, a)
                totals[name].update({k: branch[k] for k in ("attempts", "confirmed", "stamina", "damage")})
                if branch["confirmed"]:
                    rescues[name].append(j)
            bound += max(v["confirmed"] for v in arms.values())
            if "early" in arms:
                x, y = arms["early"], arms["rule"]
                for k in ("outcome", "damage", "confirmed", "stamina", "rng", "terminal"):
                    counts["early_ne_contact:" + k] += int(x[k] != y[k])
                counts["early_detached_from_support"] += int(ds[0]["cell"] not in saved["384"]["support"])
        contact, earliest = set(rescues["contact"]), set(rescues["earliest"])
        unresolved = sorted(set(range(len(rows))) - set(observations))
        item = result["R0" + str(int(i)+1)] = dict(
            counts=dict(counts), totals=totals, rescue_indices=rescues, shared=sorted(contact & earliest),
            unique_earliest=sorted(earliest-contact), lost_earliest=sorted(contact-earliest),
            upper=bound+len(unresolved), unresolved=unresolved, masks=[])
        if unresolved:
            continue
        # Supply only archived measurements to the unchanged gates. No fit or selection.
        training = [r for n in range(12) for r in load(folder / f"train-{n:02}.json")]
        selection = load(folder / "selection.json")["384"]
        projection = load(root / "roster.json")[int(i)]
        plan = lesson.lesson_protocol(projection)
        for bits in range(1 << len(CELLS)):
            enabled = [c for b, c in enumerate(CELLS) if bits & (1 << b)]
            held = []
            for j, row in enumerate(rows):
                ob = observations[j]
                key = route(ob["arms"]["base"]["decisions"], enabled)
                value = ob["early_value"] if key == "early" else row[key]
                assert value and value["event_digest"] == ob["arms"][key]["events"]
                held.append(dict(row, after=value))
            # _report only reads candidate["checksum"] as metadata. Never label
            # a hypothetical table with an actual artifact's checksum.
            report = lesson._report(training + selection + held, {"checksum": None}, plan)
            checks = status_checks(training, selection, held, report, plan)
            trained = [n for n in ("96", "192", "384") if enabled == saved[n]["support"]]
            if "384" in trained:
                assert report["after"] == saved["384"]["report"]["after"]
                assert report["paired"] == saved["384"]["report"]["paired"]
            item["masks"].append(dict(bits=bits, cells=enabled, trained_equivalent=trained,
                supported_at=[n for n in ("96", "192", "384") if set(enabled) <= set(saved[n]["support"])],
                totals=report["after"], paired=report["paired"], failed=checks["failed"],
                first_failed=next(iter(checks["failed"]), None), all_pass=report["promoted"]))
    return result
