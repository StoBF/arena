"""Observed causal limitations, not an authorization to settle hero death."""
from copy import deepcopy
from app.services.combat_v2.qualified_contract import active, CAPABILITY
from app.services.combat_v2.qualified_ai import EXTENSION_CHECKSUM
from app.services.combat_v2.precision_numeric import checksum, PrecisionError


def note(context, actor, operation, detail):
    if not active(context):return
    history=context.numeric_dependencies.setdefault(actor.snapshot.combatant_id,{})
    history.setdefault(operation,dict(operation=operation,detail=detail,first_tick=context.current_tick,status='NOT_YET_QUALIFIED'))


def dependencies(context,source,target):
    rows=[]
    for actor in (source,target):
        if actor is None:continue
        cid=actor.snapshot.combatant_id
        rows.extend(dict(actor=cid,**deepcopy(row)) for _,row in sorted(context.numeric_dependencies.get(cid,{}).items()))
    return rows


def causal_record(contact,dependencies):
    body=dict(seq=contact['seq'],tick=contact['tick'],source=contact['source'],target=contact['target'],
        execution=CAPABILITY,coefficient_extension_checksum=EXTENSION_CHECKSUM,
        observed_unqualified_dependencies=dependencies,
        qualification='NOT_EVALUATED',
        # No promotion from an empty trace: uninstrumented skill/terrain/control
        # branches are not proved merely because a marker did not fire.
        missing_proof='OBSERVED_CAUSAL_CONSUMER_UNQUALIFIED' if dependencies else 'CAUSAL_EXECUTION_CERTIFICATE_INCOMPLETE')
    return {**body,'checksum':checksum(body)}


def validate_causal(row,contact):
    if row.get('execution')!=CAPABILITY or row.get('coefficient_extension_checksum')!=EXTENSION_CHECKSUM:
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','execution dependency version')
    if any(row.get(k)!=contact.get(k) for k in ('seq','tick','source','target')) or row.get('qualification')!='NOT_EVALUATED':
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','causal contact join')
    if checksum({k:v for k,v in row.items() if k!='checksum'})!=row.get('checksum'):
        raise PrecisionError('FATALITY_EVIDENCE_MISMATCH','causal dependency hash')
    return row
