import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path
import unittest

import test_export

CUTOFF, CUSTOM = test_export.CUTOFF, test_export.CUSTOM
GOLD = json.loads((Path(__file__).resolve().parents[1] / "evidence/responsive-export-baseline.json").read_text())


class FormMarkup(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.index = {}
        self.labels = set()
        self.code, self.in_code, self.opportunities = "", False, 0
        self.feed(body.decode())

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if "id" in attrs:
            self.index[attrs["id"]] = (tag, attrs)
        if tag == "label":
            self.labels.add(attrs["for"])
        if tag == "code" and attrs.get("id") == "csv-header":
            self.in_code = True
        if tag == "wbr" and self.in_code:
            self.opportunities += 1

    def handle_data(self, data):
        if self.in_code:
            self.code += data

    def handle_endtag(self, tag):
        if tag == "code":
            self.in_code = False


class ResponsiveForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_export.Exports.setUpClass()
        cls.client = test_export.Exports()

    @classmethod
    def tearDownClass(cls):
        test_export.Exports.tearDownClass()

    def assert_form_contract(self, body):
        form = FormMarkup(body)
        self.assertEqual(form.code, "event_id,visitor_id,occurred_at,channel,event")
        self.assertEqual(form.opportunities, 4)
        self.assertEqual(form.labels, {"data", "pick", "events", "cutoff"})
        self.assertEqual(form.index["pick"][1]["type"], "file")
        self.assertEqual(form.index["file-status"][1]["role"], "status")
        self.assertEqual(form.index["events"][1]["aria-describedby"], "csv-note")
        self.assertEqual(form.index["cutoff"][1]["aria-describedby"], "cutoff-note")

    def test_landing_wrap_controls_and_label_associations(self):
        status, headers, body = self.client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assert_form_contract(body)
        self.assertIn(b"input[type=file]{display:block;width:100%;max-width:26rem;min-width:0}",body)
        self.assertIn(b"#csv-header,#file-status,.error{overflow-wrap:anywhere}",body)
        self.assertIn("form-action 'self'",headers["Content-Security-Policy"])

    def test_bad_csv_reuses_responsive_form_and_successful_rerun(self):
        status, headers, body = self.client.post("csv","custom",CUTOFF,"wrong,header")
        self.assertEqual(status, 422)
        self.assertNotIn("Content-Disposition",headers)
        self.assert_form_contract(body)
        self.assertIn(b'role="alert"',body)
        self.assertIn(b'value="custom" selected',body)
        self.assertIn(f'value="{CUTOFF}"'.encode(),body)
        self.assertNotIn(b'wrong,header',body)
        status, _, body = self.client.post("html","custom",CUTOFF,CUSTOM)
        self.assertEqual(status, 200)
        self.assertIn(b"Analyze another dataset",body)
        self.assertNotIn(b'csv-header',body)

    def test_export_bytes_unchanged_from_prior_http_baseline(self):
        for mode,cutoff,data in (("fixture","",""),("campaign",CUTOFF,""),("custom",CUTOFF,CUSTOM)):
            for fmt in ("csv","json"):
                with self.subTest(mode=mode,fmt=fmt):
                    status,headers,body = self.client.post(fmt,mode,cutoff,data)
                    self.assertEqual(status,200)
                    self.assertIn("Content-Disposition",headers)
                    self.assertEqual(hashlib.sha256(body).hexdigest(),GOLD[f"{mode}-{fmt}"])
