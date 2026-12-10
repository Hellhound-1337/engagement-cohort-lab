"""Fresh fictional replacement bytes must not substitute for recorded aggregate."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlencode
import http.client
import json
import unittest

import app
import purchase_view


class PurchaseRecovery(unittest.TestCase):
    def test_missing_and_unreviewed_snapshot_are_not_exported(self):
        with TemporaryDirectory() as directory, app.server(0) as srv:
            stage=Path(directory)/"refreshed.json"
            runner=Thread(target=srv.serve_forever,daemon=True)
            runner.start()
            def request(path,form=None):
                with closing(http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=3)) as c:
                    if form is None:c.request("GET",path)
                    else:c.request("POST",path,urlencode(form),{"Content-Type":"application/x-www-form-urlencoded"})
                    r=c.getresponse()
                    return r.status,r.headers,r.read().decode()
            verified_bytes=purchase_view.DATA.read_bytes()
            try:
                with patch.object(purchase_view,"DATA",stage):
                    def refused():
                        for form in (None,{"horizon":"2","action":"export"},{"horizon":"4","action":"view"}):
                            code,headers,body=request("/purchases",form)
                            self.assertEqual(code,503)
                            self.assertIn('role="alert"',body)
                            self.assertIn("Retry study",body)
                            self.assertIsNone(headers.get("Content-Disposition"))
                            self.assertNotIn("FICTIONAL replacement",body)
                        self.assertEqual(request("/")[0],200)
                    refused()  # missing
                    stage.write_text(json.dumps({"note":"FICTIONAL replacement for recovery check"}))
                    refused()
                    stage.write_bytes(verified_bytes)
                    code,headers,body=request("/purchases",{"horizon":"2","action":"export"})
                    self.assertEqual(code,200)
                    doc=json.loads(body)
                    self.assertEqual(doc["horizon"],2)
                    self.assertEqual((doc["cells"][0]["eligible"],doc["cells"][0]["returned"]),(417,111))
                    self.assertTrue(all(set(cell)=={"cohort","target","horizon","state","eligible","returned"} for cell in doc["cells"]))
                    self.assertTrue(all(cell["eligible"] is None and cell["returned"] is None for cell in doc["cells"] if cell["state"]!="published"))
                    self.assertIn("attachment",headers["Content-Disposition"])
                    self.assertEqual(request("/purchases",{"horizon":"4","action":"view"})[0],422)
            finally:
                srv.shutdown()
                runner.join(2)
