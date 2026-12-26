"""Forward safety regression only: no write, no new trial arm, never feed back into training."""
from trace_jobs import OUT,S3,load,verify_job,simulate,persist,metrics
from copy import deepcopy
from app.services.combat_v2.dodge_learning import TRAIN
from app.services.combat_v2.dodge_curriculum import legacy_support
from app.services.combat_v2.dodge_policy import digest

source=load(S3/'learning-evaluation-1/result.json')
permitted=legacy_support(source['candidate'],source["rows"][:TRAIN])
assert permitted==[]
results=[]
for i in range(1,4):
    x=load(OUT/f"original-job-{i}.json")
    pk=verify_job(x,i,1)
    original=x['payload']
    copy=deepcopy(original)
    copy["duel_learning"].update(schema="duel_learning_v2",legacy_cells={"1":permitted})
    sim,diag,counters,_=simulate(copy,1,'veto-regression-'+str(i),traced=True)
    normal,_,_,_=simulate(original,1,'ordinary-'+str(i),traced=False,baseline=True)
    assert sim==normal and counters["1"]["attempts"]==0 and counters["1"]["invoked"]
    assert counters["1"]["policy_checksum"]==source["candidate"]["checksum"]
    assert "legacy_cells" not in original["duel_learning"]
    results.append(dict(battle=x["battle_uuid"],original_attempts=pk["original_counts"]["attempts"],
         pre_gate_verified_job_hash=x["input_checksum"],invoice=counters["1"],
         baseline_events=digest(normal['events']),baseline_terminal=digest(normal['final_combatant_states']),
         equal_to_normal=True,rows=diag["rows"]))
persist(OUT/'forward-veto.json',dict(scope="Unpublished forward-only safety regression, not another fight or an efficacy sample. Original signed v1 payload is never modified.",eligible_cells=permitted,original_attempts=sum(r['original_attempts'] for r in results),new_active_spends=0,results=results))
print('checked',len(results),'unchanged signed v1 inputs; unsupported charges after veto',0)
