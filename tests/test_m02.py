import csv
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import m02

ROOT = Path(__file__).resolve().parents[1]
START = 1793610000


class EngagementTests(unittest.TestCase):
    def create_csv(self, rows, fields=m02.FIELDS):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "events.csv"
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(fields)
            w.writerows(rows)
        return p

    def test_known_totals_and_metrics(self):
        r, _ = m02.analyze(ROOT / "fixtures/events.csv", "synthetic")
        groups = {(g["dimension"], g["group"]): g for g in r["groups"]}
        a = groups["all", "All channels"]
        self.assertEqual((a["viewed"], a["engaged"], a["converted"]), (7, 5, 1))
        self.assertAlmostEqual(a["engaged_per_view"], 5/7)
        self.assertAlmostEqual(a["converted_per_view"], 1/7)
        self.assertEqual(a["converted_per_engaged"], 0.2)
        self.assertEqual(groups["channel", "email"]["viewed"], 3)
        self.assertEqual(groups["cohort", "2026-11-09"]["viewed"], 3)
        self.assertIsNone(groups["channel", "organic"]["converted_per_engaged"])
        self.assertEqual(r["quality"]["input_rows"], 19)
        self.assertEqual(r["quality"]["accepted_events"], 17)
        self.assertEqual(r["quality"]["missing_by_field"], {"channel": 1})
        self.assertEqual(r["quality"]["duplicate_rows"], 1)
        self.assertEqual(r["quality"]["visitors_without_view"], 1)

    def test_duplicate_conflict_is_order_invariant(self):
        t = "2026-11-02T09:00:00Z"
        rows = [("x", "u", t, "email", "view"), ("x", "u", t, "email", "view"),
                ("x", "v", t, "social", "view"), ("y", "w", t, "Email", "view"),
                ("y", "w", t, "EMAIL", "view"), ("short",),
                ("bad", "w", "2026-02-31T09:00:00Z", "email", "view")]
        a = m02.read_events(self.create_csv(rows))
        b = m02.read_events(self.create_csv(reversed(rows)))
        self.assertEqual(a[:2], b[:2])
        self.assertEqual(a[1]["conflicting_rows"], 3)
        self.assertEqual(a[1]["conflicting_ids"], 1)
        self.assertEqual(a[1]["duplicate_rows"], 1)
        self.assertEqual(a[1]["malformed_rows"], 1)
        self.assertEqual(a[1]["invalid_value_rows"], 1)

    def test_event_order_and_boundary(self):
        w = m02.WINDOW
        records = [("11","a",START,"email","view"), ("12","a",START+1,"social","engage"),
          ("13","a",START+w,"social","convert"), ("21","b",START,"social","view"),
          ("22","b",START,"social","engage"), ("23","b",START+w,"social","convert"),
          ("31","c",START,"email","view"), ("32","c",START+w+1,"email","engage"),
          ("33","c",START+w+2,"email","convert")]
        sql = m02.sql_report(records)
        self.assertEqual(sql, m02.reference_report(records))
        self.assertEqual(sql[0], ("all", "All channels", 3, 1, 1))

    def test_tie_break_same_timestamp(self):
        records = [("z", "a", START, "email", "view"), ("a", "a", START, "direct", "view")]
        self.assertIn(("channel", "direct", 1, 0, 0), m02.sql_report(records))

    def test_sunday_buckets_to_prior_monday(self):
        rows = [("a", "a", "2026-11-08T23:59:59Z", "email", "view"),
                ("b", "b", "2026-11-09T00:00:00Z", "email", "view")]
        r, _ = m02.analyze(self.create_csv(rows), "synthetic")
        self.assertEqual([(g["group"],g["viewed"]) for g in r["groups"] if g["dimension"]=="cohort"],
                         [("2026-11-02", 1), ("2026-11-09", 1)])

    def test_empty_counts_zero_but_rate_undefined(self):
        r, _ = m02.analyze(self.create_csv([]), "synthetic")
        self.assertEqual(len(r["groups"]), 1)
        self.assertEqual(r["groups"][0]["viewed"], 0)
        self.assertIsNone(r["groups"][0]["engaged_per_view"])

    def test_reconciliation_failure_stops_report(self):
        with patch("m02.reference_report", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "disagree"):
                m02.analyze(self.create_csv([]), "synthetic")

    def test_seeded_sql_python_reconciliation(self):
        rng = random.Random(529)
        records = [(str(i), str(rng.randrange(200)), START + rng.randrange(2*m02.WINDOW),
                    rng.choice(["email", "social", "organic"]), rng.choice(m02.STAGES))
                   for i in range(3000)]
        self.assertEqual(m02.sql_report(records), m02.reference_report(records))

    def test_entry_point_generates_real_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            result = subprocess.run([sys.executable, str(ROOT/"m02.py"), "--output", d],
                                    check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("synthetic fixture", (Path(d)/"report.html").read_text())
            self.assertTrue(json.loads((Path(d)/"report.json").read_text())["reconciliation"]["sql_matches_python"])
            self.assertGreater(json.loads((Path(d)/"timing.json").read_text())["sql_ms"], 0)

    def test_bad_header_cli_fails_without_report(self):
        p = self.create_csv([], ("wrong",))
        out = p.parent / "out"
        result = subprocess.run([sys.executable,str(ROOT/"m02.py"),"--input",str(p),"--output",str(out)],
                                check=False,capture_output=True,text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("CSV header", result.stderr)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
