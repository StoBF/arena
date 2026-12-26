"""Private precision-v2 observations. No settlement adapter or death authority."""
import hashlib
from pathlib import Path
from app.services.combat_v2.precision_evidence import ContactCollector as LegacyCollector, SHADOW_POLICY
from app.services.combat_v2.precision_numeric import checksum, ratio, PrecisionError, canonical
from app.services.combat_v2.rational_registry import PROFILE, POLICY, REGISTRY_CHECKSUM
from app.services.combat_v2.rational_math import decoded, source as number

VERSION='private_combat_numeric_v2'

def source_identity(execution=False):
    root=Path(__file__).resolve().parent
    # Locally computed inventory. A consumer must compare with its trusted
    # deployment allowlist; this hash alone is neither authentication nor approval.
    paths=root.rglob('*.py') if execution else root.glob('*.py')
    files={(p.relative_to(root).as_posix() if execution else p.name):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    return dict(files=files,checksum=checksum(files),trusted_deployment=False)

class ContactCollector(LegacyCollector):
    rational=True
    def __init__(self,initial):
        super().__init__(initial)
        self.anatomy=[]
        self._anatomy_hashes=[]
        self.resources=[]
        from app.services.combat_v2.qualified_contract import CAPABILITY
        self.execution=CAPABILITY in initial.get('required_capabilities',[])
        from app.services.combat_v2.tactical_contract import CAPABILITY as TACTICAL
        self.tactical=TACTICAL in initial.get('required_capabilities',[])
        self.causal=[]
        self._pending_dependencies={}
        self.producer_trace = None
        self.installed=source_identity(self.execution)
        self.source_checksum=checksum([p['hero_stat_contract']['numeric_policy'] for p in initial['participants']])

    def capture(self,context,source,target,damage,*,raw,zone,ability,kind,effect):
        # Existing common envelope fields remain diagnostic and byte-exact ints.
        super().capture(context,source,target,damage,raw=raw,zone=zone,ability=ability,kind=kind,effect=effect)
        row=self.pending[target.snapshot.combatant_id]
        prior=decoded(target.zone_trauma.get(zone,0),6) if zone else number(0)
        row['prior_zone_trauma_micro']=str(round(prior*1000000))
        from app.services.combat_v2.precision_runtime import attack_power
        row['effective_attack_source']=str(attack_power(source)) if source is not None else None
        if self.execution:
            from app.services.combat_v2.qualified_evidence import dependencies
            self._pending_dependencies[target.snapshot.combatant_id]=dependencies(context,source,target)
        if self.producer_trace is not None:
            self.producer_trace.contact(row)

    def observe(self,event):
        event_ref = self.producer_trace.event(event) if self.producer_trace is not None else None
        before=len(self.records)
        super().observe(event)
        if self.execution and len(self.records)>before:
            from app.services.combat_v2.qualified_evidence import causal_record
            contact=self.records[-1]
            self.causal.append(causal_record(contact,self._pending_dependencies.pop(contact['target'])))
        if self.producer_trace is not None and len(self.records) > before:
            self.producer_trace.join_contact(self.records[-1], event_ref)

    def anatomical(self,context,source,target,resolution,before,added,after,severity,resistance):
        candidates=[r for r in self.records if r['target']==target.snapshot.combatant_id and r['tick']==context.current_tick]
        if not candidates:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','missing anatomical contact')
        contact=candidates[-1]
        if int(contact['prior_zone_trauma_micro'])!=round(before*1000000):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','prior/current trauma')
        self.anatomy.append(dict(seq=contact['seq'],target=contact['target'],source=contact['source'],zone=contact['zone'],
            prior_micro=str(round(before*1000000)),current_micro=str(round(added*1000000)),after_micro=str(round(after*1000000)),
            severity=severity,effective_resistance=ratio(number(resistance)),raw_attack=contact['raw_damage'],
            post_defense_preclamp=contact['damage'],pre_hp=contact['pre_hp'],ability=contact['ability'],effect=contact['effect'],
            policy=POLICY,source_checksum=self.source_checksum,version=VERSION))
        self._anatomy_hashes.append(checksum(self.anatomy[-1]))
        if self.producer_trace is not None:
            self.producer_trace.anatomy(self.anatomy[-1])

    def audit(self):
        result = dict(version=VERSION,profile=PROFILE,policy=POLICY,registry_checksum=REGISTRY_CHECKSUM,
            source_checksum=self.source_checksum,installed_source=self.installed,initial_hash=self.initial_hash,
            preclamp=self.records,anatomy=self.anatomy,resources=self.resources,
            shadow_policy=SHADOW_POLICY,direct_contacts_qualified=0,
            shadow=[dict(seq=r['seq'],outcome='NOT_EVALUATED',reason='UPSTREAM_KERNEL_CONSUMERS_UNQUALIFIED',authoritative=False) for r in self.records],
            whole_combat_proven=False,validated_settlement_envelopes=[])
        if self.execution:
            from app.services.combat_v2.qualified_contract import CAPABILITY
            result.update(execution=CAPABILITY,causal_dependencies=self.causal)
        if self.tactical:
            from app.services.combat_v2.tactical_evidence import build
            from app.services.combat_v2.tactical_contract import CAPABILITY
            result.update(execution=CAPABILITY,causal_certificates=[build(contact,
                next((a for a in self.anatomy if a['seq']==contact['seq']),None),
                next(c['observed_unqualified_dependencies'] for c in self.causal if c['seq']==contact['seq']),
                initial_hash=self.initial_hash,source_checksum=self.installed['checksum']) for contact in self.records])
        return result

def diagnostic_envelopes(initial,events,collector,bindings,*,end_reason):
    """Immutable diagnostic journal input, explicitly NOT settlement evidence.

    No supplied implementation hash is accepted. Source identity is measured by
    the collector and compared to locally installed bytes again at export.
    Life bindings still require a separately trusted caller/repository.
    """
    if (end_reason=='technical_failure' or initial.get('combat_profile')!=PROFILE
        or checksum(initial)!=collector.initial_hash or collector.pending
        or collector.installed!=source_identity(collector.execution)):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','unvalidated battle/source')
    if ([checksum(r) for r in collector.records]!=collector._record_hashes
        or [checksum(r) for r in collector.anatomy]!=collector._anatomy_hashes):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','changed private capture')
    indexed={e['seq']:e for e in events}
    if (len(indexed)!=len(events) or list(indexed)!=sorted(indexed) or not events
        or events[-1]['event_type']!='BATTLE_ENDED' or events[-1]['payload'].get('end_reason')!=end_reason):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','event terminal/order')
    required={p['combatant_id'] for p in initial['participants'] if p['team_id']=='a'}
    bound={b.actor:b for b in bindings}
    if set(bound)!=required or len(bound)!=len(bindings):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','life bindings')
    result=[]
    for contact in collector.records:
        if checksum(indexed.get(contact['seq']))!=contact['event_checksum']:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','event hash')
        if contact['target'] not in bound:continue
        b=bound[contact['target']]
        body=dict(version=VERSION,profile=PROFILE,policy=POLICY,registry_checksum=REGISTRY_CHECKSUM,
            installed_source_checksum=collector.installed['checksum'],source_checksum=collector.source_checksum,
            battle_uuid=initial['battle_uuid'],initial_checksum=collector.initial_hash,events_checksum=checksum(events),
            subject=b.subject,life_epoch=str(b.epoch),life_revision=str(b.revision),lock_checksum=b.lock_checksum,
            contact=contact,anatomy=next((r for r in collector.anatomy if r['seq']==contact['seq']),None),
            shadow_policy=SHADOW_POLICY,shadow=dict(outcome='NOT_EVALUATED',reason='UPSTREAM_KERNEL_CONSUMERS_UNQUALIFIED',authoritative=False),
            qualification='DIAGNOSTIC_ONLY',trusted_deployment=False)
        if collector.execution:
            from app.services.combat_v2.qualified_evidence import validate_causal
            causal=next((r for r in collector.causal if r['seq']==contact['seq']),None)
            if causal is None:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','missing causal record')
            body['causal_dependencies']=validate_causal(causal,contact)
        if collector.tactical:
            from app.services.combat_v2.tactical_evidence import build,validate
            certificate=build(contact,body['anatomy'],causal['observed_unqualified_dependencies'],
                initial_hash=collector.initial_hash,source_checksum=collector.installed['checksum'])
            body['causal_certificate']=validate(certificate,contact,body['anatomy'],trusted_source_checksum=collector.installed['checksum'])
        result.append({**body,'checksum':checksum(body)})
    return tuple(result)

def validate_diagnostic(raw,*,trusted_source_checksum):
    """Repository validation with a locally provisioned source identity.

    The trust argument is server configuration, never taken from the request.
    It establishes byte consistency only; production deployment approval is absent.
    """
    from app.services.combat_v2.precision_evidence import valid_hash,validate_contact,parse_uint
    fields={'version','profile','policy','registry_checksum','installed_source_checksum','source_checksum','battle_uuid','initial_checksum','events_checksum','subject','life_epoch','life_revision','lock_checksum','contact','anatomy','shadow_policy','shadow','qualification','trusted_deployment','checksum'}
    if isinstance(raw,dict) and 'causal_certificate' in raw:
        from app.services.combat_v2.tactical_evidence import validate
        certificate=validate(raw['causal_certificate'],raw['contact'],raw['anatomy'],trusted_source_checksum=trusted_source_checksum)
        if certificate['initial_hash']!=raw['initial_checksum']:
            raise PrecisionError('INVALID_CAUSAL_CERTIFICATE','initial input join')
        fields.add('causal_certificate')
    if isinstance(raw,dict) and 'causal_dependencies' in raw:
        from app.services.combat_v2.qualified_evidence import validate_causal
        validate_causal(raw['causal_dependencies'],raw['contact'])
        fields.add('causal_dependencies')
    if (type(raw) is not dict or set(raw)!=fields or raw['version']!=VERSION or raw['profile']!=PROFILE or raw['policy']!=POLICY
        or raw['registry_checksum']!=REGISTRY_CHECKSUM or raw['installed_source_checksum']!=trusted_source_checksum
        or raw['qualification']!='DIAGNOSTIC_ONLY' or raw['trusted_deployment'] is not False
        or raw['shadow_policy']!=SHADOW_POLICY or raw['shadow']!=dict(outcome='NOT_EVALUATED',reason='UPSTREAM_KERNEL_CONSUMERS_UNQUALIFIED',authoritative=False)):
        raise PrecisionError('UNSUPPORTED_EVIDENCE_VERSION','diagnostic')
    if checksum({k:v for k,v in raw.items() if k!='checksum'})!=raw['checksum']:raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','diagnostic hash')
    for field in ('registry_checksum','installed_source_checksum','source_checksum','initial_checksum','events_checksum','lock_checksum'):
        if not valid_hash(raw[field]):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH',field)
    for field in ('life_epoch','life_revision'):
        if parse_uint(raw[field],field)<1:raise PrecisionError('INVALID_PHYSICAL_INPUT',field)
    if any(type(raw[k]) is not str or not raw[k] for k in ('battle_uuid','subject')):raise PrecisionError('INVALID_PHYSICAL_INPUT','identity')
    contact=dict(raw['contact']);attack=contact.pop('effective_attack_source')
    if attack is not None:parse_uint(attack,'effective_attack_source')
    validate_contact(contact)
    anatomy=raw['anatomy']
    if anatomy is not None:
        if anatomy['seq']!=contact['seq'] or anatomy['prior_micro']!=contact['prior_zone_trauma_micro'] or anatomy['post_defense_preclamp']!=contact['damage']:
            raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','anatomical join')
        prior,current,after=(parse_uint(anatomy[k],k) for k in ('prior_micro','current_micro','after_micro'))
        if prior>100000000 or current>30000000 or after!=min(100000000,prior+current):raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','trauma equation')
    return canonical(raw)
