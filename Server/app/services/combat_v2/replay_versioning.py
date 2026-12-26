"""Authoritative Combat V2 replay compatibility policy.

The values in this module are serialized contract versions.  ``engine_version``
is deliberately diagnostic: it is never used as a replay UUID, seed, or
checksum input.  A persisted replay must carry all five independent contract
identifiers before it is considered a current replay.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping

from app.schemas.combat_v2_events import CombatV2EventType


CURRENT_REPLAY_SCHEMA_VERSION = 2
CURRENT_EVENT_SCHEMA_VERSION = 2
CURRENT_CHECKPOINT_SCHEMA_VERSION = 2
CURRENT_ARENA_SCHEMA_VERSION = 1
CURRENT_ENGINE_VERSION = "combat-v2"

LEGACY_REPLAY_SCHEMA_VERSION = 0
LEGACY_EVENT_SCHEMA_VERSION = 0
LEGACY_CHECKPOINT_SCHEMA_VERSION = 0
LEGACY_ARENA_SCHEMA_VERSION = 0

SUPPORTED_REPLAY_SCHEMA_VERSIONS = frozenset({1, CURRENT_REPLAY_SCHEMA_VERSION})
SUPPORTED_EVENT_SCHEMA_VERSIONS = frozenset({1, CURRENT_EVENT_SCHEMA_VERSION})
SUPPORTED_CHECKPOINT_SCHEMA_VERSIONS = frozenset({1, CURRENT_CHECKPOINT_SCHEMA_VERSION})
SUPPORTED_ARENA_SCHEMA_VERSIONS = frozenset({CURRENT_ARENA_SCHEMA_VERSION})


class ReplayCompatibilityCode(StrEnum):
    OK = "OK"
    LEGACY_REPLAY_UNSUPPORTED = "LEGACY_REPLAY_UNSUPPORTED"
    REPLAY_SCHEMA_UNSUPPORTED = "REPLAY_SCHEMA_UNSUPPORTED"
    EVENT_SCHEMA_UNSUPPORTED = "EVENT_SCHEMA_UNSUPPORTED"
    CHECKPOINT_SCHEMA_UNSUPPORTED = "CHECKPOINT_SCHEMA_UNSUPPORTED"
    ARENA_SCHEMA_UNSUPPORTED = "ARENA_SCHEMA_UNSUPPORTED"
    ARENA_CHECKSUM_MISMATCH = "ARENA_CHECKSUM_MISMATCH"
    UNKNOWN_CRITICAL_EVENT = "UNKNOWN_CRITICAL_EVENT"
    MALFORMED_EVENT_PAYLOAD = "MALFORMED_EVENT_PAYLOAD"
    MALFORMED_CHECKPOINT = "MALFORMED_CHECKPOINT"
    VERSION_MISSING = "VERSION_MISSING"


@dataclass(frozen=True, slots=True)
class CompatibilityDecision:
    """Structured, serializable compatibility decision."""

    ok: bool
    code: ReplayCompatibilityCode
    message: str
    field: str | None = None
    diagnostic_warning: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code.value,
            "message": self.message,
            **({"field": self.field} if self.field else {}),
            **({"diagnostic_warning": self.diagnostic_warning} if self.diagnostic_warning else {}),
        }


# Events which mutate replay state or are required to explain authoritative
# outcomes.  Unknown values in this set must fail visibly on the client.
CRITICAL_EVENT_TYPES = frozenset(
    {
        CombatV2EventType.BATTLE_STARTED.value,
        CombatV2EventType.SPAWN.value,
        CombatV2EventType.MOVE.value,
        CombatV2EventType.TRAVERSAL_START.value,
        CombatV2EventType.TRAVERSAL_LANDED.value,
        CombatV2EventType.TRAVERSAL_INTERRUPTED.value,
        CombatV2EventType.ATTACK_START.value,
        CombatV2EventType.BASIC_ATTACK_START.value,
        CombatV2EventType.ATTACK.value,
        CombatV2EventType.MISS.value,
        CombatV2EventType.DODGE.value,
        CombatV2EventType.DAMAGE.value,
        CombatV2EventType.HEAL.value,
        CombatV2EventType.HAZARD_DAMAGE.value,
        CombatV2EventType.PROJECTILE_SPAWNED.value,
        CombatV2EventType.PROJECTILE_IMPACT.value,
        CombatV2EventType.PROJECTILE_BLOCKED.value,
        CombatV2EventType.SKILL_CAST_START.value,
        CombatV2EventType.SKILL_CAST_COMMIT.value,
        CombatV2EventType.SKILL_CAST_END.value,
        CombatV2EventType.SKILL_INTERRUPTED.value,
        CombatV2EventType.TARGET_LOCKED.value,
        CombatV2EventType.TARGET_SPOTTED.value,
        CombatV2EventType.TARGET_REVEALED.value,
        CombatV2EventType.TARGET_LOST.value,
        CombatV2EventType.TERRAIN_ENTERED.value,
        CombatV2EventType.TERRAIN_EXITED.value,
        CombatV2EventType.STAMINA_SPENT.value,
        CombatV2EventType.STAMINA_RESTORED.value,
        CombatV2EventType.STAMINA_RECOVERED.value,
        CombatV2EventType.DEATH.value,
        CombatV2EventType.KILL.value,
        CombatV2EventType.BATTLE_ENDED.value,
    }
)

NON_CRITICAL_EVENT_TYPES = frozenset(
    set(item.value for item in CombatV2EventType) - set(CRITICAL_EVENT_TYPES)
)


def _version_decision(
    *,
    value: Any,
    field: str,
    supported: frozenset[int],
    allow_legacy: bool = False,
) -> CompatibilityDecision:
    if value is None or value == "":
        return CompatibilityDecision(
            False,
            ReplayCompatibilityCode.VERSION_MISSING,
            f"Replay is missing required {field}.",
            field,
        )
    try:
        version = int(value)
        if isinstance(value, bool) or (isinstance(value, float) and value != version):
            raise ValueError("Non-integral contract version")
    except (TypeError, ValueError):
        return CompatibilityDecision(
            False,
            ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,
            f"Replay {field} is not a supported integer version.",
            field,
        )
    if version == LEGACY_REPLAY_SCHEMA_VERSION and allow_legacy:
        return CompatibilityDecision(
            False,
            ReplayCompatibilityCode.LEGACY_REPLAY_UNSUPPORTED,
            f"Replay uses legacy {field}=0; this client does not support legacy replay data.",
            field,
        )
    if version not in supported:
        code = {
            "replay_schema_version": ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,
            "event_schema_version": ReplayCompatibilityCode.EVENT_SCHEMA_UNSUPPORTED,
            "checkpoint_schema_version": ReplayCompatibilityCode.CHECKPOINT_SCHEMA_UNSUPPORTED,
            "arena_schema_version": ReplayCompatibilityCode.ARENA_SCHEMA_UNSUPPORTED,
        }.get(field, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED)
        return CompatibilityDecision(
            False,
            code,
            f"Replay {field}={version} is not supported.",
            field,
        )
    return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "ok", field)


def evaluate_manifest_compatibility(
    manifest: Mapping[str, Any],
    *,
    allow_legacy: bool = False,
) -> CompatibilityDecision:
    """Validate independent persisted manifest contracts in deterministic order."""

    from app.services.combat_v2.raid_profile_contract import validate_profile
    try:
        new_profile = validate_profile(manifest)
        if new_profile and "initial_state" in manifest:
            if not validate_profile(manifest["initial_state"]):
                raise ValueError("Missing initial profile")
    except (ValueError, TypeError) as exc:
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED, str(exc))
    checks = (
        ("replay_schema_version", frozenset({3}) if new_profile else SUPPORTED_REPLAY_SCHEMA_VERSIONS),
        ("event_schema_version", SUPPORTED_EVENT_SCHEMA_VERSIONS),
        ("checkpoint_schema_version", SUPPORTED_CHECKPOINT_SCHEMA_VERSIONS),
        ("arena_schema_version", SUPPORTED_ARENA_SCHEMA_VERSIONS),
    )
    for field, supported in checks:
        decision = _version_decision(
            value=manifest.get(field),
            field=field,
            supported=supported,
            allow_legacy=allow_legacy,
        )
        if not decision.ok:
            return decision
    versions = {int(manifest[field]) for field in ("replay_schema_version", "event_schema_version", "checkpoint_schema_version")}
    if not new_profile and len(versions) != 1:
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,
                                     "Mixed replay/event/checkpoint contracts are unsupported.")
    engine = str(manifest.get("engine_version") or manifest.get("sim_version") or "").strip()
    if not engine:
        return CompatibilityDecision(
            False,
            ReplayCompatibilityCode.VERSION_MISSING,
            "Replay is missing required engine_version.",
            "engine_version",
        )
    warning = None if engine == CURRENT_ENGINE_VERSION else (
        f"Replay engine_version={engine} differs from current {CURRENT_ENGINE_VERSION}; "
        "schema-compatible playback is permitted."
    )
    return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "Replay compatibility accepted.", diagnostic_warning=warning)


def classify_event_type(event_type: str) -> str:
    """Return ``critical`` or ``non_critical`` for support-matrix generation."""

    return "critical" if str(event_type) in CRITICAL_EVENT_TYPES else "non_critical"


def evaluate_persisted_compatibility(row, manifest=None, *, allow_legacy=True):
    """New readers need the persisted capability declaration, never inferred defaults."""
    keys=("replay_schema_version","event_schema_version","checkpoint_schema_version","arena_schema_version","engine_version")
    columns={key:getattr(row,key,None) for key in keys}
    if columns['replay_schema_version'] != 3:
        return evaluate_manifest_compatibility(columns,allow_legacy=allow_legacy)
    try:
        from app.schemas.combat_v2_replay import ReplayManifest
        if not isinstance(manifest,Mapping) or any(manifest.get(k)!=v for k,v in columns.items()):
            raise ValueError("Stored columns do not match the mandatory Raid manifest")
        parsed=ReplayManifest.model_validate(manifest)
        if parsed.battle_uuid != row.battle_uuid:
            raise ValueError("Stored battle identity mismatch")
        return evaluate_manifest_compatibility(manifest,allow_legacy=allow_legacy)
    except (ValueError,TypeError) as exc:
        return CompatibilityDecision(False,ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,str(exc))


def validate_event_payload(event_type: str, payload: Mapping[str, Any]) -> CompatibilityDecision:
    """Validate the stable minimum payload contract for critical events.

    Optional diagnostic and presentation keys are intentionally ignored.  The
    required keys mirror fields emitted by the deterministic kernel and are
    deliberately small so additive optional fields remain compatible.
    """

    required: dict[str, tuple[str, ...]] = {
        "BATTLE_STARTED": ("mode", "arena_id", "arena_version", "arena_checksum", "tick_rate"),
        "SPAWN": ("hero_id", "team_id", "hp", "max_hp", "stamina"),
        "MOVE": ("from", "to"),
        "TRAVERSAL_START": ("traversal_id", "link_id", "from", "landing", "start_tick", "landing_tick", "arc_height_cm"),
        "TRAVERSAL_LANDED": ("traversal_id", "landing", "recovery_until_tick"),
        "TRAVERSAL_INTERRUPTED": ("traversal_id", "landing", "recovery_until_tick", "reason", "outcome"),
        "ATTACK_START": ("attack_type", "target_id"),
        "BASIC_ATTACK_START": ("attack_type", "target_id"),
        "ATTACK": ("attack_type", "target_id"),
        "DAMAGE": ("target_id", "remaining_hp"),
        "HEAL": ("target_id",),
        "HAZARD_DAMAGE": ("target_id",),
        "PROJECTILE_SPAWNED": ("projectile_id", "target_id", "spawn_position", "impact_position", "impact_tick"),
        "PROJECTILE_IMPACT": ("projectile_id", "target_id", "impact_position"),
        "PROJECTILE_BLOCKED": ("projectile_id", "target_id", "impact_position"),
        "DEATH": ("remaining_hp",),
        "KILL": ("victim_id",),
        "BATTLE_ENDED": ("winner_team", "end_reason"),
    }
    event_name = str(event_type)
    if event_name not in CRITICAL_EVENT_TYPES:
        return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "non-critical event payload policy: safe no-op")
    missing = [key for key in required.get(event_name, ()) if key not in payload]
    if missing:
        return CompatibilityDecision(
            False,
            ReplayCompatibilityCode.MALFORMED_EVENT_PAYLOAD,
            f"Critical {event_name} event payload is missing required field(s): {', '.join(missing)}.",
            "payload",
        )
    return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "event payload accepted")


__all__ = [
    "CURRENT_ARENA_SCHEMA_VERSION",
    "CURRENT_CHECKPOINT_SCHEMA_VERSION",
    "CURRENT_ENGINE_VERSION",
    "CURRENT_EVENT_SCHEMA_VERSION",
    "CURRENT_REPLAY_SCHEMA_VERSION",
    "CRITICAL_EVENT_TYPES",
    "LEGACY_REPLAY_SCHEMA_VERSION",
    "NON_CRITICAL_EVENT_TYPES",
    "CompatibilityDecision",
    "ReplayCompatibilityCode",
    "SUPPORTED_ARENA_SCHEMA_VERSIONS",
    "SUPPORTED_CHECKPOINT_SCHEMA_VERSIONS",
    "SUPPORTED_EVENT_SCHEMA_VERSIONS",
    "SUPPORTED_REPLAY_SCHEMA_VERSIONS",
    "classify_event_type",
    "evaluate_manifest_compatibility",
    "validate_event_payload",
]


def validate_traversal_declaration(manifest, events=(), checkpoints=()):
    """Fail closed if traversal-bearing content lacks its exact declaration.

    This pure helper must be called by both persistence and replay-read paths;
    it does not itself load DB rows. Legacy content without traversal and
    without this capability remains valid.
    """
    def mapping(value):
        if isinstance(value, Mapping):
            return value
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return {}
    def event_requires(event):
        event=mapping(event);kind=event.get("event_type", "")
        kind=getattr(kind, "value", kind)
        payload=mapping(event.get("payload"))
        return (str(kind).startswith("TRAVERSAL_") or payload.get("traversal_id") is not None
                or payload.get("terminal_airborne") is not None)
    def checkpoint_requires(checkpoint):
        checkpoint=mapping(checkpoint)
        states = checkpoint.get("combatant_states", ())
        if not isinstance(states, (list, tuple)):
            raise ValueError("Malformed checkpoint combatant states")
        return any(mapping(row).get("active_traversal") is not None or mapping(row).get("terminal_airborne") is not None
                   for row in states)
    manifest=mapping(manifest);initial=mapping(manifest.get("initial_state"))
    outer=manifest.get("required_capabilities", [])
    inner=initial.get("required_capabilities", [])
    if not isinstance(outer, list) or not isinstance(inner, list):
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,
                                     "Replay capability declarations must be arrays.")
    claimed=("arena_traversal_v1" in outer if isinstance(outer,list) else False) or ("arena_traversal_v1" in inner if isinstance(inner,list) else False)
    try:
        present=any(event_requires(event) for event in events) or any(checkpoint_requires(cp) for cp in checkpoints)
    except (TypeError, ValueError) as exc:
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED, str(exc))
    if not (claimed or present):
        return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "legacy/no traversal")
    if (outer != ["arena_traversal_v1"] or inner != outer or manifest.get("mode") != "one_v_one"
            or initial.get("mode") != "one_v_one" or manifest.get("arena_id") != "signal_ring_v1"
            or initial.get("arena_id") != "signal_ring_v1"):
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED,
                                     "Traversal content requires matching arena_traversal_v1 capability and Signal PvP identity.")
    return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "traversal declaration accepted")


def validate_traversal_manifest_for_battle(manifest, battle):
    """Validate a traversal manifest against persisted identity before use."""
    try:
        from app.schemas.combat_v2_replay import ReplayManifest
        parsed = ReplayManifest.model_validate(manifest)
        keys = ("battle_uuid", "mode", "arena_id", "arena_checksum", "replay_schema_version",
                "event_schema_version", "checkpoint_schema_version", "arena_schema_version", "engine_version")
        if any(getattr(parsed, key) != getattr(battle, key) for key in keys):
            raise ValueError("Traversal manifest does not match persisted battle identity or version")
    except (ValueError, TypeError, AttributeError) as exc:
        return CompatibilityDecision(False, ReplayCompatibilityCode.REPLAY_SCHEMA_UNSUPPORTED, str(exc))
    return CompatibilityDecision(True, ReplayCompatibilityCode.OK, "traversal manifest accepted")
