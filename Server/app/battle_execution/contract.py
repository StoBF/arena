"""Immutable job inputs and conservative, versioned infrastructure policy.

This contract does not add combat capabilities or reinterpret old snapshots.
Deployment hashes are compatibility identities, not authorization credentials.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import importlib.metadata
from pathlib import Path
import sys


CONTRACT = "arena.battle_execution.v1"
CLASSIFIER = "bounded_shape_v1"
MAX_INPUT_BYTES = 16 * 1024 * 1024


class ExecutionError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def canonical_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def checksum(value) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    enabled: bool = False
    max_queued: int = 32
    max_running: int = 2
    max_heavy: int = 1
    max_worker_rss_bytes: int = 1024 * 1024 * 1024
    max_runtime_seconds: int = 900
    max_job_age_seconds: int = 3600
    max_queue_age_seconds: int = 1800
    max_attempts: int = 3
    lease_seconds: int = 30
    heartbeat_seconds: int = 5
    shutdown_grace_seconds: int = 10
    prefix_interval_ticks: int = 10

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ExecutionError("INVALID_EXECUTION_POLICY", "enabled must be bool")
        for key, value in asdict(self).items():
            if key != "enabled" and (type(value) is not int or value <= 0):
                raise ExecutionError("INVALID_EXECUTION_POLICY", key)
        # Exact infrastructure representation bounds, independent of hero or
        # combat numbers. ctypes otherwise silently wraps a DWORD process cap;
        # PostgreSQL timeout settings accept signed-int32 milliseconds.
        if self.max_running > 0xFFFFFFFF:
            raise ExecutionError("INVALID_EXECUTION_POLICY", "max_running exceeds native process-count representation")
        if self.lease_seconds > 2_147_483:
            raise ExecutionError("INVALID_EXECUTION_POLICY", "lease_seconds exceeds PostgreSQL timeout representation")
        if self.max_heavy > self.max_running or self.heartbeat_seconds * 2 >= self.lease_seconds:
            raise ExecutionError("INVALID_EXECUTION_POLICY", "concurrency/heartbeat bounds")
        if self.max_queue_age_seconds > self.max_job_age_seconds:
            raise ExecutionError("INVALID_EXECUTION_POLICY", "queue age exceeds job age")

    def as_dict(self):
        return {"version": CONTRACT, "classifier": CLASSIFIER, **asdict(self)}

    @property
    def sha256(self):
        return checksum(self.as_dict())


def source_identity() -> dict:
    """Hash deployed application code/assets; never load .env or contact a DB.

    Deliberately conservative: an unrelated application edit can block recovery.
    A compatible preserved worker is required; there is no source migration.
    """
    from app.services.combat_v2.rational_evidence import source_identity as kernel_identity
    root = Path(__file__).resolve().parents[2]
    files = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if (path.is_file() and path.suffix in {".py", ".json"}
                and not any(part.startswith(".") or part == "__pycache__" for part in rel.parts)):
            files[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    runtime = {"python": sys.version, "implementation": sys.implementation.name,
               "cache_tag": sys.implementation.cache_tag,
               "packages": {name: importlib.metadata.version(name)
                            for name in ("pydantic", "pydantic_core", "SQLAlchemy", "asyncpg")}}
    return {"version": "deployed_application_v1", "sha256": checksum({"files": files, "runtime": runtime}),
            "kernel_sha256": kernel_identity(True)["checksum"], "files": files, "runtime": runtime}


def build_contract(initial_state, manifest, *, max_ticks=None, enable_decision_trace=False, reservation=None,
                   reward_commitment=None, physical_sources=None, duel_learning=None, arena_policy=None) -> dict:
    from app.schemas.combat_v2_replay import InitialBattleState, ReplayManifest
    from app.services.combat_v2.simulation_kernel import default_max_ticks_for_initial_state
    initial = InitialBattleState.model_validate(initial_state)
    replay = ReplayManifest.model_validate(manifest)
    ticks = default_max_ticks_for_initial_state(initial) if max_ticks is None else max_ticks
    payload = {"contract": CONTRACT, "battle_uuid": initial.battle_uuid,
               "initial_state": initial.model_dump(mode="json"),
               "manifest": replay.model_dump(mode="json"),
               "parameters": {"max_ticks": ticks, "enable_decision_trace": enable_decision_trace}, "source_identity": source_identity(),
               "reservation": reservation}
    if reward_commitment is not None:
        payload["reward_commitment"] = reward_commitment
    if physical_sources is not None:
        payload["physical_sources"] = physical_sources
    if duel_learning is not None:
        payload["duel_learning"] = duel_learning
    if arena_policy is not None:
        # A missing key retains the prior execution semantics. Never fill it
        # from current settings while validating, resuming or replaying a job.
        payload["arena_policy"] = arena_policy
    validate_contract(payload)
    return payload


def _validate_physical_sources(sources, initial):
    """Private evidence is part of the signed job, never a new replay schema."""
    def positive(value):
        return type(value) is int and value > 0

    roster = {p.hero_id: p.user_id for p in initial.participants
              if (p.snapshot_diagnostics or {}).get("actor_type") != "raid_boss"}
    if not isinstance(sources, list) or not sources or len(sources) != len(roster):
        raise ExecutionError("INVALID_EXECUTION_INPUT", "physical roster cardinality")
    seen_heroes, seen_instances = set(), set()
    hero_fields = {"hero_id", "owner_id", "owner_epoch", "life_version", "items"}
    item_fields = {"slot", "item_instance_id", "template_item_id", "ownership_version",
                   "property_revision", "template_revision", "owner_user_id", "quantity"}
    for source in sources:
        if (not isinstance(source, dict) or set(source) - {"profile_pin"} != hero_fields
                or not all(positive(source[k]) for k in hero_fields - {"items"})
                or source["hero_id"] in seen_heroes
                or roster.get(source["hero_id"]) != source["owner_id"]
                or not isinstance(source["items"], list)):
            raise ExecutionError("INVALID_EXECUTION_INPUT", "physical source roster")
        seen_heroes.add(source["hero_id"])
        if "profile_pin" in source:
            from app.services.combat_v2.profile_binding import verify_pin
            actor = next(p for p in initial.participants if p.hero_id == source["hero_id"]
                         and p.user_id == source["owner_id"])
            card = verify_pin(source, snapshot=actor)
            binding = source["profile_pin"]["binding"]
            if card["mode"] == "raid":
                if (not isinstance(binding, str) or not binding
                        or not any(p.snapshot_diagnostics.get("actor_type") == "raid_boss" for p in initial.participants)):
                    raise ValueError("invalid Raid lock")
            elif binding != initial.battle_uuid or card["mode"] != initial.mode:
                raise ValueError("invalid profile battle binding")
        slots = set()
        for item in source["items"]:
            if (not isinstance(item, dict) or set(item) != item_fields
                    or not all(positive(item[k]) for k in item_fields - {"slot"})
                    or item["owner_user_id"] != source["owner_id"] or item["quantity"] != 1
                    or not isinstance(item["slot"], str) or not item["slot"] or item["slot"] in slots
                    or item["item_instance_id"] in seen_instances):
                raise ExecutionError("INVALID_EXECUTION_INPUT", "physical item identity")
            slots.add(item["slot"])
            seen_instances.add(item["item_instance_id"])
    if len({"profile_pin" in source for source in sources}) != 1:
        raise ExecutionError("INVALID_EXECUTION_INPUT", "mixed profile generations")


def _validate_learning(payload, initial):
    from app.services.combat_v2.dodge_policy import validate_policy, SCHEMA, TIMED_CELLS
    spec=payload["duel_learning"]
    fields={"schema","ruleset","actors","xp","daily_cap","cooldown_hours"}
    if not isinstance(spec,dict):
        raise ExecutionError("INVALID_EXECUTION_INPUT","missing learning envelope")
    guarded=spec.get("schema")=="duel_learning_v2"
    if guarded:
        fields.add("legacy_cells")
    sources=payload.get("physical_sources") or []
    if (initial.mode!="one_v_one" or not payload["reservation"] or len(sources)!=2
            or len(initial.participants)!=2 or len({s["owner_id"] for s in sources})!=2
            or set(spec)!=fields or spec["schema"] not in ("duel_learning_v1","duel_learning_v2")
            or spec["ruleset"]!="pvp_legacy_r1_5"
            or type(spec["xp"]) is not int or not 0<=spec["xp"]<=100
            or spec["daily_cap"]!=5 or spec["cooldown_hours"]!=24
            or set(spec["actors"])!={str(s["hero_id"]) for s in sources}):
        raise ExecutionError("INVALID_EXECUTION_INPUT","unsupported learning contract")
    for source in sources:
        hid=source["hero_id"]
        row=spec["actors"][str(hid)]
        if (set(row)!={"epoch","owner","revision","artifact"} or row["owner"]!=source["owner_id"]
                or row["epoch"]!=source["owner_epoch"] or type(row["revision"]) is not int
                or row["revision"]<0 or (row["revision"]==0)!=(row["artifact"] is None)
                or source["profile_pin"]["profile"]["ruleset"]!=spec["ruleset"]
                or (row["revision"] and not validate_policy(row["artifact"],hid))):
            raise ExecutionError("INVALID_EXECUTION_INPUT","learned policy identity")
    if guarded:
        cells=spec["legacy_cells"]
        required={h for h,r in spec["actors"].items() if r["artifact"] and r["artifact"]["schema"]==SCHEMA}
        if (not isinstance(cells,dict) or set(cells)!=required
                or any(not isinstance(v,list) or any(c not in TIMED_CELLS for c in v)
                       or v!=sorted(set(v)) for v in cells.values())):
            raise ExecutionError("INVALID_EXECUTION_INPUT","legacy timing support")


def validate_contract(payload: dict, *, require_current_source=True) -> None:
    from app.schemas.combat_v2_replay import InitialBattleState, ReplayManifest
    from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
    fields = {"contract", "battle_uuid", "initial_state", "manifest", "parameters", "source_identity", "reservation"}
    if (not isinstance(payload, dict) or set(payload) - {"reward_commitment", "physical_sources", "duel_learning", "arena_policy"} != fields
            or payload["contract"] != CONTRACT):
        raise ExecutionError("INVALID_EXECUTION_INPUT", "contract fields/version")
    try:
        if len(canonical_bytes(payload)) > MAX_INPUT_BYTES:
            raise ExecutionError("EXECUTION_INPUT_BUDGET", "frozen input")
        initial = InitialBattleState.model_validate(payload["initial_state"])
        if "physical_sources" in payload:
            _validate_physical_sources(payload["physical_sources"], initial)
        if "duel_learning" in payload:
            _validate_learning(payload, initial)
        if "arena_policy" in payload:
            from app.services.arena_policy import validate_binding
            if not isinstance(payload["arena_policy"], dict) or initial.mode not in ("one_v_one", "five_v_five"):
                raise ExecutionError("INVALID_EXECUTION_INPUT", "arena policy envelope")
            validate_binding(payload["arena_policy"], payload["initial_state"], initial.mode)
        if "reward_commitment" in payload:
            from app.core.pvp_reward_policy import validate_commitment
            validate_commitment(payload["reward_commitment"], initial)
        manifest = ReplayManifest.model_validate(payload["manifest"])
        if (manifest.initial_state.model_dump(mode="json") != initial.model_dump(mode="json")
                or manifest.battle_uuid != initial.battle_uuid or payload["battle_uuid"] != initial.battle_uuid
                or manifest.snapshot_checksum != initial.snapshot_checksum):
            raise ExecutionError("INVALID_EXECUTION_INPUT", "initial/manifest identity")
        decision = evaluate_manifest_compatibility(payload["manifest"], allow_legacy=True)
        if not decision.ok:
            raise ExecutionError("UNSUPPORTED_EXECUTION_INPUT", decision.message)
        params = payload["parameters"]
        if (not isinstance(params, dict) or set(params) != {"max_ticks", "enable_decision_trace"}
                or type(params["max_ticks"]) is not int or params["max_ticks"] <= 0
                or type(params["enable_decision_trace"]) is not bool):
            raise ExecutionError("INVALID_EXECUTION_INPUT", "execution parameters")
        identity = payload["source_identity"]
        if (set(identity) != {"version", "sha256", "kernel_sha256", "files", "runtime"}
                or identity["version"] != "deployed_application_v1"
                or checksum({"files": identity["files"], "runtime": identity["runtime"]}) != identity["sha256"]):
            raise ExecutionError("INVALID_EXECUTION_INPUT", "source commitment")
        if require_current_source and identity != source_identity():
            raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "compatible deployment required")
        reservation = payload["reservation"]
        if reservation is not None and (
            not isinstance(reservation, dict) or set(reservation) != {"room_id", "epoch", "hero_ids"}
            or reservation["room_id"] != initial.room_id or type(reservation["room_id"]) is not int
            or not isinstance(reservation["epoch"], str) or not reservation["epoch"]
            or not isinstance(reservation["hero_ids"], list)
            or any(type(x) is not int or x <= 0 for x in reservation["hero_ids"])
            or len(set(reservation["hero_ids"])) != len(reservation["hero_ids"])
        ):
            raise ExecutionError("INVALID_EXECUTION_INPUT", "reservation ownership")
        if "reward_commitment" in payload and reservation is None:
            raise ExecutionError("INVALID_EXECUTION_INPUT", "reward requires durable room reservation")
    except ExecutionError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ExecutionError("INVALID_EXECUTION_INPUT", str(exc)) from exc


def classify(payload: dict) -> str:
    """Unknown or long shapes are heavy. Attributes never affect admission."""
    initial = payload.get("initial_state", {})
    ticks = payload.get("parameters", {}).get("max_ticks")
    actors = initial.get("participants")
    return "light" if (type(ticks) is int and 0 < ticks <= 60
                       and isinstance(actors, list) and 0 < len(actors) <= 2) else "heavy"
