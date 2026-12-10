"""Live local form and CLI plus independently enumerated fictional outcomes."""
import csv
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
HEADER = "event_id,visitor_id,occurred_at,channel,event"
START, END = "2026-02-09T00:00:00Z", "2026-02-23T00:00:00Z"
DATA = HEADER + "\n" + """i01,old-visitor,2026-02-08T12:00:00Z,fiction-email,view
i02,old-visitor,2026-02-10T10:00:00Z,fiction-recent,view
i03,old-visitor,2026-02-11T10:00:00Z,fiction-recent,engage
i04,old-visitor,2026-02-12T10:00:00Z,fiction-recent,convert
i05,d-visitor,2026-02-09T00:00:00Z,fiction-email,view
i06,d-visitor,2026-02-11T10:00:00Z,fiction-recent,engage
i07,d-visitor,2026-02-16T00:00:00Z,fiction-recent,convert
i08,e-visitor,2026-02-12T10:00:00Z,fiction-social,view
i09,e-visitor,2026-02-15T12:00:00Z,fiction-social,engage
i10,f-visitor,2026-02-14T10:00:00Z,fiction-social,view
i10,f-visitor,2026-02-14T10:00:00Z,fiction-social,view
i11,f-visitor,2026-02-15T10:00:00Z,fiction-recent,engage
i12,f-visitor,2026-02-17T10:00:00Z,fiction-recent,convert
i13,g-visitor,2026-02-16T00:00:00Z,fiction-email,view
i14,g-visitor,2026-02-17T10:00:00Z,fiction-recent,engage
i15,g-visitor,2026-02-23T00:00:00Z,fiction-recent,convert
i16,h-visitor,2026-02-22T12:00:00Z,fiction-email,view
i17,k-visitor,2026-02-23T00:00:00Z,fiction-social,view
i18,m-visitor,2026-02-23T00:00:01Z,fiction-social,view
invalid,too-short
"""


class PeriodExplore(unittest.TestCase):
    def checks(self, result):
        self.assertEqual(result["period"]["excluded_pre_start_first_views"], 1)
        self.assertEqual(result["quality_counts"]["duplicate_rows"], 1)
        self.assertEqual(result["quality_counts"]["malformed_rows"], 1)
        self.assertEqual(result["quality_counts"]["after_cutoff_rows"], 1)
        expected = {
            "overall": (4,3,1), "2026-02-09":(1,1,0), "2026-02-12":(1,0,0),
            "2026-02-14":(1,1,1), "2026-02-16":(1,1,0),
            "2026-02-22":(1,None,None), "2026-02-23":(1,None,None)}
        self.assertEqual({r["group"]:(r["viewed"],r["engaged"],r["converted"]) for r in result["rows"]}, expected)
        self.assertEqual(result["period"]["cohort_states"]["2026-02-22"], "incomplete-follow-up")
        self.assertEqual(result["period"]["cohort_states"]["2026-02-23"], "partial-acquisition-range")
        self.assertTrue(all(row["dimension"] in ("all","cohort") for row in result["rows"]))

    def test_actual_cli_daily_and_weekly_operator_choices(self):
        with tempfile.TemporaryDirectory() as td:
            q = Path(td)/"authored-fixture.csv"
            q.write_text(DATA)
            def run(*args):
                return subprocess.run([sys.executable,"-B","explore_m02.py","--input",str(q),
                    "--start",START,"--end",END,*args],cwd=ROOT,capture_output=True,text=True,check=True)
            daily=run("--group","day","--follow-up-days","3").stdout
            self.checks(json.loads(daily))
            for row in csv.reader(io.StringIO(DATA)):
                if len(row)==5 and row[1]!="visitor_id":
                    self.assertNotIn(row[1],daily)
                    self.assertNotIn(row[3],daily)
            weekly=json.loads(run("--group","week","--follow-up-days","7").stdout)
            self.assertEqual([(x["group"],x["viewed"],x["engaged"],x["converted"]) for x in weekly["rows"]],
                [("overall",3,3,2),("2026-02-09",3,3,2),("2026-02-16",2,None,None),("2026-02-23",1,None,None)])

    def test_actual_loopback_controls_and_recovery(self):
        with subprocess.Popen([sys.executable,"-B","app.py","--port","0"],cwd=ROOT,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as p:
            try:
                m=re.search(r"127\.0\.0\.1:(\d+)",p.stdout.readline())
                self.assertIsNotNone(m)
                port=int(m.group(1))
                def req(path,data=None):
                    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
                    try:
                        if data is None:conn.request("GET",path)
                        else:conn.request("POST",path,urlencode(data),{"Content-Type":"application/x-www-form-urlencoded",
                            "Origin":f"http://127.0.0.1:{port}"})
                        x=conn.getresponse()
                        return x.status,dict(x.getheaders()),x.read().decode()
                    finally: conn.close()
                status,_,landing=req("/explore")
                self.assertEqual(status,200)
                for label in ("start","end","group","follow","events"):
                    self.assertIn(f'for="{label}"',landing)
                opts=dict(mode="custom",start=START,end=END,group="day",follow="3",events=DATA,output="json")
                bad=req("/explore",{**opts,"end":"2026-02-08T00:00:00Z"})
                self.assertEqual(bad[0],422)
                self.assertIn("End must be after Start",bad[2])
                self.assertNotIn("Content-Disposition",bad[1])
                self.assertNotIn("old-visitor",bad[2])
                response=req("/explore",opts)
                self.assertEqual(response[0],200)
                self.assertEqual(response[1]["Content-Disposition"],'attachment; filename="M02-period-aggregates.json"')
                self.assertEqual(response[1]["Cache-Control"],"no-store")
                self.assertNotIn("fiction-email",response[2])
                self.checks(json.loads(response[2]))
                report=req("/explore",{**opts,"output":"html"})
                self.assertEqual(report[0],200)
                self.assertIn('href="#cohort-2026-02-22"',report[2])
                self.assertIn("Partial acquisition range",report[2])
                self.assertIn("Incomplete follow-up",report[2])
                self.assertIn("fiction-email",report[2])
                self.assertNotIn("old-visitor",report[2])
            finally:
                p.terminate()
                p.wait(timeout=5)
