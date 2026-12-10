from fractions import Fraction
import unittest

import purchase_view as p


def month(cohort, horizon, state, n=None, returned=None):
    return dict(cohort=f"2032-{cohort:02}",horizon=horizon,target=f"2032-{cohort+horizon:02}",state=state,
                eligible=n,returned=returned)


class MatchedCohortTests(unittest.TestCase):
    def test_fictional_shared_denominator_and_whole_row_withholding(self):
        result=p.matched({"source":"fictional","cells":[
            month(2,1,"published",53,13),month(1,3,"published",37,13),month(1,2,"published",37,19),
            month(2,2,"suppressed"),month(1,1,"published",37,11),month(2,3,"incomplete")
        ]})
        a,b=result["cohorts"]
        self.assertEqual(a["shared_eligible"],37)
        self.assertEqual([Fraction(c["returned"],a["shared_eligible"]) for c in a["horizons"]],
                         [Fraction(11,37),Fraction(19,37),Fraction(13,37)])
        self.assertGreater(sum(c["returned"] for c in a["horizons"]),a["shared_eligible"])
        self.assertTrue(all(c["returned"] is None for c in b["horizons"]))
        self.assertIsNone(b["shared_eligible"])
        self.assertEqual([c["state"] for c in b["horizons"]],["published","suppressed","incomplete"])
        self.assertNotIn("53","".join(p.matched_rows(result)))
        self.assertIn("Do not add returns",result["interpretation"])

    def test_denominator_drift_duplicate_and_missing_fail_closed(self):
        cells=[month(1,1,"published",37,11),month(1,2,"published",37,19),month(1,3,"published",38,13)]
        for rows in (cells,cells[:2],cells+[cells[-1]]):
            with self.subTest(rows=rows),self.assertRaises(p.Unavailable):
                p.matched({"source":"fictional","cells":rows})

    def test_reviewed_actual_aggregate_matrix(self):
        report=p.matched(p.dataset())
        self.assertEqual(sum(c["shared_eligible"] is not None for c in report["cohorts"]),8)
        january=report["cohorts"][0]
        self.assertEqual(january["shared_eligible"],417)
        self.assertEqual([c["returned"] for c in january["horizons"]],[92,111,96])
        self.assertTrue(all(c["shared_eligible"] is None for c in report["cohorts"][8:]))
