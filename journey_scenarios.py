"""Voluntary portable M02 scenario snapshots. No source records or tracking identifiers."""
from html import escape
import hashlib
import json
import re

import journey
import journey_view
import m02

SCHEMA='m02.journey-scenario.v1'
MAX_BYTES=9200
MIN_CELL=10
DAYS=('1','3','7','14','28')


def require(condition,reason):
    if not condition:raise ValueError(reason)


def exact(obj,keys):
    return isinstance(obj,dict) and set(obj)==set(keys.split())


def payload_hash(payload):
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def gates(values):
    return all(v==0 or v>=MIN_CELL for v in values)


def packet(report,mode):
    sample=mode=='journey-demo'
    counts=[r['users'] for r in report['funnel']] if report['funnel'] else None
    stages=len(report['local_only']['step_names'])
    scope=report['scope']
    dates=report['dates']
    result_metrics={'stage_users':None,'state':'no-eligible-starts','retention':None}
    if counts:
        keep=sample or (gates(counts) and gates([a-b for a,b in zip(counts,counts[1:])]))
        result_metrics['state']='available' if keep else 'small-cell-withheld'
        if keep:result_metrics['stage_users']=counts
    returns={}
    for n in DAYS:
        pairs=[r['retention'][n] for r in report['cohorts']]
        x=sum(p['returned_users'] for p in pairs);d=sum(p['eligible_users'] for p in pairs)
        if not d:returns[n]=None
        elif sample or gates([d,x,d-x]):returns[n]=[x,d]
        else:returns[n]=None
    result_metrics['retention']=returns
    p={'schema':SCHEMA,'source_class':'fictional-demo' if sample else 'operator-authorized-aggregate',
       'settings':{'acquisition_start':dates['acquisition_start'],'acquisition_through':dates['acquisition_through'],
                   'observed_through':dates['observed_through'],'cohort_period':report['cohort_period'],
                   'follow_up_days':report['follow_up_days'],'funnel_stage_count':stages,
                   'channel_restricted':scope['channel_restricted'],'cohort_date':scope['cohort_date']},
       'metrics':result_metrics}
    return {'payload':p,'integrity_sha256':payload_hash(p)}


def load(raw):
    require(isinstance(raw,str) and 0<len(raw.encode())<=MAX_BYTES,'Choose a bounded scenario JSON file.')
    def pairs(items):
        node={}
        for k,v in items:
            require(k not in node,'Repeated scenario object key.')
            node[k]=v
        return node
    e=json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:require(False,'Nonfinite scenario JSON is invalid.'))
    require(exact(e,'payload integrity_sha256') and isinstance(e['payload'],dict)
            and payload_hash(e['payload'])==e['integrity_sha256'],'Scenario format or integrity check failed.')
    p=e['payload']
    require(exact(p,'schema source_class settings metrics') and p['schema']==SCHEMA
            and p['source_class'] in ('fictional-demo','operator-authorized-aggregate'),'Unsupported scenario schema.')
    s=p['settings']
    base='acquisition_start acquisition_through observed_through cohort_period follow_up_days funnel_stage_count channel_restricted cohort_date'
    require(exact(s,base) or (exact(s,base+' clock_basis') and s['clock_basis'] in ('occurrence-utc','ga4-receipt-utc-second')),
            'Unsupported scenario settings.')
    def day(v):
        require(isinstance(v,str) and re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}',v),'Scenario dates must be ISO UTC days.')
        return m02.parse_utc(v+'T00:00:00Z')
    a,b,c=[day(s[k]) for k in ('acquisition_start','acquisition_through','observed_through')]
    require(a<=b<=c and c-a<366*journey.DAY,'Scenario date interval is invalid.')
    require(s['cohort_period'] in ('day','week') and type(s['follow_up_days']) is int and
            s['follow_up_days'] in (1,3,7,14,28) and type(s['funnel_stage_count']) is int and
            2<=s['funnel_stage_count']<=5 and type(s['channel_restricted']) is bool,'Invalid scenario scope.')
    if s['cohort_date'] is not None:
        t=day(s['cohort_date']);days=journey.DAY if s['cohort_period']=='day' else 7*journey.DAY
        require(t<=b and t+days>a and (days==journey.DAY or m02.cohort_start(t)==t),'Invalid saved cohort.')
    r=p['metrics']
    require(exact(r,'state stage_users retention') and r['state'] in ('available','small-cell-withheld','no-eligible-starts')
            and exact(r['retention'],'1 3 7 14 28'),'Invalid scenario metrics.')
    xs=r['stage_users'];is_safe=p['source_class']=='operator-authorized-aggregate'
    allow=lambda n:type(n) is int and 0<=n<=journey.MAX_ROWS
    if r['state']=='available':
        require(isinstance(xs,list) and len(xs)==s['funnel_stage_count'] and all(allow(n) for n in xs)
                 and xs[0]>0 and list(reversed(sorted(xs)))==xs,'Invalid aggregate funnel counts.')
        require(not is_safe or (gates(xs) and gates([a-b for a,b in zip(xs,xs[1:])])),'Imported private counts fall below the small-cell gate.')
    else:
        require(xs is None,'Withheld metrics cannot contain counts.')
    for pair in r['retention'].values():
        require(pair is None or (isinstance(pair,list) and len(pair)==2 and all(allow(u) for u in pair)
                and 0<=pair[0]<=pair[1] and pair[1]>0 and
                (not is_safe or gates([pair[0],pair[1],pair[1]-pair[0]]))),'Invalid or too small saved retention counts.')
    return p


