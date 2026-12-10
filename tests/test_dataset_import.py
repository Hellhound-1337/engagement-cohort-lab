from contextlib import closing
from datetime import datetime,timezone,timedelta
import http.client
import json
from threading import Thread
import unittest
from urllib.parse import urlencode

import app
import dataset_import as d
import journey_scenarios as j


class MapperTest(unittest.TestCase):
    def test_new_fictional_ga4_shaped_data_matches_independent_counts(self):
        normalized,a=d.map_bundle([d.DEMO.read_bytes()],'ga4-shaped')
        self.assertEqual(a['counts']['input_rows'],64)
        self.assertEqual(a['counts']['accepted_events'],60)
        self.assertEqual([a['counts'][k] for k in ('duplicate_delivery_rows','conflicting_record_rows','invalid_or_missing_value_rows')],[1,2,1])
        self.assertNotIn(b'new-fiction-',normalized)
        self.assertNotIn(b'fixture-event-',normalized)
        report=app.journey.analyze(app.MemoryCSV(normalized),'fictional',d.DEFAULTS)
        s,cohorts=d.safe_result(report,'demo','ga4-shaped')
        self.assertEqual(s['payload']['metrics']['stage_users'],[24,16,8])
        self.assertEqual([x['funnel_users'] for x in cohorts],[[12,8,3],[12,8,5]])
        self.assertEqual(report['sql_reconciliation'],'matched')

    def test_cross_file_conflicts_reordering_and_ambiguous_source(self):
        one=b'record_key,visitor_key,occurred_at,source_group,event_name\nr1,p,2026-11-02T09:00:00Z,organic,page_view\nr2,p,2026-11-02T09:00:00Z,email,page_view\n'
        other=b'event_name,record_key,source_group,visitor_key,occurred_at\npage_view,r1,organic,p,2026-11-02T09:00:00Z\npage_view,r2,email,z,2026-11-02T09:00:00Z\npage_view,r3,other,p,2026-11-02T09:00:00Z\n'
        n,a=d.map_bundle([one,other],'first-party')
        self.assertEqual([a['counts'][k] for k in ('input_rows','accepted_events','duplicate_delivery_rows','conflicting_record_rows')],[5,2,1,2])
        self.assertEqual(a['same_event_source_conflict_groups'],1)
        self.assertEqual(n.count(b'ambiguous-source'),2)
        self.assertNotIn(b',organic,',n)

    def test_wrong_header_is_hard_reject_and_property_date_not_used_as_utc(self):
        with self.assertRaises(d.InputError):
            d.map_bundle([b'record_key,email\nr1,shouldnotappear\n'],'first-party')
        extra=d.DEMO.read_bytes().splitlines()[:2]
        row=extra[1].replace(b'20261102',b'20261101')
        n,a=d.map_bundle([b'\n'.join([extra[0],row])+b'\n'],'ga4-shaped')
        self.assertEqual(a['counts']['property_date_differs_from_utc_rows'],1)
        self.assertIn(b'2026-11-02T',n)

    def test_receipt_and_occurrence_scenarios_cannot_silently_compare(self):
        m,_=d.map_bundle([d.DEMO.read_bytes()],'ga4-shaped')
        report=app.journey.analyze(app.MemoryCSV(m),'fixture',d.DEFAULTS)
        incoming,_=d.safe_result(report,'demo','ga4-shaped')
        old=j.packet(report,'journey-demo')
        with self.assertRaisesRegex(ValueError,'different populations'):
            j.compare(j.load(json.dumps(old)),j.load(json.dumps(incoming)))

    def test_actual_http_bundle_run_preview_and_private_thresholds(self):
        server=app.server(0);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            def request(path,fields=None):
                with closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as c:
                    headers={'Content-Type':'application/x-www-form-urlencoded','Origin':f'http://127.0.0.1:{server.server_port}'}
                    c.request('POST' if fields is not None else 'GET',path,urlencode(fields) if fields is not None else None,headers)
                    r=c.getresponse();return r.status,dict(r.getheaders()),r.read().decode()
            self.assertIn('href="/datasets"',request('/')[2])
            bundle=d.DEMO.read_text()
            form=dict(d.DEFAULTS,mode='local',profile='ga4-shaped',primary=bundle,secondary='',attest='approved',output='preview')
            status,h,b=request('/datasets',form)
            self.assertEqual(status,200)
            self.assertEqual(h['Cache-Control'],'no-store')
            self.assertIn('Input disposition',b)
            self.assertNotIn('new-fiction-',b)
            status,_,b=request('/datasets',dict(form,output='html'))
            self.assertEqual(status,200)
            self.assertIn('small-cell-withheld',b)
            self.assertNotIn('[12, 8, 5]',b)
            status,h,r=request('/datasets',dict(form,output='scenario'))
            self.assertEqual(status,200)
            self.assertEqual(h['Content-Disposition'],'attachment; filename="M02-mapped-scenario.json"')
            self.assertEqual(j.load(r)['settings']['clock_basis'],'ga4-receipt-utc-second')
            status,_,b=request('/datasets',dict(form,mode='demo',primary='private-marker-long'))
            self.assertEqual(status,422)
            self.assertNotIn('private-marker-long',b)
            status,_,b=request('/datasets',dict(form,output='html',primary='wrong,private-marker-long\n'))
            self.assertEqual(status,422);self.assertNotIn('private-marker-long',b)
            # User-supplied synthetic first-party CSV with cohorts large enough to expose exact aggregates.
            base=datetime(2026,11,2,9,tzinfo=timezone.utc)
            data=['record_key,visitor_key,occurred_at,source_group,event_name']
            for u in range(40):
                for k,name in enumerate(['page_view']+(['begin_checkout'] if u<30 else [])+(['purchase'] if u<20 else [])):
                    t=(base+timedelta(minutes=k)).strftime('%Y-%m-%dT%H:%M:%SZ')
                    data.append(f'ev-{u}-{k},new-test-{u},{t},coarse,{name}')
            status,_,b=request('/datasets',dict(form,profile='first-party',output='html',primary='\n'.join(data)))
            self.assertEqual(status,200)
            self.assertIn('[40, 30, 20]',b)
            self.assertNotIn('new-test-',b)
        finally:
            server.shutdown();server.server_close();thread.join(4)
