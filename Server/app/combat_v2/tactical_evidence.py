"""Explicit T causal dependency graph. Incomplete ancestry cannot authorize shadow.

This version deliberately keeps incomplete instrumentation visible. Numeric
leaf proofs, fixture bindings and a matching deployment hash are separate facts.
"""
from copy import deepcopy
from app.services.combat_v2.precision_numeric import checksum, PrecisionError
from app.services.combat_v2.tactical_contract import CAPABILITY
from app.services.combat_v2.tactical_ai import EXTENSION_CHECKSUM

VERSION='causal_execution_certificate_v1'
STATUSES=('QUALIFIED','QUALIFIED_WITH_BOUNDS','NOT_APPLICABLE_PROVEN','UNQUALIFIED_OBSERVED',
          'INCOMPLETE_INSTRUMENTATION','UNSUPPORTED_NUMERIC_DOMAIN','INVALID_EVIDENCE','TECHNICAL_FAILURE')
# Ordered required DAG. Every node appears; absent observations never remove a node.
GRAPH={
 'actor_inputs':[],
 'actor_ai':['actor_inputs'],
 'target_ai':['actor_inputs'],
 'target_selection':['actor_ai','target_ai'],
 'terrain':['actor_inputs'],
 'movement':['target_selection','terrain'],
 'effect_composition':['actor_inputs'],
 'action_availability':['movement','effect_composition'],
 'timing':['action_availability'],
 'delivery':['timing','target_selection'],
 'rng_defense':['delivery','target_ai'],
 'exact_damage':['rng_defense','effect_composition'],
 'anatomy':['exact_damage'],
 'frozen_evidence':['anatomy'],
}
GRAPH_CHECKSUM=checksum(GRAPH)


def build(contact,anatomy,observations,*,initial_hash,source_checksum):
    """Real observations attached as leaves, not a fabricated closed ancestry."""
    leaves=deepcopy(observations)
    nodes=[]
    for name,parents in GRAPH.items():
        # A leaf's exact arithmetic does not prove the omitted control path.
        related=[r for r in leaves if (name=='actor_ai' and r['actor']==contact['source'])
                 or (name=='target_ai' and r['actor']==contact['target'])]
        status='INCOMPLETE_INSTRUMENTATION'
        if related and any(r.get('status')=='NOT_YET_QUALIFIED' for r in related):status='UNQUALIFIED_OBSERVED'
        proof=dict(observed=related,reason='Mandatory event-by-event ancestry and positive branch non-applicability not fully instrumented')
        if name=='exact_damage':proof=dict(contact_checksum=checksum(contact),reason='Exact scalar capture; upstream DAG closure still required')
        if name=='anatomy':proof=dict(anatomy_checksum=checksum(anatomy) if anatomy else None,reason='Anatomical capture join; upstream DAG closure still required')
        if name=='frozen_evidence':proof=dict(event_checksum=contact['event_checksum'],reason='Checksum integrity does not prove source trust or missing ancestry')
        nodes.append(dict(id=name,depends_on=parents,status=status,proof=proof))
    body=dict(version=VERSION,execution=CAPABILITY,graph_checksum=GRAPH_CHECKSUM,
        coefficient_extension_checksum=EXTENSION_CHECKSUM,seq=contact['seq'],tick=contact['tick'],
        source=contact['source'],target=contact['target'],contact_checksum=checksum(contact),
        anatomy_checksum=checksum(anatomy) if anatomy else None,initial_hash=initial_hash,
        installed_source_checksum=source_checksum,nodes=nodes,status='INCOMPLETE_INSTRUMENTATION',
        complete=False,shadow_eligible=False,production_authorized=False,
        source_trust='REQUIRES_SERVER_ALLOWLIST',life_binding='NOT_ESTABLISHED_BY_NUMERIC_CERTIFICATE')
    return {**body,'checksum':checksum(body)}


def validate(row,contact,anatomy,*,trusted_source_checksum=None):
    if (not isinstance(row,dict) or row.get('version')!=VERSION or row.get('execution')!=CAPABILITY
            or row.get('graph_checksum')!=GRAPH_CHECKSUM or row.get('coefficient_extension_checksum')!=EXTENSION_CHECKSUM
            or row.get('contact_checksum')!=checksum(contact) or row.get('anatomy_checksum')!=(checksum(anatomy) if anatomy else None)
            or any(row.get(k)!=contact.get(k) for k in ('seq','tick','source','target'))
            or checksum({k:v for k,v in row.items() if k!='checksum'})!=row.get('checksum')):
        raise PrecisionError('INVALID_CAUSAL_CERTIFICATE','version/identity/integrity')
    if trusted_source_checksum is not None and row.get('installed_source_checksum')!=trusted_source_checksum:
        raise PrecisionError('UNTRUSTED_CAUSAL_SOURCE','deployment identity')
    nodes=row.get('nodes',[])
    if (not isinstance(nodes,list) or any(not isinstance(n,dict) for n in nodes) or [n.get('id') for n in nodes]!=list(GRAPH)
            or any(n.get('depends_on')!=GRAPH[n['id']] or n.get('status') not in STATUSES or not isinstance(n.get('proof'),dict) for n in nodes)):
        raise PrecisionError('INVALID_CAUSAL_CERTIFICATE','mandatory dependency graph')
    # This instrumentation revision cannot attest a complete path. Rehashing a
    # caller-declared QUALIFIED flag cannot manufacture missing producer proofs.
    if (row.get('complete') is not False or row.get('shadow_eligible') is not False
            or row.get('production_authorized') is not False or row.get('status')!='INCOMPLETE_INSTRUMENTATION'
            or any(n['status'] not in ('INCOMPLETE_INSTRUMENTATION','UNQUALIFIED_OBSERVED') for n in nodes)
            or row.get('source_trust')!='REQUIRES_SERVER_ALLOWLIST'
            or row.get('life_binding')!='NOT_ESTABLISHED_BY_NUMERIC_CERTIFICATE'):
        raise PrecisionError('INCOMPLETE_CAUSAL_CERTIFICATE','closed ancestry proof unavailable in this instrumentation revision')
    return row
