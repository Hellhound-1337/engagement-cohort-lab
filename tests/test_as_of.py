from pathlib import Path
import tempfile
import unittest
import m02

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = """event_id,visitor_id,occurred_at,channel,event
a1,a,2026-11-15T23:00:00Z,email,view
a2,a,2026-11-22T22:00:00Z,organic,engage
a3,a,2026-11-22T23:00:00Z,organic,convert
a3,b,2026-11-24T00:00:00Z,organic,view
i1,i,2026-11-16T12:00:00Z,search,view
i2,i,2026-11-17T12:00:00Z,search,engage
i3,i,2026-11-18T12:00:00Z,search,convert
f1,f,2026-11-23T00:00:00Z,later,view
"""

class AsOfTest(unittest.TestCase):
    def setUp(self):
        p=tempfile.TemporaryDirectory()
        self.addCleanup(p.cleanup)
        self.path=Path(p.name)/"case.csv"
        self.path.write_text(FIXTURE)

    def report(self, cutoff):
        return m02.analyze(self.path,"synthetic",cutoff)[0]

    def select(self, result, dimension,group):
        return next(g for g in result["groups"] if g["dimension"]==dimension and g["group"]==group)

    def test_window_end_and_maturity(self):
        x=self.report("2026-11-23T00:00:00Z")
        cohort=self.select(x,"cohort","2026-11-09")
        self.assertEqual(cohort["follow_up_status"],"complete")
        self.assertEqual(cohort["complete_at_utc"],x["as_of_utc"])
        self.assertEqual((cohort["viewed"],cohort["engaged"],cohort["converted"]),(1,1,1))
        self.assertEqual(self.select(x,"all","All channels")["converted"],1)
        # A future conflicting variant has not corrupted the historical snapshot.
        self.assertEqual(x["quality"]["after_cutoff_rows"],1)
        self.assertEqual(x["quality"]["conflicting_ids"],0)

    def test_immature_metrics_withheld_and_boundaries(self):
        x=self.report("2026-11-23T00:00:00Z")
        immature=self.select(x,"cohort","2026-11-16")
        self.assertEqual(immature["viewed"],1)
        self.assertEqual(immature["follow_up_status"],"incomplete")
        self.assertTrue(all(immature[k] is None for k in ("engaged","converted","engaged_per_view","converted_per_view","converted_per_engaged")))
        # At exactly the cutoff, the new week's view is included.
        self.assertEqual(self.select(x,"cohort","2026-11-23")["viewed"],1)
        self.assertEqual([g["group"] for g in x["groups"] if g["dimension"]=="channel"],["email"])
        y=self.report("2026-11-22T23:59:59Z")
        self.assertEqual(self.select(y,"all","All channels")["viewed"],0)
        self.assertIsNone(self.select(y,"all","All channels")["converted_per_view"])

    def test_no_opt_in_uses_original_export(self):
        x=m02.analyze(ROOT/"fixtures/events.csv","synthetic fixture")[0]
        import json
        self.assertEqual(x,json.loads((ROOT/"evidence/report.json").read_text()))

    def test_accessible_labels_and_synthetic_cli(self):
        x=self.report("2026-11-23T00:00:00Z")
        text=m02.render(x)
        for label in ("<caption>","scope='col'","scope='row'","Not shown","Incomplete","Observation cutoff"):
            self.assertIn(label,text)
        result=m02.main(["--input",str(self.path),"--synthetic","--as-of","2026-11-23T00:00:00Z","--output",str(self.path.parent/"out")])
        self.assertEqual(result,0)
        self.assertIn("synthetic (operator-labeled CSV)",(self.path.parent/"out"/"report.json").read_text())

    def test_invalid_cutoffs(self):
        for x in ("2026-11-23","2026-11-23T00:00:00+00:00","2026-11-40T00:00:00Z"):
            with self.subTest(x=x), self.assertRaises(ValueError):
                self.report(x)

if __name__=="__main__":
    unittest.main()