def compare(a,b):
    require(a['source_class']==b['source_class'],'Compare two sources of the same class, not demo alongside user data.')
    left,right=a['settings'],b['settings']
    require(all(left[k]==right[k] for k in ('cohort_period','follow_up_days','funnel_stage_count')),
            'Use snapshots with the same cohort basis, funnel follow-up days and stage count.')
    require(left.get('clock_basis','occurrence-utc')==right.get('clock_basis','occurrence-utc'),
            'Receipt-time and occurrence-time snapshots are different populations and cannot be compared.')
    af,bf=a['metrics']['stage_users'],b['metrics']['stage_users']
    changes=None if af is None or bf is None else [
            {'step':i+1,'a':x,'b':y,'change_users':y-x,
             'change_percentage_points':round(100*(y/bf[0]-x/af[0]),6)}
            for i,(x,y) in enumerate(zip(af,bf))]
    rf={}
    for day in DAYS:
        x,y=(a['metrics']['retention'][day],b['metrics']['retention'][day])
        rf[day]={'a':x,'b':y,'change_percentage_points':round(100*(y[0]/y[1]-x[0]/x[1]),6) if x and y else None}
    return {'schema':'m02.journey-scenario-comparison.v1','source_class':a['source_class'],
            'baseline':left,'challenger':right,'clock_basis':left.get('clock_basis','occurrence-utc'),'metric_states':[a['metrics']['state'],b['metrics']['state']],
            'stage_changes':changes,'retention':rf,
            'warnings':['Descriptive comparison, not causal insight or proof of the same source data.',
                        'Operator attests comparable ordered events and return definition; labels and raw data are not in the snapshots.',
                        'Each window can contain a different eligible population. Aggregate files are not an anonymization guarantee.']}


def form(error=''):
    alert=f'<p class="error" role="alert">{escape(error)}</p>' if error else ''
    return journey_view.page("Scenario comparison",f'''
<header><p class="eyebrow">M02 / Engagement Analytics</p><h1>Compare saved scenarios</h1>
<p>Compare two previously downloaded journey snapshots. The app stores neither your source data nor your scenario files.</p>
<a href="/journey">Back to Journey workspace</a></header>
<form action="/scenarios" method="post"><h2>Choose baseline and challenger</h2>{alert}
<p>Use <strong>Save bounded scenario JSON</strong> in the Journey workspace. Select the file or paste its content.</p>
<div class="controls">
<div><label for="baseline_file">Load baseline JSON</label><input type="file" id="baseline_file" accept=".json,application/json">
<label for="baseline">Baseline JSON</label><textarea id="baseline" name="baseline" rows="6" maxlength="{MAX_BYTES}" required spellcheck="false"></textarea></div>
<div><label for="challenger_file">Load challenger JSON</label><input type="file" id="challenger_file" accept=".json,application/json">
<label for="challenger">Challenger JSON</label><textarea id="challenger" name="challenger" rows="6" maxlength="{MAX_BYTES}" required spellcheck="false"></textarea></div>
</div><p id="scenario-file-status" role="status"></p>
<p>Snapshots store dates, cohort basis, stage positions, scope flags, and bounded aggregates. They omit names, IDs, source rows and source fingerprints. Changing the underlying data does not update an earlier downloaded snapshot.</p>
<label><input type="checkbox" name="compatible" value="yes" required> Both snapshots use the same ordered event meaning and return definition. I’ve checked the scope and expected differences.</label>
<div class="buttons"><button name="output" value="html">Compare scenarios</button> <button name="output" value="json">Download comparison</button></div></form>
<script src="/scenarios.js" defer></script>''')


