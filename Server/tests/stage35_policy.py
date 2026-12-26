"""Predeclared offline chain requests. No engine access, training or outcome inputs.

The caller checks the full legal set and owns the stochastic acceptance step.
None requests native behaviour. "stop" is a real choice, not a missing value.
"""
import math


RESERVE = 12
JAB_COST = 6
CROSS_COST = 7
POOL_BOUNDARY = .60
ARMS = ("variant", "choice")


def mature_threat(*, visible, first_seen, delay, tick, variant, remaining):
    """Only for an actual pending, aimed strike; never substitute emission for guard perception."""
    if (visible is not True or any(type(n) is not int for n in (first_seen, delay, tick, remaining))
            or first_seen < 0 or delay not in (1, 2, 3) or first_seen + delay > tick
            or remaining <= 0 or not isinstance(variant, str)):
        return None
    return {"variant": variant, "remaining": remaining}


def _number(x):
    return type(x) in (float, int) and math.isfinite(x) and x >= 0


def _request(view, surface, contextual):
    if surface not in ARMS:
        raise ValueError("unrecognized chain surface")
    sta = view.get("sta")
    if not _number(sta):
        return None
    defensive = "stop" if surface == "choice" else "jab"
    if contextual:
        cap = view.get("cap")
        if not _number(cap) or cap == 0 or sta > cap or "threat" not in view:
            return None
        threat = view["threat"]
        if threat is not None:
            if (not isinstance(threat, dict) or type(threat.get("remaining")) is not int
                    or threat["remaining"] <= 0 or not isinstance(threat.get("variant"), str)):
                return None
            if threat["variant"] in ("hook", "heavy") and threat["remaining"] in (2, 3):
                return defensive
    # Unrounded balance at the decision, before regeneration. There is no
    # prediction of the next swing's actual stamina or of the opponent's roll.
    if sta - JAB_COST < RESERVE:
        return defensive
    if sta - CROSS_COST < RESERVE or (contextual and (sta - CROSS_COST) / cap < POOL_BOUNDARY):
        return "jab"
    return "cross"


def rule(view, surface):
    return _request(view, surface, True)


def stamina(view, surface):
    return _request(view, surface, False)


def describe():
    return dict(
        version="jab_followup_self_reserve_v1", surfaces=list(ARMS),
        fields=dict(stamina=["sta"], rule=["sta", "cap", "threat.variant", "threat.remaining"]),
        unknown="Missing or invalid required field -> retain native. Null threat = no recognized warning.",
        scope="Only after native hard checks and full triple. Variant: retain native stops and re-evaluate "
              "willingness for the requested variant with the original roll. Choice: replace only the local policy decision.",
        maturity="Currently visible aimed pending basic, first guard observation + reaction delay <= decision tick. "
                 "Unseen or immature is indistinguishable from no warning. Do not substitute the earlier parry clock.",
        defensive=dict(variant="jab", choice="stop"),
        rule=["Matured hook or heavy due in 2 or 3 ticks -> defensive.",
              "If sta - 6 < 12 -> defensive.",
              "If sta - 7 < 12 or (sta - 7) / cap < 0.60 -> jab.",
              "Otherwise cross."],
        stamina=["If sta - 6 < 12 -> defensive.", "If sta - 7 < 12 -> jab.", "Otherwise cross."],
        thresholds=dict(reserve=RESERVE, jab_cost=JAB_COST, cross_cost=CROSS_COST, high_pool=POOL_BOUNDARY,
                        comparison="native float operations; no rounding, tolerance or credit for later regeneration"),
        rationale="A decline after landed jab can release at +2 rather than +4/+6/+9, not guarantee a guard. "
                  "Jab has shortest commitment and costs least; cross has higher impact weight but not a raw power bonus. "
                  "Use a 12 STA defensive buffer (one parry; also existing dodge plus jab), not a hard chain veto. "
                  "The 6 STA movement reserve is distinct. The 60% threshold is the native high-pool boundary for "
                  "ordinary attacks, not a new rule or predicted future action. 24 STA is descriptive only.",
        sources=["Server/app/services/combat_v2/" + name for name in (
            "chain_runtime.py:73", "chain_runtime.py:105", "chain_config.py:2", "stamina_runtime.py:16",
            "stamina_runtime.py:95", "parry_config.py:2", "dodge_policy.py:140", "attack_variant_runtime.py:83",
            "guard_runtime.py:286", "parry_runtime.py:81", "defense_config.py:32", "impact_runtime.py:20",
            "simulation_kernel.py:490", "simulation_kernel.py:2799", "simulation_kernel.py:2938")])
