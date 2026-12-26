"""Private preclamp observation and shadow-only envelope. No life/ledger writes.

Bindings must come from a trusted lock repository. Checksums are consistency
checks, never authentication of caller-supplied life identity.
"""
from dataclasses import dataclass
from decimal import Decimal
import json
import re

from app.services.combat_v2.precision_numeric import *

VERSION='private_combat_numeric_v1'
SHADOW_POLICY='gate2d_dual_channel_v0'
IMPLEMENTATION=checksum({'algorithm':'cross_products_v1','weights':{'HEAD':[3,2],'TORSO':[5,4],'limb':[1,1]},
                         'thresholds':['1','1/4','1/2','85/100','55/100'],'authority':'shadow_only'})
ZONES={'HEAD','TORSO','LEFT_ARM','RIGHT_ARM','LEFT_LEG','RIGHT_LEG'}


def parse_uint(value,field,*,maximum=SOURCE_LIMIT):
    if type(value) is not str or len(value)>78 or re.fullmatch(r'0|[1-9][0-9]*',value) is None:
        raise PrecisionError('INVALID_EXACT_INTEGER',field)
    number=int(value)
    if number>maximum:raise PrecisionError('UNSUPPORTED_NUMERIC_DOMAIN',field)
    return number


def scaled(value,scale,field):
    n=Decimal(str(value))*scale
    if not n.is_finite() or n!=int(n):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',field)
    return int(n)


class ContactCollector:
    def __init__(self,initial):
        self.initial_hash=checksum(initial)
        self.pending={}
        self.records=[]
        self._record_hashes=[]

    def capture(self,context,source,target,damage,*,raw,zone,ability,kind,effect):
        target_id=target.snapshot.combatant_id
        if target_id in self.pending:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','duplicate pending contact')
        if zone is not None and zone not in ZONES:raise PrecisionError('UNSUPPORTED_CAPABILITY','zone')
        self.pending[target_id]=dict(target=target_id,source=source.snapshot.combatant_id if source else None,
            ability=ability,effect=effect,kind=kind,zone=zone,tick=context.current_tick,
            maximum=str(target.snapshot.max_hp),pre_hp=str(target.hp),damage=str(damage),raw_damage=str(raw),
            stamina_effective=str(target.snapshot.stamina_base),
            trauma_resistance_bps=str(scaled(target.snapshot.trauma_resistance_pct,100,'resistance')),
            prior_zone_trauma_micro=str(scaled(target.zone_trauma.get(zone,0) if zone else 0,1000000,'prior trauma')))

    def observe(self,event):
        kind=str(getattr(event.event_type,'value',event.event_type))
        if kind not in ('DAMAGE','HAZARD_DAMAGE'):return
        payload=event.payload
        target=event.actor_combatant_id if kind=='HAZARD_DAMAGE' else payload.get('target_id') or next(iter(event.target_ids),None)
        row=self.pending.pop(target,None)
        if row is None:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','missing preclamp capture')
        amount=payload.get('final_damage',payload.get('amount'))
        if (type(amount) is not int or amount!=int(row['damage']) or event.tick!=row['tick']
            or payload.get('remaining_hp')!=max(0,int(row['pre_hp'])-amount)
            or (kind=='DAMAGE' and row['source']!=event.actor_combatant_id)):
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','contact/event')
        record={**row,'seq':event.seq,'event_checksum':checksum(event.model_dump(mode='json'))}
        self.records.append(record)
        self._record_hashes.append(checksum(record))


@dataclass(frozen=True)
class SubjectBinding:
    actor: str
    subject: str
    epoch: int
    revision: int
    lock_checksum: str

    def __post_init__(self):
        if not self.actor or not self.subject or not valid_hash(self.lock_checksum):
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','life binding')
        for field in ('epoch','revision'):
            value=getattr(self,field)
            if type(value) is not int or value<1 or value>SAFE_INTEGER:
                raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','life '+field)


def shadow_decision(contact):
    M,h,D,S,r,Q=(parse_uint(contact[k],k) for k in ('maximum','pre_hp','damage','stamina_effective','trauma_resistance_bps','prior_zone_trauma_micro'))
    zone=contact['zone']
    if not 1<=h<=M or r>9500 or Q>100000000 or (zone is None and Q) or (zone is not None and zone not in ZONES):
        raise PrecisionError('INVALID_PHYSICAL_INPUT','shadow evidence')
    if D<h:return {'outcome':'NOT_ADJUDICATED','branch':'nonterminal','authoritative':False}
    a,b=(3,2) if zone=='HEAD' else (5,4) if zone=='TORSO' else (1,1)
    C=a*(10000-r)*(S+100);T=b*10000*M*(2*S+100)
    A=C*(D-h);J=C*D
    if A>=T:outcome,branch='FATAL_DEATH','catastrophic_overkill'
    elif Q>=85000000 and 4*J>=T:outcome,branch='FATAL_DEATH','prior_trauma_and_new_contact'
    elif 4*A>=T or 2*J>=T or Q>=55000000:outcome,branch='SURVIVED_CRITICAL','critical_survival'
    else:outcome,branch='SURVIVED_INCAPACITATED','ordinary_elimination'
    return dict(outcome=outcome,branch=branch,authoritative=False)


def valid_hash(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}',value) is not None


