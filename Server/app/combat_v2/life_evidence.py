"""Immutable combat-elimination evidence, not permanent-death adjudication.

The caller must obtain bindings from an authenticated server-owned completed
battle/lock repository. Hash verification is not authentication. No DB writes,
life transitions, rewards, finality evaluator or ledger calls exist here.
"""
from dataclasses import dataclass
import hashlib
import json
from app.domain.exact_attributes import exact_vector, PRIMARY


class LifeEvidenceError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def evidence_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class LifeBinding:
    actor_id: str
    subject_id: str
    epoch: int
    innate: tuple[str, ...]

    def __post_init__(self):
        if not self.actor_id or not self.subject_id or type(self.epoch) is not int or self.epoch < 1:
            raise LifeEvidenceError("LIFE_BINDING_INVALID")
        if type(self.innate) is not tuple or len(self.innate) != 8:
            raise LifeEvidenceError("FROZEN_INNATE_INVALID")
        canonical = exact_vector(dict(zip(PRIMARY, self.innate)))
        if tuple(canonical.values()) != self.innate:
            raise LifeEvidenceError("FROZEN_INNATE_INVALID")


@dataclass(frozen=True, slots=True)
class BattleLifeBinding:
    battle_uuid: str
    lock_checksum: str
    initial_sha256: str
    events_sha256: str
    boss_actor: str
    boss_identity: str
    boss_incarnation: str
    subjects: tuple[LifeBinding, ...]
    completed_status: str


@dataclass(frozen=True, slots=True)
class EliminationEvidence:
    battle_uuid: str
    lock_checksum: str
    initial_sha256: str
    events_sha256: str
    subject_id: str
    epoch: int
    innate: tuple[str, ...]
    tick: int
    seq: int
    pre_hp: int
    max_hp: int
    resolved_damage: int
    actual_hp_loss: int
    source_actor: str | None
    source_kind: str
    attribution: str
    boss_identity: str | None
    boss_incarnation: str | None


def _integer(value):
    if type(value) is not int or value < 0:
        raise LifeEvidenceError("EVENT_INTEGER_INVALID")
    return value


