"""Provisional local MVP content; not a balance claim or an effect engine.

Adding these definitions changes the pool for future generation only. Saved
heroes and operation receipts are never rewritten by catalogue installation.
"""
import hashlib
import json

CATALOGUE_REVISION = "mvp-pulses-v1"


def _pulse(code, name, power, cost, cooldown):
    return dict(
        skill_code=code,
        display_name=name,
        description_short="Direct attack against one enemy. It can miss and normal defenses apply.",
        description_full=(
            "Direct attack against one enemy within 2.2 m. Generated power is saved on the hero; "
            "it is not guaranteed damage. Existing hit checks and defenses apply. "
            "No projectile, control, healing or armor penetration effect is granted."
        ),
        skill_family="COMBAT", target_type="SINGLE", target_team="ENEMY", cast_type="INSTANT",
        power_base=power, stamina_cost_base=cost, cooldown_base=cooldown,
        duration_base=0.0, radius_base=0.0,
        requires_vision=True, is_redirectable=False, is_interruptible=True,
        is_stealable=False, is_upgradable=True, has_kill_trigger=False, control_tier=None,
        metadata_json=json.dumps({"range_cm": 220}, sort_keys=True, separators=(",", ":")),
    )


CATALOGUE_DEFINITIONS = (
    _pulse("mvp_short_pulse", "Short Pulse", 12, 6, 2.0),
    _pulse("mvp_force_pulse", "Force Pulse", 18, 10, 3.5),
    _pulse("mvp_concentrated_pulse", "Concentrated Pulse", 26, 16, 5.0),
)
CATALOGUE_CANONICAL_JSON = json.dumps(
    {"revision": CATALOGUE_REVISION, "definitions": CATALOGUE_DEFINITIONS},
    sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
)
CATALOGUE_DIGEST = hashlib.sha256(CATALOGUE_CANONICAL_JSON.encode("utf-8")).hexdigest()
