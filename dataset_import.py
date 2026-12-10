"""M02 attended first-party event import and disclosure-safe cohort review."""
from collections import defaultdict, Counter
import csv
from datetime import datetime, timezone
import io
import json
from html import escape
from pathlib import Path
import re
from urllib.parse import parse_qs

import journey
import journey_scenarios
import journey_view
import m02

FIELDS={
    'first-party':('record_key','visitor_key','occurred_at','source_group','event_name'),
    'ga4-shaped':('source_record_id','user_pseudo_id','event_timestamp','event_date','source_group','event_name'),
}
NAMES={'first-party':'First-party event CSV','ga4-shaped':'GA4-shaped flat receipt export'}
DEFAULTS={**journey.DEFAULT,'steps':'page_view,begin_checkout,purchase','return_event':'page_view','group':'week'}
DEMO=Path(__file__).resolve().parent/'fixtures'/'forge081-ga4-shaped.csv'
LIMIT=512*1024
MAX_ROWS=40_000
SCHEMA='m02.dataset-workspace.v1'
LEGEND={'record_key':'Unique source row key, remapped in this request only','source_record_id':'Operator-added stable row key, not a GA4 field',
    'visitor_key':'Pseudonymous visitor, remapped in this request only','user_pseudo_id':'Pseudonymous visitor, remapped in this request only',
    'occurred_at':'Actual UTC seconds supplied by the operator','event_timestamp':'GA4 UTC receipt microseconds, floored to seconds',
    'event_date':'Validates reported property-local date only, not used for UTC cohort assignment',
    'source_group':'Operator-chosen coarse source-group code, not GA4 attribution','event_name':'Exact case-sensitive operator event name'}
CHRONOLOGY='GA4-shaped mode orders by receipt, not device occurrence, and floors microseconds to seconds. Same-second event order is not inferred. Results are receipt cohorts, not standard GA4 reports.'


class InputError(ValueError):
    """Fixed wording safe to display without echoing the original input."""


def require(ok,msg):
    if not ok:raise InputError(msg)


