"""One-time preregistration. The two pilot files are the only outcomes read."""
from experiment_tools import *
from datetime import datetime,timezone
if (D/'experiment-protocol.json').exists():raise RuntimeError('Protocol already frozen')
heroes=get('experiment-heroes.json')
assert len(heroes)==24 and get('pilot-inputs.json')==heroes[:4]
assert len({h['hero_id'] for h in heroes})==len({h['user_id'] for h in heroes})==24
short=get('experiment-pilot-short.json'); natural=get('experiment-pilot-full.json')
counts=Counter(r['ledger']['sample']['view']['ticks_to_contact'] for r in short['rows'] if r['ledger']['sample'])
inputs=[digest(h) for h in heroes]
def schedule(start,opponent,count,room):
    return [dict(hero=start+i,opponent=opponent+(i+j)%count,side=('a','b')[j],room=room+2*i+j) for i in range(count) for j in range(2)]
experiment=dict(schema="stage3.1-visible-timing-20261219-r1",created=datetime.now(timezone.utc).isoformat(),
    source_order_sha256=hashlib.sha256((D/'experiment-heroes.json').read_bytes()).hexdigest(),
    snapshots_sha256=inputs,registry="indices zero-based into generated order; never filter by attribute, role, availability of attempts or result",
    pilot=dict(hero_indices=[0,1,2,3],short_count=len(short['rows']),short_timing_samples=dict(counts),
               short_cpu=short['cpu'],short_wall=short['wall'],natural_fights=len(natural['rows']),
               natural_opportunities=[r['ledger']['opportunities'] for r in natural['rows']],
               natural_cpu=sum(r['cpu'] for r in natural['rows']),natural_seconds=[r['wall'] for r in natural['rows']]),
    families=dict(legacy="unchanged Stage 3 controller, sparse fit, ties, thresholds & promotion applied to the same personal paired inputs; paired v1 shadow, not transferable to production",
         practice="96 east/west middle lane + coach pool A; 32 elevated mirrored lane + coach pool B; 192 vertical lanes + coach pool C. Seeds keyed to snapshot, split and index. No ordinary final opponent in any coaching pool.",
         choices="ordinary attack variants stratified by natural pre-combat jab vs hook/heavy via up to 128 variant-only previews, never contact or defense rolls. Simultaneous melee gap 120–130 and moving contact 137–171, near approaches and far controls; no change to engine.",
         final="7 new generated students 10..16 vs 7 opponents 17..23; normal spawn and sides with room family 3127. No ordinary duel seen until all seven personal policy results and comparator have been sealed."),
    development=schedule(4,7,3,3114000),final=schedule(10,17,7,3127000),
    control_arms=['baseline','heavy','hook','always','contact'],
    comparator="Highest unweighted mean full-fight net HP utility across six development duels among heavy, hook, always, contact; tie order as listed. Lock the rule before any learner fit. Apply same rule in per-hero promotion and final.",
    timing="heavy and hook on that variant at either legal tick, always when lawful, contact only when ticks_to_contact == 0; preserve ordinary guard/parry priority, 12 STA reserve gate.",
    candidate=dict(model="supported_context_v2: visible variant × remaining ticks, no calibration on final sample. Require >=8 valid explored examples and >=2 independent confirmed saves per used cell. Remove the largest gain before computing per-cell HP minus 0.02 per extra STA, shrink to no gain using 8 pseudo-observations. Compare thresholds 0.08 and 0.20 on selection; tie prefer 0.20. No action on unknown.",
        delivery="unchanged: >=12 train, >=20 promotion opportunities and >=12 distant controls",
        promotion="all former safety gates and minimum paired advantage over both controls; >=2 verified saves and strictly more than each control. Require >=4 final opportunities for each 0/1 timing, >=1 selection opportunity, and strict paired lower 95% utility confidence bound >0 against BOTH controls. No benefit or undercoverage retains earlier approved policy; candidate effects separately exploratory."),
    final_arms=['baseline','heavy','hook','always','contact','stage3','candidate','restored'],
    paired="Use immutable ordinary room input for all arms, including A/B/A; final treatment is approved artifact or original defense on rejection. Report unapproved shadow separately, never promote from ordinary trials. Deduplicate identical arms by hashes, count each natural pair once.",
    primary="paired mean change in outgoing - incoming actual damage - 0.02 * active dodge STA over complete ordinary fights. Min meaningful +1 HP each vs original and frozen comparator, with both lower two-way resampled 95% bounds >0.",
    resource_guardrails=dict(mean_offense_loss_max_hp=1,mean_extra_dodge_sta_max=12,mean_relative_duration_growth_max=.05,extra_stalls=0,extra_false_reactions=0,displaced_guards=0,lower_win_fraction=False),
    uncertainty="2500 independent hero and opponent cluster resamples (multinomial with replacement; product weights on observed crossed cells, discard empty resamples). Seed 311219. Percentile 2.5/97.5; descriptive not powered population inference for 7x7 sparse design. Report all-enrolled and promoted-only; zero denominator null.",
    coverage_min=dict(independent_enrolled=7,independent_opponents=7,per_timing_baseline_opportunities=10,promoted_for_subset_claim=4),
    rationale="Pilot 4 ordinary fights and 144 short runs establish frequency and cost only. A 14-pair full test is expected to be underpowered; 10 opportunities per timing and at least 4 supported heroes avoid claims from one save. 1 HP is a provisional materiality floor for a resource-consuming choice, not a balance target.",
    budget=dict(heroes=7,opponents=7,practice_per_hero=320,max_practice_kernel_runs_per_hero=1120,full_development_runs=30,
                full_final_runs=112,max_ticks_short=8,max_ticks_full="normal production default",max_processes=1,
                wall_seconds=5400,wall_scope="sum of measured offline runner wall times, excluding user waits, code review and other suites; only one model computation at a time.",
                stop="Finish fixed lists, including ties, rejection and no attempts. On budget or input/integrity error stop and preserve all partial results; no extension, resampling, replacement or fit to final."))
sha=keep('experiment-protocol.json',experiment)
(D/'experiment-protocol.sha256').write_text(sha+'  experiment-protocol.json\n',encoding='ascii')
print(sha,experiment['pilot'])