def markup(r):
    e=lambda o:escape(str(o),quote=True)
    p=lambda o:'Unavailable' if o is None else f'{o:+.1f} pp'
    rows=''.join(f'<tr><th scope="row">Stage {x["step"]}</th><td>{x["a"]}</td><td>{x["b"]}</td><td>{x["change_users"]:+}</td><td>{p(x["change_percentage_points"])}</td></tr>'
                 for x in r['stage_changes'] or [])
    if not rows:rows='<tr><td colspan="5">No comparable stage counts (unavailable or withheld).</td></tr>'
    show=lambda pair:'Not observed or withheld' if pair is None else f'{pair[0]}/{pair[1]}'
    ret=''.join(f'<tr><th scope="row">Day {n}</th><td>{show(x["a"])}</td><td>{show(x["b"])}</td><td>{p(x["change_percentage_points"])}</td></tr>'
                for n,x in r['retention'].items())
    def scope(s):
        return (f'{s["acquisition_start"]} through {s["acquisition_through"]}, observed through {s["observed_through"]}; '
                + ('channel-restricted' if s['channel_restricted'] else 'all channels')
                + ('; cohort '+s['cohort_date'] if s['cohort_date'] else '; all cohorts'))
    return journey_view.page("Scenario comparison results",f'''
<header><p class="eyebrow">M02 / Engagement Analytics</p><h1>Saved scenario comparison</h1>
<a href="/scenarios">Compare two other scenarios</a> · <a href="/journey">Run another journey</a></header>
<section><h2>Comparison scope</h2><p>Baseline: {e(scope(r["baseline"]))}.<br>Challenger: {e(scope(r["challenger"]))}.</p>
<p>Source class: {e(r["source_class"])}. Time basis: {e(r["clock_basis"])}. Stage availability: {e(" / ".join(r["metric_states"]))}.</p><ul>{''.join(f'<li>{e(w)}</li>' for w in r['warnings'])}</ul></section>
<section><h2>Funnel performance</h2><div class="scroll" tabindex="0" aria-label="Funnel comparison table"><table>
<caption>Stage users and share of starts</caption><thead><tr><th scope="col">Stage</th><th scope="col">Baseline users</th><th scope="col">Challenger users</th><th scope="col">User difference</th><th scope="col">Share difference</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<section><h2>Retention differences</h2><div class="scroll" tabindex="0" aria-label="Retention comparison table"><table>
<caption>Returns over observed eligible users</caption><thead><tr><th scope="col">Age</th><th scope="col">Baseline</th><th scope="col">Challenger</th><th scope="col">Rate difference</th></tr></thead><tbody>{ret}</tbody></table></div></section>''')


SCRIPT=b"""'use strict';
const status = document.getElementById('scenario-file-status');
for(const role of ['baseline','challenger']){
 const picker=document.getElementById(role+'_file'), text=document.getElementById(role);
 picker.addEventListener('change',async()=>{
   const current=picker.files[0];
   if(!current)return;
   text.value='';
   if(current.size>9200){status.textContent='That file exceeds the scenario size limit.';return;}
   try{
     const value=new TextDecoder('utf-8',{fatal:true}).decode(await current.arrayBuffer());
     if(picker.files[0]!==current)return;
     text.value=value;status.textContent=role+' scenario loaded. Compare to validate it.';
   }catch(_){if(picker.files[0]===current)status.textContent='Could not read this file as UTF-8.';}
 });
}
"""
