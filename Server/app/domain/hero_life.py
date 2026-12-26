"""Life invariants only. No approved Raid death policy or resurrection entitlement.

Incapacitation is battle-local; resurrection is an event starting a new epoch;
soft deletion is orthogonal visibility. Do not persist six conflicting flags.
"""
from dataclasses import dataclass
from enum import Enum


class LifeState(str, Enum):
    ALIVE = "ALIVE"
    RECOVERABLE_DEAD = "RECOVERABLE_DEAD"
    PERMANENTLY_DEAD = "PERMANENTLY_DEAD"


class HeroLifeError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class LifeSnapshot:
    subject_id: str
    epoch: int
    revision: int
    state: LifeState
    current_hp: int
    max_hp: int
    soft_deleted: bool = False
    consequence_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.subject_id, str) or not self.subject_id.strip():
            raise HeroLifeError("LIFE_SUBJECT_REQUIRED")
        if any(type(n) is not int or n < 1 for n in (self.epoch, self.revision, self.max_hp)):
            raise HeroLifeError("LIFE_INTEGER_INVALID")
        if type(self.current_hp) is not int or not 0 <= self.current_hp <= self.max_hp:
            raise HeroLifeError("LIFE_HP_INVALID")
        if not isinstance(self.state, LifeState) or type(self.soft_deleted) is not bool:
            raise HeroLifeError("LIFE_STATE_INVALID")
        if (self.state == LifeState.ALIVE) != (self.current_hp > 0):
            raise HeroLifeError("LIFE_HP_STATE_CONFLICT")
        if self.state == LifeState.PERMANENTLY_DEAD and (type(self.consequence_id) is not str or not self.consequence_id.strip()):
            raise HeroLifeError("LIFE_FINAL_EVIDENCE_REQUIRED")
        if self.state != LifeState.PERMANENTLY_DEAD and self.consequence_id is not None:
            raise HeroLifeError("LIFE_CURRENT_CONSEQUENCE_CONFLICT")


def legacy_revival_denial(hero) -> str | None:
    """Fail closed on conflicting legacy records; never repair historical flags.

    This does not infer an epoch or authorize special resurrection. Existing
    prices, chance, time-window and count-limit remain with their legacy paths.
    """
    values = [getattr(hero, k, False) for k in ("is_dead", "is_permadead", "is_deleted")]
    if any(type(v) is not bool for v in values):
        return "LIFE_RECORD_REVIEW_REQUIRED"
    dead, final, deleted = values
    if final:
        return "LIFE_PERMANENT_DEATH_REQUIRES_AUTHORITY"
    if deleted:
        return "LIFE_SOFT_DELETED"
    if getattr(hero, "deleted_at", None) is not None:
        return "LIFE_RECORD_REVIEW_REQUIRED"
    if not dead:
        return "LIFE_NOT_DEAD"
    if type(hero.current_hp) is not int or hero.current_hp != 0:
        return "LIFE_RECORD_REVIEW_REQUIRED"
    return None


def require_legacy_revival(hero) -> None:
    reason = legacy_revival_denial(hero)
    if reason:
        raise HeroLifeError(reason)


class HeroLifeAuthority:
    """Independent admission boundary, deliberately without a gameplay writer.

    Durable storage/claims are separate. A future approved policy and trusted
    repository adapter must implement transitions, not an arbitrary FINAL flag.
    """
    @staticmethod
    def require_revision(snapshot: LifeSnapshot, *, epoch: int, revision: int) -> None:
        if type(epoch) is not int or type(revision) is not int or (epoch, revision) != (snapshot.epoch, snapshot.revision):
            raise HeroLifeError("LIFE_REVISION_CONFLICT")

    @staticmethod
    def require_combat_admission(snapshot: LifeSnapshot) -> None:
        if snapshot.soft_deleted or snapshot.state != LifeState.ALIVE:
            raise HeroLifeError("LIFE_COMBAT_INELIGIBLE")

    @staticmethod
    def decide_finality(*args, **kwargs):
        raise HeroLifeError("DEATH_POLICY_NOT_APPROVED")

    @staticmethod
    def resurrect_special(*args, **kwargs):
        raise HeroLifeError("SPECIAL_RESURRECTION_NOT_APPROVED")
