import http.client
import json
from threading import Thread
import unittest
from urllib.parse import urlencode

import app
import journey
import m02

HEADER = b"event_id,visitor_id,occurred_at,channel,event\n"


class JourneyTests(unittest.TestCase):
    def analyze(self, raw=None, **opts):
        path = app.JOURNEY_DEMO if raw is None else app.MemoryCSV(HEADER + raw)
        return journey.analyze(path, "test", {**journey.DEFAULT, **opts})

    def test_fresh_campaign_hand_calculated(self):
        r = self.analyze()
        self.assertEqual([x["users"] for x in r["funnel"]], [6,4,3])
        a,b = r["cohorts"]
        self.assertEqual(([x["users"] for x in a["funnel"]], [x["users"] for x in b["funnel"]]), ([3,2,1],[3,2,2]))
        self.assertEqual((a["retention"]["1"]["returned_users"],b["retention"]["1"]["returned_users"]), (2,1))
        self.assertEqual(b["retention"]["14"], {"eligible_users":0,"returned_users":0,"rate":None})
        self.assertEqual(r["acquisition_window_session_starts"],13)
        self.assertEqual(r["sql_reconciliation"], "matched")
        self.assertEqual([(r["quality"][key]) for key in ("input_rows","accepted_events","missing_field_rows",
                          "duplicate_rows","conflicting_rows","after_cutoff_rows","users_with_pre_window_anchor")],
                         [30,25,1,1,2,1,1])

    def test_rolling_followup_observation_denominator(self):
        r = self.analyze(observed="2026-11-16")
        self.assertEqual(len(r["cohorts"]),2)
        self.assertEqual(r["cohorts"][1]["funnel"][0]["users"],1)
        self.assertEqual(r["cohorts"][1]["retention"]["7"]["eligible_users"],0)
        self.assertEqual(r["quality"]["excluded_partial_or_immature_users"], 2)

    def test_partial_week_never_zero_filled(self):
        r = self.analyze(start="2026-11-03")
        self.assertIsNone(r["cohorts"][0]["funnel"])
        self.assertTrue(all(x["rate"] is None for x in r["cohorts"][0]["retention"].values()))

    def test_distinct_custom_events_four_stages(self):
        data = (b"e1,p,2026-11-02T00:00:00Z,label,entry\n"
                b"e2,p,2026-11-02T00:15:00Z,label,Interest\n"
                b"e3,p,2026-11-02T00:30:00Z,label,cart\n"
                b"e4,p,2026-11-03T00:00:00Z,label,sale\n"
                b"e5,p,2026-11-03T23:59:59Z,label,again\n"
                b"e6,x,2026-11-02T00:00:00Z,label,entry\n"
                b"e7,x,2026-11-02T00:00:00Z,label,Interest\n")
        r = self.analyze(data,steps="entry,Interest,cart,sale",return_event="again",group="day",follow="1")
        self.assertEqual([x["users"] for x in r["funnel"]],[2,1,1,1])
        self.assertEqual(r["cohorts"][0]["retention"]["1"]["returned_users"],1)
        self.assertEqual(r["acquisition_window_session_starts"], 4)
        old,_,_ = m02.read_events(app.MemoryCSV(HEADER+data))
        self.assertEqual(old, [])

    def test_missing_later_step_vs_no_observable_cohort(self):
        r = self.analyze(steps="visit,never-recorded")
        self.assertEqual(r["funnel"][1]["users"], 0)
        self.assertEqual(r["local_only"]["missing_step_count"],1)
        with self.assertRaises(journey.JourneyError):
            self.analyze(steps="never-recorded,trial")

    def test_invalid_ranges_or_steps_rejected(self):
        for kw in ({"through":"2026-11-01"},{"observed":"2026-11-01"},{"through":"2026-02-30"},
                   {"steps":"view,view"},{"steps":"view,foo/bar"},{"group":"month"}):
            with self.subTest(kw=kw), self.assertRaises(journey.JourneyError):
                self.analyze(**kw)

    def test_export_omits_channels_names_and_ids(self):
        payload = journey.aggregate(self.analyze())
        for secret in ("fiction_01","email","visit","purchase","e001","local_only","sha256"):
            self.assertNotIn(secret, payload)
        self.assertEqual(json.loads(payload)["funnel"][-1]["step"],3)


class JourneyHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = app.server(0)
        cls.worker = Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join(3)

    def exchange(self, path, form=None, **headers):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        if form is None:
            con.request("GET",path,headers=headers)
        else:
            con.request("POST",path,urlencode(form),{"Content-Type":"application/x-www-form-urlencoded",**headers})
        reply=con.getresponse()
        body=reply.read().decode()
        result=reply.status, dict(reply.getheaders()), body
        con.close()
        return result

    def test_home_to_import_results_and_export(self):
        self.assertIn('href="/journey"',self.exchange("/")[2])
        self.assertIn("Fresh fictional campaign",self.exchange("/journey")[2])
        choices = {**journey.DEFAULT,"mode":"custom","events":app.JOURNEY_DEMO.read_text(),"output":"html"}
        status,headers,body = self.exchange("/journey", choices)
        self.assertEqual(status,200)
        self.assertIn("accepted event dates",body)
        self.assertIn("script-src 'self'",headers["Content-Security-Policy"])
        self.assertIn("Who comes back",body)
        self.assertNotIn("fiction_01",body)
        status,headers,body = self.exchange("/journey", {**choices,"output":"json"})
        self.assertEqual(status,200)
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertIn("attachment",headers["Content-Disposition"])
        self.assertEqual(json.loads(body)["funnel"][-1]["users"],3)

    def test_journey_text_equivalent_and_keyboard_targets(self):
        source=self.exchange("/journey")[2]
        self.assertIn('href="#journey-data"',source)
        self.assertIn('id="journey-data" tabindex="-1"',source)
        choices={**journey.DEFAULT,"mode":"journey-demo","events":"","output":"html"}
        status,_,report=self.exchange("/journey",choices)
        self.assertEqual(status,200)
        self.assertIn('id="funnel-summary" tabindex="-1" autofocus',report)
        self.assertIn('href="#funnel-counts"',report)
        self.assertIn('id="funnel-counts" class="scroll" role="region" tabindex="0" aria-label="Funnel stage counts and rates"',report)
        self.assertIn('<ul class="chart" aria-hidden="true">',report)
        self.assertIn('<caption>Funnel stage counts and rates</caption>',report)
        self.assertIn('<th scope="col">Of prior stage</th>',report)
        self.assertIn('<th scope="row">',report)
        status,_,error=self.exchange("/journey",{**choices,"mode":"custom","events":"not-a-journal"})
        self.assertEqual(status,422)
        self.assertIn('role="alert" tabindex="-1" autofocus',error)

    def test_import_bad_and_cross_site(self):
        form={**journey.DEFAULT,"mode":"custom","events":"personal-token-123","output":"html"}
        status,_,body = self.exchange("/journey",form)
        self.assertEqual(status,422)
        self.assertNotIn("personal-token-123",body)
        self.assertEqual(self.exchange("/journey",form,Origin="https://elsewhere.invalid")[0],403)
        form["events"]="z"*(app.CSV_LIMIT+1)
        self.assertEqual(self.exchange("/journey",form)[0],413)


if __name__ == "__main__":
    unittest.main()