def validate_contact(contact):
    fields={'target','source','ability','effect','kind','zone','tick','maximum','pre_hp','damage','raw_damage','stamina_effective','trauma_resistance_bps','prior_zone_trauma_micro','seq','event_checksum'}
    if type(contact) is not dict or set(contact)!=fields:
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','contact fields')
    for key in ('target','kind'):
        if type(contact[key]) is not str or not contact[key]:
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',key)
    for key in ('source','effect'):
        if contact[key] is not None and type(contact[key]) is not str:
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',key)
    if contact['ability'] is not None:integer(contact['ability'],'ability')
    for key in ('tick','seq'):integer(contact[key],key)
    if not valid_hash(contact['event_checksum']):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','event checksum')
    for key in ('maximum','pre_hp','damage','raw_damage','stamina_effective','trauma_resistance_bps','prior_zone_trauma_micro'):
        parse_uint(contact[key],key)
    # This is only physical validation, not an adjudication of observed trauma.
    M,h,r,Q=(int(contact[k]) for k in ('maximum','pre_hp','trauma_resistance_bps','prior_zone_trauma_micro'))
    if not 1<=h<=M or r>9500 or Q>100000000 or (contact['zone'] is None and Q) or (contact['zone'] is not None and contact['zone'] not in ZONES):
        raise PrecisionError('INVALID_PHYSICAL_INPUT','contact')


def qualified_shadow(contact):
    validate_contact(contact)
    # Anatomical trauma/impact decisions still depend on unproved binary64
    # upstream mechanics. Preserve observations, but never feed these into the
    # exact candidate evaluator as if exact end-to-end evidence were established.
    if contact['zone'] is not None or contact['kind'] not in ('periodic','environment'):
        return dict(outcome='NOT_EVALUATED',reason='UPSTREAM_ANATOMICAL_NUMERICS_UNPROVEN',authoritative=False)
    return shadow_decision(contact)


def envelopes(initial,events,collector,bindings,*,end_reason):
    if end_reason=='technical_failure' or initial.get('combat_profile')!=PROFILE or checksum(initial)!=collector.initial_hash or collector.pending:
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','battle not validated')
    by_actor={b.actor:b for b in bindings}
    if len(by_actor)!=len(bindings):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','duplicate binding')
    required={p['combatant_id'] for p in initial['participants'] if p['team_id']=='a'}
    if set(by_actor)!=required:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','missing/foreign life binding')
    indexed={e['seq']:e for e in events}
    if (len(indexed)!=len(events) or list(indexed)!=sorted(indexed) or not events
        or events[-1]['event_type']!='BATTLE_ENDED' or events[-1]['payload'].get('end_reason')!=end_reason):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','event sequence/terminal')
    if [checksum(r) for r in collector.records]!=collector._record_hashes:
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','changed private capture')
    result=[]
    for contact in collector.records:
        if contact['target'] not in required:continue
        if checksum(indexed.get(contact['seq']))!=contact['event_checksum']:
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','event hash')
        binding=by_actor[contact['target']]
        body=dict(version=VERSION,source_profile=PROFILE,numeric_policy=POLICY,shadow_policy=SHADOW_POLICY,
            implementation_checksum=IMPLEMENTATION,battle_uuid=initial['battle_uuid'],initial_checksum=collector.initial_hash,
            events_checksum=checksum(events),lock_checksum=binding.lock_checksum,subject=binding.subject,
            life_epoch=str(binding.epoch),life_revision=str(binding.revision),contact=contact,shadow=qualified_shadow(contact))
        result.append({**body,'checksum':checksum(body)})
    return tuple(result)


def validate_envelope(raw):
    keys={'version','source_profile','numeric_policy','shadow_policy','implementation_checksum','battle_uuid','initial_checksum','events_checksum','lock_checksum','subject','life_epoch','life_revision','contact','shadow','checksum'}
    if type(raw) is not dict or set(raw)!=keys or (raw['version'],raw['source_profile'],raw['numeric_policy'],raw['shadow_policy'],raw['implementation_checksum'])!=(VERSION,PROFILE,POLICY,SHADOW_POLICY,IMPLEMENTATION):
        raise PrecisionError('UNSUPPORTED_EVIDENCE_VERSION','envelope')
    body={k:v for k,v in raw.items() if k!='checksum'}
    if checksum(body)!=raw['checksum']:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','checksum')
    for field in ('initial_checksum','events_checksum','lock_checksum'):
        if not valid_hash(raw[field]):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',field)
    for field in ('battle_uuid','subject'):
        if type(raw[field]) is not str or not raw[field]:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',field)
    for field in ('life_epoch','life_revision'):
        if parse_uint(raw[field],field,maximum=SAFE_INTEGER)<1:raise PrecisionError('INVALID_PHYSICAL_INPUT',field)
    if raw['shadow']!=qualified_shadow(raw['contact']):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','shadow')
    return canonical(raw)


class EvidenceJournal:
    """In-memory idempotency prototype, not a production durable repository."""
    def __init__(self):self._entries={}

    def put(self,envelope):
        encoded=validate_envelope(envelope)
        key=(envelope['battle_uuid'],envelope['subject'],envelope['life_epoch'],envelope['contact']['seq'])
        previous=self._entries.get(key)
        if previous is not None and previous!=encoded:
            raise PrecisionError('EVIDENCE_IDEMPOTENCY_CONFLICT','contact identity')
        self._entries[key]=encoded
        return encoded