def iso_receipt(micros):
    require(re.fullmatch('[0-9]{15,16}',micros),'Invalid timestamp field.')
    us=int(micros)
    dt=datetime.fromtimestamp(us//1_000_000,timezone.utc)
    require(1970<=dt.year<=2099,'Invalid epoch range.')
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ'),us


def parse_row(row,profile):
    if profile=='ga4-shaped':
        key,uid,micros,reported_day,source,event=row
        utc, finer=iso_receipt(micros)
        require(re.fullmatch('[0-9]{8}',reported_day),'Invalid GA4 property date.')
        pd=datetime.strptime(reported_day,'%Y%m%d')
        require(1970<=pd.year<=2099,'Invalid GA4 property date.')
        cross=pd.strftime('%Y-%m-%d')!=utc[:10]
    else:
        key,uid,utc,source,event=row
        finer=m02.parse_utc(utc)*1_000_000
        reported_day=None
        cross=False
    require(all(m02.KEY.fullmatch(x) for x in (key,uid,source,event)),'Required codes missing or malformed.')
    return key,(uid,utc,source.casefold(),event,finer,reported_day),cross


def map_bundle(blobs,profile):
    require(profile in FIELDS and 1<=len(blobs)<=2 and 0<sum(map(len,blobs))<=LIMIT,'Choose one or two matching CSVs, at most 512 KiB total.')
    health=Counter()
    variants=defaultdict(Counter)
    for i,blob in enumerate(blobs,1):
        try:
            rows=csv.reader(io.StringIO(blob.decode('utf-8-sig'),newline=''),strict=True)
            header=next(rows,[])
            require(len(set(header))==len(header) and set(header)==set(FIELDS[profile]),
                f'CSV {i} headers do not match the selected profile. Remove ID, payload and other unsupported columns.')
            indices=[header.index(name) for name in FIELDS[profile]]
            for row in rows:
                health['input_rows']+=1
                require(health['input_rows']<=MAX_ROWS,'Bundle exceeds 40,000 raw CSV rows.')
                if len(row)!=len(header):
                    health['wrong_column_count_rows']+=1
                    continue
                try:
                    values=[row[k].strip() for k in indices]
                    key,normal,_=parse_row(values,profile)
                except (ValueError,OverflowError,OSError):
                    health['invalid_or_missing_value_rows']+=1
                    continue
                variants[key][normal]+=1
        except UnicodeError:
            raise InputError(f'CSV {i} is not readable UTF-8.') from None
        except csv.Error:
            raise InputError(f'CSV {i} is malformed; use flat comma-separated rows with complete quoting.') from None
    identities={}
    buffer=io.StringIO(newline='')
    writer=csv.writer(buffer,lineterminator='\n')
    writer.writerow(m02.FIELDS)
    collision_groups=defaultdict(set)
    accepted=[]
    ambiguous=defaultdict(set)
    for choices in variants.values():
        if len(choices)>1:
            health['conflicting_record_rows']+=sum(choices.values());health['conflicting_record_keys']+=1
            continue
        key=next(iter(choices))
        uid,utc,src,event,finer,reported_day=key
        health['duplicate_delivery_rows']+=choices[key]-1
        health['accepted_events']+=1
        health['property_date_differs_from_utc_rows']+=int(reported_day is not None and reported_day!=utc[:10].replace('-',''))
        health['fractional_receipt_rows']+=int(finer%1_000_000!=0)
        identities.setdefault(uid,len(identities))
        collision_groups[identities[uid],utc].add(event)
        ambiguous[identities[uid],utc,event].add(src)
        accepted.append((identities[uid],utc,src,event))
    for seq,(uid,utc,src,event) in enumerate(accepted,1):
        # Same-second, same-event simultaneous different sources cannot establish channel attribution.
        if len(ambiguous[uid,utc,event])>1:src="ambiguous-source"
        writer.writerow((f'e{seq:06d}',f'u{uid}',utc,src,event))
    checks={k:health[k] for k in ('input_rows','wrong_column_count_rows','invalid_or_missing_value_rows','duplicate_delivery_rows',
                                  'conflicting_record_rows','conflicting_record_keys','accepted_events',
                                  'property_date_differs_from_utc_rows','fractional_receipt_rows')}
    require(checks['input_rows']==sum(checks[k] for k in ('wrong_column_count_rows','invalid_or_missing_value_rows',
                                       'duplicate_delivery_rows','conflicting_record_rows','accepted_events')),'Could not reconcile CSV input counts.')
    audit={'mapping_profile':NAMES[profile],'clock':'GA4-shaped export receipt UTC' if profile=='ga4-shaped' else 'Operator occurrence UTC',
           'file_count':len(blobs),'counts':checks,'same_user_second_multitype_groups':sum(len(x)>1 for x in collision_groups.values()),
           'same_event_source_conflict_groups':sum(len(x)>1 for x in ambiguous.values()),'mapped_fields':FIELDS[profile]}
    return buffer.getvalue().encode('utf-8'),audit


def safe_result(report,mode,profile):
    classification='journey-demo' if mode=='demo' else 'custom'
    snapshot=journey_scenarios.packet(report,classification)
    snapshot['payload']['settings']['clock_basis']='ga4-receipt-utc-second' if profile=='ga4-shaped' else 'occurrence-utc'
    snapshot['integrity_sha256']=journey_scenarios.payload_hash(snapshot['payload'])
    output=[];safe=mode!='demo'
    for cohort in report['cohorts']:
        counts=[u['users'] for u in cohort['funnel']] if cohort['funnel'] else None
        gate=(not safe or (journey_scenarios.gates(counts) and journey_scenarios.gates([a-b for a,b in zip(counts,counts[1:])]))) if counts else False
        matched={}
        states={}
        for k,r in cohort['retention'].items():
            a,b=r['returned_users'],r['eligible_users']
            matched[k]=[a,b] if b and (not safe or journey_scenarios.gates([a,b,b-a])) else None
            states[k]='shown' if matched[k] is not None else 'withheld' if b else 'not-observable'
        output.append({'cohort_utc':cohort['cohort_utc'],'funnel_users':counts if gate else None,
                       'funnel_state':'available' if gate else ('small-cell-withheld' if counts else 'insufficient-follow-up'),
                       'retention':matched,'retention_state':states})
    return snapshot,output


def form(error=''):
    alert=f'<p class="error" role="alert">{escape(error)}</p>' if error else ''
    d=DEFAULTS
    labels={'start':'Acquisition start UTC','through':'Acquisition through UTC','observed':'Observed through UTC'}
    dates=''.join(f'<div><label for="{k}">{v}</label><input type="date" id="{k}" name="{k}" value="{d[k]}" required></div>' for k,v in labels.items())
    columns=''.join(f'<p><strong>{NAMES[k]}:</strong> <code>{", ".join(v)}</code></p>' for k,v in FIELDS.items())
    return journey_view.page('Data import',f'''
<header><p class="eyebrow">M02 / Engagement Analytics</p><h1>Import event data</h1>
<p>Validate the event mapping before reviewing cohorts. No provider login, tracking or uploads beyond this local app.</p>
<nav aria-label="Main workflow"><a href="/journey">Journey workspace</a> · <a href="/scenarios">Compare saved scenarios</a></nav></header>
<form action="/datasets" method="post" accept-charset="UTF-8"><h2>1. Select a schema and files</h2>{alert}
<label for="mode">Data source</label><select id="mode" name="mode"><option value="demo">Fictional GA4-shaped example</option><option value="local">My authorized CSV bundle</option></select>
<label for="profile">Authorized bundle schema</label><select id="profile" name="profile"><option value="first-party">First-party events</option><option value="ga4-shaped">GA4-shaped receipt export</option></select>
<div class="controls"><div><label for="primary_file">Open first UTF-8 CSV</label><input id="primary_file" type="file" accept=".csv,text/csv">
<label for="primary">First CSV (paste or open)</label><textarea id="primary" name="primary" rows="5" maxlength="{LIMIT}"></textarea></div>
<div><label for="secondary_file">Open optional second UTF-8 CSV</label><input id="secondary_file" type="file" accept=".csv,text/csv">
<label for="secondary">Second CSV (optional)</label><textarea id="secondary" name="secondary" rows="5" maxlength="{LIMIT}"></textarea></div></div>
<p id="datasets-status" role="status"></p>{columns}<p>Same schema and actor namespace in both files, any column order. Extra columns are rejected.
Supply stable row keys across both files and use only approved pseudonymous actor keys and coarse source codes, not names, accounts, transaction text or URLs.</p>
<h2>2. Define cohorts and outcomes</h2>
<p>{CHRONOLOGY}</p>
<div class="controls">{dates}<div><label for="group">Group by</label><select name="group" id="group"><option value="week">Monday UTC week</option><option value="day">UTC day</option></select></div>
<div><label for="follow">Funnel follow-up</label><select name="follow" id="follow"><option value="7">7 days</option><option value="1">1 day</option><option value="3">3 days</option><option value="14">14 days</option><option value="28">28 days</option></select></div></div>
<div class="controls"><div><label for="steps">Ordered funnel event names</label><input id="steps" name="steps" value="{d["steps"]}" maxlength="330" required></div>
<div><label for="return_event">Return event name</label><input id="return_event" name="return_event" value="{d["return_event"]}" maxlength="64" required></div>
<div><label for="channel_filter">Exact source code (optional)</label><input id="channel_filter" name="channel_filter" maxlength="64"></div>
<div><label for="cohort_date">Single cohort start (optional)</label><input id="cohort_date" name="cohort_date" type="date"></div></div>
<p><label><input type="checkbox" name="attest" value="approved" required> These are fictional or authorized pseudonymous event records. I reviewed the columns before use.</label></p>
<div class="buttons"><button name="output" value="preview">Preview mapping</button> <button name="output" value="html">Validate and analyze journey</button> <button name="output" value="scenario">Save bounded scenario</button></div>
<p>Input is processed only for this request and discarded after the response. Wrong schemas or incompatible columns never run the demo instead.</p>
</form><script src="/datasets.js" defer></script>''')


def anomalies(audit):
    counts=audit["counts"]
    checks=(
        ("Redelivery",counts["duplicate_delivery_rows"],"Exact duplicate deliveries collapsed."),
        ("Key conflict",counts["conflicting_record_keys"],"All otherwise valid variants of each conflicting record key were quarantined."),
        ("Malformed row",counts["wrong_column_count_rows"]+counts["invalid_or_missing_value_rows"],"Malformed rows were not admitted."),
        ("Clock tie",audit["same_user_second_multitype_groups"],"Events in the same UTC second cannot establish a strict funnel step."),
        ("Source tie",audit["same_event_source_conflict_groups"],"Same-event, same-second source conflicts do not establish attribution."),
        ("Property-date difference",counts["property_date_differs_from_utc_rows"],"Reported property calendar was not used for UTC receipt cohort assignment."),
    )
    return [(label,n,message) for label,n,message in checks if n]


def activity_context(report,mode):
    # Keep full-window counts as context, not drill-down or saved scenario metrics.
    measures=("acquisition_window_events","acquisition_window_session_starts","acquisition_window_active_users")
    values=[report[key] for key in measures[:2]]+[report['local_only'][measures[2]]]
    shown=mode=="demo" or journey_scenarios.gates(values)
    return {"totals":dict(zip(measures,values)) if shown else None,
            "state":"available" if shown else "small-cell-withheld"}



def render(audit,comparison=None,scenario=None,mode='demo',activity=None):
    e=lambda x:escape(str(x),quote=True)
    tr=lambda vals:'<tr>'+''.join(f'<td>{e(v)}</td>' for v in vals)+'</tr>'
    headers=''.join(tr((k,LEGEND[k])) for k in audit['mapped_fields'])
    health=''.join(tr((k.replace('_',' '),v)) for k,v in audit['counts'].items())
    warnings="".join(f"<li><strong>{e(label)}</strong>: {n:,}. {e(note)}</li>" for label,n,note in anomalies(audit))
    body=f'''<header><p class="eyebrow">M02 / Engagement Analytics</p><h1>{'Mapped cohort review' if comparison is not None else 'Mapping preview'}</h1>
<p>{e(audit["mapping_profile"])}. {e(audit["clock"])}. {'Original fictional fixture, not Google Analytics property data.' if mode=="demo" else 'Operator-supplied export; no Google property was contacted.'}</p>
<a href="/datasets">Return to import or save another scenario</a> · <a href="/scenarios">Compare saved scenarios</a></header>
<section><h2>Input mapping</h2><p>{audit["file_count"]} supplied files. Provenance rests on your export and stated clock.</p>
<div class="scroll" tabindex="0" aria-label="Mapped columns"><table><caption>Validated field interpretation</caption><thead><tr><th scope="col">Column</th><th scope="col">Interpretation</th></tr></thead><tbody>{headers}</tbody></table></div>
</section><section><h2>Admission and recovery</h2><div class="scroll" tabindex="0" aria-label="Admission counts"><table><caption>Input disposition</caption><thead><tr><th scope="col">Measure</th><th scope="col">Count</th></tr></thead><tbody>{health}</tbody></table></div>
<p>{audit["same_user_second_multitype_groups"]} visitor/second groups with different event types. {CHRONOLOGY if audit["clock"].startswith("GA4") else "First-party event order uses whole UTC seconds; ties do not prove sequence."}</p>
<p>Exact redeliveries collapse and repeated keys with conflicting accepted values are quarantined across both files. {audit["same_event_source_conflict_groups"]} simultaneous same-event groups with conflicting sources are labeled ambiguous rather than assigned a channel. Correct and resubmit your source; the app does not retain it.</p></section>'''
    body+=f'<section><h2>Deterministic anomaly checks</h2><p>These flags diagnose this import only; they are not changes in traffic or alerts.</p>{("<ul>"+warnings+"</ul>") if warnings else "<p>No listed anomaly rules fired. Source completeness is unknown.</p>"}</section>'
    if comparison is not None:
        actual=scenario['payload']
        windows=actual['settings']
        eligible=actual['metrics']['stage_users']
        if activity is not None:
            counts=activity["totals"]
            metrics=(
                f'<dl><dt>Accepted events in window</dt><dd>{counts["acquisition_window_events"]:,}</dd>'
                f'<dt>Session starts in window</dt><dd>{counts["acquisition_window_session_starts"]:,}</dd>'
                f'<dt>Distinct active users in window</dt><dd>{counts["acquisition_window_active_users"]:,}</dd></dl>'
                if counts is not None else '<p>Withheld · a positive activity count is below the disclosure threshold.</p>')
            body+=f'''<section><h2>Activity in the full acquisition window</h2>{metrics}
<p>An event is one accepted, unique source record. A session first starts at a visitor's first recorded event
or after at least 30 minutes of inactivity; a session already open at the window start does not start again.
An active user is one visitor with any accepted event in this window. These values cover the whole acquisition
window before source/cohort drill-down and are not funnel or retention denominators. The funnel uses follow-up
eligible first-step starters in the selected scope. The GA4-shaped profile uses receipt time, not GA4 sessions.
Activity context is not stored in saved scenarios.</p></section>'''
        scope=("Source and cohort filters applied" if windows["channel_restricted"] and windows["cohort_date"]
               else "Source filter applied" if windows["channel_restricted"]
               else "Cohort filter applied" if windows["cohort_date"] else "No source or cohort filter applied")
        body+=f'''<section><h2>Funnel and retention</h2><p>{scope}. {f' Cohort starts {e(windows["cohort_date"])} UTC.' if windows["cohort_date"] else ""}</p><p>{e(windows["acquisition_start"])} through {e(windows["acquisition_through"])} UTC, observed through {e(windows["observed_through"])} UTC.
Independent Python and SQLite counts matched. {'Funnel stage counts: '+e(eligible) if eligible else 'No publishable pooled funnel counts for this slice.'}</p>
<div class="scroll" tabindex="0" aria-label="Safe cohort results"><table><caption>UTC cohort outcome and daily returns</caption>
<thead><tr><th scope="col">Cohort UTC</th><th scope="col">Funnel stage counts</th><th scope="col">Day 1</th><th scope="col">Day 7</th></tr></thead><tbody>'''
        def fmt(row,day):
            pair=row["retention"][day]
            if pair is not None:
                return f'{pair[0]}/{pair[1]}'
            return ("Withheld · disclosure threshold" if row["retention_state"][day]=="withheld"
                    else "Not observed · insufficient follow-up")
        for r in comparison:
            body+=tr((r['cohort_utc'],r['funnel_users'] or r['funnel_state'],fmt(r,'1'),fmt(r,'7')))
        body+='</tbody></table></div><p>Operator-supplied small values and small complements are withheld; not proof of anonymity.</p></section>'
    return journey_view.page("Data import review",body)


def serve(h,length):
    needed=set(journey.DEFAULT)|{'mode','profile','primary','secondary','attest','output'}
    optional={'channel_filter','cohort_date'}
    mode='local'
    try:
        blob=h.rfile.read(length)
        require(len(blob)==length,'Incomplete form request.')
        p=parse_qs(blob.decode('ascii'),keep_blank_values=True,strict_parsing=True,max_num_fields=len(needed|optional),errors='strict')
        require(needed<=set(p)<=needed|optional and all(len(v)==1 for v in p.values()),'Use the supplied bounded data-import form.')
        fields={k:v[0] for k,v in p.items()}
        mode=fields['mode'];profile=fields['profile'];out=fields['output']
        require(mode in ('demo','local') and profile in FIELDS and out in ('preview','html','scenario') and fields['attest']=='approved',
                'Choose the source and confirm authorization before importing.')
        if mode=='demo':
            require(not (fields['primary'].strip() or fields['secondary'].strip()),'Select My authorized CSV bundle before pasting data. No fictional substitution was made.')
            with DEMO.open('rb') as f:blobs=[f.read(LIMIT+1)]
            profile='ga4-shaped'
        else:
            require(bool(fields['primary'].strip()),'Supply a first authorized CSV before analyzing.')
            blobs=[fields[k].encode() for k in ('primary','secondary') if fields[k].strip()]
        normalized,preview=map_bundle(blobs,profile)
        if out=='preview':
            h.reply(200,render(preview,mode=mode));return
        require(preview['counts']['accepted_events']>0,'No eligible mapped records. Preview or revise the export first.')
        class Input:
            def open(self,_):return io.BytesIO(normalized)
        report=journey.analyze(Input(),'Fictional GA4-shaped data' if mode=='demo' else NAMES[profile],fields)
        scenario,rows=safe_result(report,mode,profile)
        if out=='scenario':
            # Preserve compatibility with scenario comparisons. Provenance is kept in the attended preview, not saved alongside state.
            h.reply(200,json.dumps(scenario,indent=2,allow_nan=False)+'\n','application/json; charset=utf-8','M02-mapped-scenario.json')
        else:h.reply(200,render(preview,rows,scenario,mode,activity_context(report,mode)))
    except (InputError,journey.JourneyError) as err:
        h.reply(422,form(str(err)))
    except (ValueError,TypeError,UnicodeError,csv.Error):
        h.reply(422,form('Invalid mapping input or dates. Reopen the CSV and verify the documented columns.'))
    except (OSError,RuntimeError):
        h.reply(500,form('The local import could not complete. No source or result was retained.'))


SCRIPT=b"""'use strict';
const status=document.getElementById('datasets-status');
for(const role of ['primary','secondary']){
 const picker=document.getElementById(role+'_file'), text=document.getElementById(role);
 picker.addEventListener('change',async()=>{
   const f=picker.files[0];
   if(!f)return;
   document.getElementById('mode').value='local';
   text.value='';
   if(f.size>524288){status.textContent='That file exceeds the import limit.';return;}
   try{
     const v=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer());
     if(picker.files[0]!==f)return;
     text.value=v;status.textContent=role+' file is ready for validation.';
   }catch(_){if(picker.files[0]===f)status.textContent='The selected file could not be read as UTF-8.';}
 });
}
"""
