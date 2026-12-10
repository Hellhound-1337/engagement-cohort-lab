"""New independently calculable first-party fictional adverse case."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import unittest

import app
import dataset_import as d


def inputs():
    headers="record_key,visitor_key,occurred_at,source_group,event_name"
    one=[headers]
    two=[headers]
    for cohort, day in enumerate((2,9)):
        start=datetime(2026,11,day,9,tzinfo=timezone.utc)
        for i in range(40):
            user=f"fictional-actor-{cohort}-{i}"
            def event(name,age,slot):
                return f"fictional-row-{cohort}-{i}-{slot},{user},{(start+age).strftime('%Y-%m-%dT%H:%M:%SZ')},fictional-source,{name}"
            one.append(event("page_view",timedelta(0),"start"))
            if i<30: one.append(event("begin_checkout",timedelta(minutes=1),"step"))
            if i<20: one.append(event("purchase",timedelta(minutes=2),"goal"))
            if i<(20 if cohort==0 else 5):
                # The exact lower boundary belongs to day 1.
                two.append(event("page_view",timedelta(days=1),"return1"))
            elif i==39:
                # The exact upper boundary belongs to day 2, not day 1.
                two.append(event("page_view",timedelta(days=2),"return2"))
            if cohort==0 and i<10: two.append(event("page_view",timedelta(days=7),"return7"))
            if i==39 and cohort==1: two.append(event("begin_checkout",timedelta(0),"tie"))
    two.append(one[1])
    two.extend(("fiction-key,fiction-orphan,2026-11-02T10:00:00Z,fictional-source,page_view",
                "fiction-key,fiction-orphan,2026-11-02T11:00:00Z,fictional-source,page_view",
                "fabricated-short-row"))
    return tuple(("\n".join(rows)+"\n").encode() for rows in (one,two))


SETTINGS={**d.DEFAULTS,"start":"2026-11-02","through":"2026-11-09","observed":"2026-11-11","group":"day","follow":"1"}


class FinalMapping(unittest.TestCase):
    def test_boundary_retention_anomalies_and_authorized_bundle_failure_states(self):
        blob,a=d.map_bundle(inputs(),"first-party")
        self.assertEqual([(name,n) for name,n,_ in d.anomalies(a)],[
            ("Redelivery",1),("Key conflict",1),("Malformed row",1),("Clock tie",1)])
        self.assertEqual(a["counts"]["conflicting_record_rows"],2)
        r=app.journey.analyze(app.MemoryCSV(blob),"Separate fiction",SETTINGS)
        scenario,c=d.safe_result(r,"local","first-party")
        cohort1,cohort2=[row for row in c if row["cohort_utc"] in ("2026-11-02","2026-11-09")]
        self.assertEqual(r["sql_reconciliation"],"matched")
        self.assertEqual([row["funnel_users"] for row in (cohort1,cohort2)],[[40,30,20],[40,30,20]])
        self.assertEqual(Fraction(*cohort1["retention"]["1"]),Fraction(1,2))
        self.assertEqual(Fraction(*cohort1["retention"]["7"]),Fraction(1,4))
        self.assertIsNone(cohort2["retention"]["1"])
        self.assertEqual(cohort2["retention_state"]["1"],"withheld")
        self.assertIsNone(cohort2["retention"]["7"])
        self.assertEqual(cohort2["retention_state"]["7"],"not-observable")
        html=d.render(a,c,scenario,"local")
        self.assertIn("Deterministic anomaly checks",html)
        self.assertNotIn("fictional-actor-",html)
        self.assertNotIn("fictional-source",html)

    def test_mapped_activity_respects_windows_and_not_cohort_filter(self):
        from collections import defaultdict
        from csv import DictReader
        from io import StringIO
        from datetime import datetime
        import journey
        b,_=d.map_bundle(inputs(),"first-party")
        stamps=defaultdict(list)
        for row in DictReader(StringIO(b.decode())):
            stamps[row["visitor_id"]].append(datetime.fromisoformat(row["occurred_at"]))
        lo=datetime.fromisoformat("2026-11-02T00:00:00+00:00")
        stop=datetime.fromisoformat("2026-11-10T00:00:00+00:00")
        events=sessions=active=0
        for times in stamps.values():
            ordered=sorted(times)
            active+=any(lo<=t<stop for t in ordered)
            for i,ts in enumerate(ordered):
                if lo<=ts<stop:
                    events+=1
                    if i==0 or ts-ordered[i-1]>=timedelta(minutes=30):sessions+=1
        self.assertEqual((events,sessions,active),(212,111,80))
        report=app.journey.analyze(app.MemoryCSV(b),"Fiction",dict(SETTINGS,cohort_date="2026-11-02"))
        context=d.activity_context(report,"local")
        self.assertEqual(list(context["totals"].values()),[events,sessions,active])
        self.assertEqual([r["users"] for r in report["funnel"]],[40,30,20])
        self.assertNotIn("acquisition_window_active_users",journey.aggregate(report))
        small={**report,"local_only":{**report["local_only"],"acquisition_window_active_users":9}}
        self.assertEqual(d.activity_context(small,"local"),{"totals":None,"state":"small-cell-withheld"})
