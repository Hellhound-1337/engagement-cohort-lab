import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from purchase_cohorts import MINIMUM, SH256, count_rows, pin, sql_oracle
from purchase_view import dataset, filtered, view


class PurchaseCohorts(unittest.TestCase):
    def test_month_lookback_repeats_and_sql_agree(self):
        # None of these identifiers come from the UCI source.
        observed={'seen-before':{0,1,2}, 'repeat':{1,2,3},
                  'gap-return':{1,3}, 'new-feb':{2,3}, 'late':{11}}
        value=count_rows(observed)
        self.assertEqual(value,sql_oracle(observed))
        self.assertEqual(value[1,1],(2,1))
        self.assertEqual(value[1,2],(2,2))
        self.assertEqual(value[2,1],(1,1))
        self.assertNotIn((11,1),value)

    def test_checked_in_aggregate_hides_small_and_incomplete_cells(self):
        data=dataset()
        self.assertEqual(data['source']['archive_sha256'],SH256)
        self.assertEqual(data['eligibility']['source_rows'],541909)
        self.assertEqual(sum(data['eligibility'].values()),541909*2)
        self.assertEqual(len(data['cells']),33)
        for row in data['cells']:
            if row['state']=='published':
                self.assertGreaterEqual(min(row['returned'],row['eligible']-row['returned']),MINIMUM)
            else:
                self.assertEqual((row['eligible'],row['returned']),(None,None))
        self.assertEqual(next(c for c in data['cells'] if c['cohort']=='2011-11')['state'],'incomplete')

    def test_export_scope_minimal_and_separate_from_event_funnel(self):
        payload=filtered(dataset(),3)
        self.assertEqual(set(payload),{'schema','source','horizon','scope','cells'})
        self.assertEqual(len(payload['cells']),11)
        self.assertTrue(all(c['horizon']==3 for c in payload['cells']))
        self.assertFalse(any(k in json.dumps(payload) for k in ('CustomerID','InvoiceNo','buyer_id')))
        html=view(3)
        self.assertIn('Incomplete coverage',html)
        self.assertIn('not true acquisition',html)
        self.assertIn('does not represent visitor engagement or GA4 events',html)

    def test_rejects_arbitrary_workbook_without_parsing(self):
        with TemporaryDirectory() as td:
            p=Path(td)/'unknown.zip'
            p.write_bytes(b'not approved workbook')
            with self.assertRaisesRegex(ValueError,'pinned'):
                pin(p)


class PurchaseKeyboardMarkup(unittest.TestCase):
    def test_focus_only_when_needed_and_named_region(self):
        initial=view()
        self.assertNotIn('autofocus',initial)
        self.assertIn('href="#comparison-controls"',initial)
        self.assertIn('<caption>Selected later-month counts.',initial)
        self.assertIn('<meter aria-hidden="true"',initial)
        self.assertIn('<th scope="col">Rate</th>',initial)
        self.assertIn('417',initial)
        updated=view(2,updated=True)
        self.assertEqual(updated.count('autofocus'),1)
        self.assertIn('id="label" tabindex="-1" autofocus',updated)
        self.assertIn('role="region" aria-labelledby="label" tabindex="0"',updated)
        error=view(error='Choose a valid action.')
        self.assertEqual(error.count('autofocus'),1)
        self.assertIn('role="alert" tabindex="-1" autofocus',error)
