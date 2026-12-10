from contextlib import closing
import http.client
import json
from threading import Thread
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

import app
import journey
import journey_scenarios as s


class ScenarioTest(unittest.TestCase):
    def outcome(self,**kw):
        return journey.analyze(app.JOURNEY_DEMO,"test",{**journey.DEFAULT,**kw})

    def test_drilldown_respects_first_acquisition_channel_and_cohort(self):
        whole=self.outcome()
        filtered=self.outcome(channel_filter='SEARCH',cohort_date='2026-11-09')
        self.assertEqual([x['users'] for x in whole['funnel']],[6,4,3])
        self.assertEqual([x['users'] for x in filtered['funnel']],[1,1,1])
        self.assertEqual([x['cohort_utc'] for x in filtered['cohorts']],['2026-11-09'])
        self.assertEqual(filtered['quality']['acquisition_anchors_outside_drilldown'],5)
        self.assertEqual(filtered['sql_reconciliation'],'matched')
        r=self.outcome(channel_filter='missing-channel')
        self.assertIsNone(r['funnel'])
        with self.assertRaises(journey.JourneyError):
            self.outcome(cohort_date='2026-11-10')

    def test_snapshot_clean_for_user_input_and_small_cells(self):
        private=self.outcome(channel_filter='search')
        x=s.packet(private,'custom')
        raw=json.dumps(x)
        for unwanted in ('"search"','"purchase"','"visit"','fiction_01','e001','source_sha256'):
            self.assertNotIn(unwanted,raw)
        p=s.load(raw)
        self.assertEqual(p['metrics']['state'],'small-cell-withheld')
        self.assertIsNone(p['metrics']['stage_users'])
        self.assertTrue(all(v is None for v in p['metrics']['retention'].values()))
        p['metrics']['stage_users']=[2,1,1];p['metrics']['state']='available'
        with self.assertRaisesRegex(ValueError,'small-cell'):
            s.load(json.dumps({'payload':p,'integrity_sha256':s.payload_hash(p)}))

    def test_comparison_honest_denominators_and_tamper(self):
        a=s.packet(self.outcome(),'journey-demo')
        b=s.packet(self.outcome(channel_filter='search',cohort_date='2026-11-09'),'journey-demo')
        c=s.compare(s.load(json.dumps(a)),s.load(json.dumps(b)))
        self.assertEqual(c['stage_changes'][-1]['change_percentage_points'],50)
        self.assertEqual(c['stage_changes'][-1]['change_users'],-2)
        self.assertNotIn('"search"',json.dumps(c))
        a['payload']['metrics']['stage_users'][0]+=1
        with self.assertRaisesRegex(ValueError,'integrity'):
            s.load(json.dumps(a))

    def test_scope_mismatch_is_not_silently_compared(self):
        a=s.packet(self.outcome(),'journey-demo')['payload']
        b=s.packet(self.outcome(follow='3'),'journey-demo')['payload']
        with self.assertRaisesRegex(ValueError,'follow-up'):
            s.compare(a,b)
        b=s.packet(self.outcome(),'custom')['payload']
        with self.assertRaisesRegex(ValueError,'same class'):
            s.compare(a,b)

    def test_actual_loopback_new_attachments_rejection_and_changed_input(self):
        server=app.server(0);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            def submit(path,fields):
                with closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as c:
                    c.request('POST',path,urlencode(fields),
                              {'Origin':f'http://127.0.0.1:{server.server_port}',
                               'Content-Type':'application/x-www-form-urlencoded'})
                    r=c.getresponse();return r.status,dict(r.getheaders()),r.read().decode()
            fields=dict(journey.DEFAULT,mode='journey-demo',events='',output='scenario')
            status,h,a=submit('/journey',fields)
            self.assertEqual(status,200)
            self.assertEqual(h['Content-Disposition'],'attachment; filename="M02-journey-scenario.json"')
            self.assertEqual(h['Cache-Control'],'no-store')
            status,_,b=submit('/journey',dict(fields,channel_filter='search',cohort_date='2026-11-09'))
            self.assertEqual(status,200)
            x=dict(baseline=a,challenger=b,compatible='yes',output='json')
            status,h,report=submit('/scenarios',x)
            self.assertEqual(status,200);self.assertIn('comparison.json',h['Content-Disposition'])
            self.assertEqual(json.loads(report)['stage_changes'][-1]['change_users'],-2)
            status,_,bad=submit('/scenarios',dict(x,challenger='reject-not-echo-123'))
            self.assertEqual(status,422);self.assertNotIn('reject-not-echo-123',bad)
            status,_,changed=submit('/journey',dict(fields,channel_filter='referral',cohort_date='2026-11-09'))
            self.assertEqual(status,200)
            self.assertEqual(json.loads(changed)['payload']['metrics']['stage_users'],[2,1,1])
            self.assertNotEqual(json.loads(changed)['integrity_sha256'],json.loads(b)['integrity_sha256'])
            self.assertEqual(json.loads(b)['payload']['metrics']['stage_users'],[1,1,1])
            status,_,wrong_mode=submit('/journey',dict(fields,events='private-clipboard-canary'))
            self.assertEqual(status,422);self.assertIn('fictional example was not run',wrong_mode)
            self.assertNotIn('private-clipboard-canary',wrong_mode)
        finally:
            server.shutdown();server.server_close();thread.join(4)