def extract_eliminations(initial, events, binding: BattleLifeBinding) -> tuple[EliminationEvidence, ...]:
    if (binding.completed_status != "completed" or initial.get("battle_uuid") != binding.battle_uuid
            or initial.get("combat_profile") != "raid_full_hero_v2"):
        raise LifeEvidenceError("BATTLE_LIFE_BINDING_INVALID")
    if not binding.lock_checksum or not binding.boss_identity or not binding.boss_incarnation:
        raise LifeEvidenceError("BATTLE_LIFE_BINDING_INVALID")
    if evidence_hash(initial) != binding.initial_sha256 or evidence_hash(events) != binding.events_sha256:
        raise LifeEvidenceError("BATTLE_EVIDENCE_HASH_MISMATCH")
    # Reuse the already validated strict replay/primary contract.
    from app.schemas.combat_v2_replay import InitialBattleState
    InitialBattleState.model_validate(initial)
    actors = {p['combatant_id']: p for p in initial['participants']}
    if len(actors) != len(initial['participants']) or binding.boss_actor not in actors:
        raise LifeEvidenceError("ACTOR_BINDING_INVALID")
    if type(binding.subjects) is not tuple:
        raise LifeEvidenceError("LIFE_BINDING_INVALID")
    subjects = {s.actor_id: s for s in binding.subjects}
    if (len(subjects) != len(binding.subjects) or len({s.subject_id for s in binding.subjects}) != len(subjects)
            or set(subjects) != set(actors) - {binding.boss_actor}):
        raise LifeEvidenceError("LIFE_BINDING_INVALID")
    for actor, subject in subjects.items():
        innate = exact_vector(actors[actor]['hero_stat_contract']['innate'])
        if tuple(innate[k] for k in PRIMARY) != subject.innate:
            raise LifeEvidenceError("FROZEN_INNATE_MISMATCH")
    hp = {k: _integer(p['starting_hp']) for k,p in actors.items()}
    maximum = {k: _integer(p['max_hp']) for k,p in actors.items()}
    skills = {k: {s['skill_instance_id'] for s in p.get('skills',[])} for k,p in actors.items()}
    effects, projectiles, commits, pending, seen_dead = {}, {}, set(), {}, set()
    output=[]; previous=(-1,-1); last_seq=None; ended=False
    for e in events:
        tick,seq=_integer(e['tick']),_integer(e['seq'])
        if e.get('battle_uuid') != binding.battle_uuid:
            raise LifeEvidenceError("EVENT_BATTLE_MISMATCH")
        if last_seq is None and (seq != 0 or e['event_type'] != 'BATTLE_STARTED'):
            raise LifeEvidenceError("BATTLE_START_MISSING")
        if (tick,seq) <= previous or (last_seq is not None and seq != last_seq+1) or ended:
            raise LifeEvidenceError("EVENT_ORDER_INVALID")
        previous=(tick,seq); last_seq=seq
        kind=e['event_type']; p=e.get('payload',{}); actor=e.get('actor_combatant_id')
        target=p.get('target_id') or next(iter(e.get('target_ids',[])),None)
        skill=p.get('source_skill_id',p.get('skill_id'))
        if kind=='SKILL_CAST_COMMIT':
            if actor in skills and skill in skills[actor]: commits.add((actor,skill))
        elif kind=='PROJECTILE_SPAWNED':
            if actor in actors and p.get('source_combatant_id')==actor and (actor,skill) in commits:
                projectiles[p.get('projectile_id')]=(actor,skill)
        elif kind in ('DEBUFF_APPLIED','DEBUFF_REFRESHED') and p.get('effect_instance_id'):
            if actor in actors and p.get('source_id')==actor and p.get('effect_type')=='damage' and (actor,skill) in commits:
                effects[(p['effect_instance_id'],target)]=(actor,skill)
        elif kind=='HEAL' and target in hp:
            result=_integer(p.get('resulting_hp',p.get('remaining_hp')))
            if target in seen_dead or result < hp[target] or result > maximum[target]:
                raise LifeEvidenceError("HEAL_EVIDENCE_INVALID")
            hp[target]=result
        elif kind in ('DAMAGE','HAZARD_DAMAGE'):
            target=actor if kind=='HAZARD_DAMAGE' else target
            if target not in hp: raise LifeEvidenceError("DAMAGE_TARGET_UNKNOWN")
            before=hp[target]; amount=_integer(p.get('final_damage',p.get('amount'))); after=_integer(p['remaining_hp'])
            if target in seen_dead or after != max(0,before-amount):
                raise LifeEvidenceError("DAMAGE_HP_MISMATCH")
            hp[target]=after
            if before>0 and after==0:
                source_kind=p.get('source_kind') or p.get('attack_type') or 'unknown'
                source=actor; verified=actor in actors
                if kind=='HAZARD_DAMAGE':source=None;source_kind='environment';verified=True
                elif p.get('effect_instance_id'):
                    verified=effects.get((p.get('effect_instance_id'),target))==(actor,skill)
                    source_kind='periodic'
                elif source_kind=='projectile':verified=projectiles.get(p.get('projectile_id'))==(actor,skill)
                elif skill is not None:verified=(actor,skill) in commits
                elif source_kind not in ('basic','counter','basic_attack'):verified=False
                attribution=('NO_BOSS_CAUSE' if source_kind=='environment' or source==target else
                    'ATTRIBUTION_UNRESOLVED' if not verified else
                    'BOSS_CAUSE' if source==binding.boss_actor else 'NO_BOSS_CAUSE')
                pending[target]=(before,amount,source,source_kind,attribution,tick,seq)
        elif kind=='DEATH':
            if actor in seen_dead or actor not in pending:
                raise LifeEvidenceError("DEATH_WITHOUT_LETHAL_DAMAGE")
            seen_dead.add(actor)
            before,amount,source,source_kind,attribution,hit_tick,hit_seq=pending.pop(actor)
            if p.get('killer_id')!=source:
                attribution='ATTRIBUTION_UNRESOLVED'
            if actor in subjects:
                subject=subjects[actor];boss=attribution=='BOSS_CAUSE'
                output.append(EliminationEvidence(binding.battle_uuid,binding.lock_checksum,binding.initial_sha256,binding.events_sha256,
                    subject.subject_id,subject.epoch,subject.innate,hit_tick,hit_seq,before,maximum[actor],amount,before,
                    source,source_kind,attribution,binding.boss_identity if boss else None,binding.boss_incarnation if boss else None))
        elif kind=='BATTLE_ENDED':
            if p.get('end_reason')=='technical_failure':raise LifeEvidenceError("TECHNICAL_FAILURE_EVIDENCE")
            if p.get('final_hp_by_combatant') != hp:
                raise LifeEvidenceError("FINAL_HP_MISMATCH")
            ended=True
    if not ended or pending:raise LifeEvidenceError("BATTLE_EVIDENCE_INCOMPLETE")
    return tuple(output)
