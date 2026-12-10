"""A deliberately narrower M02 aggregate export. No input CSV rows or channel strings."""
import csv
import io
import json
import re
from datetime import date

COHORT=re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\Z',re.ASCII)
STAMP=re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z',re.ASCII)
QUALITY=('input_rows','malformed_rows','missing_field_rows','invalid_value_rows','duplicate_rows',
         'conflicting_rows','conflicting_ids','accepted_events','after_cutoff_rows','visitors_without_view')
NUMBERS=('viewed','engaged','converted','engaged_per_view','converted_per_view','converted_per_engaged')
SCOPE='Overall and weekly cohort aggregates only; custom channel labels and source fingerprint omitted.'
IDENTITY_NOTE='Aggregate counts can still be sensitive for small cohorts; share only with authorized recipients.'

def safe_export(report):
    rows=[]
    for original in report['groups']:
        dim=original['dimension']
        if dim not in ('all','cohort'):
            continue
        group='overall'
        if dim=='cohort':
            label=original['group']
            if type(label) is not str or not COHORT.fullmatch(label):
                raise ValueError('unexpected cohort key in aggregate report')
            group=date.fromisoformat(label).isoformat()
        row={'dimension':dim,'group':group}
        for key in NUMBERS:
            v=original[key]
            if v is not None and type(v) not in (int,float):
                raise ValueError('unexpected aggregate metric type')
            row[key]=v
        state=original.get('follow_up_status')
        if state is not None:
            if state not in ('complete','incomplete','complete-cohorts-only'):
                raise ValueError('unexpected cohort follow-up state')
            row['follow_up_status']=state
        complete=original.get('complete_at_utc')
        if complete is not None:
            if type(complete) is not str or not STAMP.fullmatch(complete):
                raise ValueError('unexpected completion timestamp')
            row['complete_at_utc']=complete
        rows.append(row)
    quality={}
    for key in QUALITY:
        if key in report['quality']:
            val=report['quality'][key]
            if type(val) is not int or val<0:raise ValueError('unexpected quality count')
            quality[key]=val
    cutoff=report.get('as_of_utc')
    if cutoff is not None and (type(cutoff) is not str or not STAMP.fullmatch(cutoff)):
        raise ValueError('unexpected observation cutoff')
    mode={'synthetic fixture':'synthetic-fixture',
          'local user-supplied CSV (authorization assumed)':'local-csv'}.get(report.get('source_mode'),'unspecified')
    return {'format':'m02-aggregate-v1','privacy_scope':SCOPE,'sharing_note':IDENTITY_NOTE,
            'data_class':mode,'as_of_utc':cutoff,'cutoff_inclusive':True if cutoff else None,
            'aggregate_scope':'complete weekly cohorts only' if cutoff else 'all accepted observation windows',
            'rows':rows,'quality_counts':quality}

def attachment(report,fmt):
    r=safe_export(report)
    if fmt=='json':
        return (json.dumps(r,indent=2,allow_nan=False,ensure_ascii=True)+'\n',
                'application/json; charset=utf-8','M02-aggregates.json')
    if fmt!='csv':raise ValueError('unknown aggregate export format')
    sio=io.StringIO(newline='')
    fields=('format','data_class','as_of_utc','cutoff_inclusive','aggregate_scope','dimension','group',
            'follow_up_status','complete_at_utc',*NUMBERS)
    w=csv.DictWriter(sio,fieldnames=fields,lineterminator='\r\n')
    w.writeheader()
    meta={k:r[k] for k in fields[:5]}
    for row in r['rows']:
        w.writerow({**meta,**row})
    return sio.getvalue(),'text/csv; charset=utf-8','M02-aggregates.csv'
