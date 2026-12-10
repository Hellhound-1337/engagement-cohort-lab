import http.client
from pathlib import Path
import re
import subprocess
import sys
import unittest
from urllib.parse import urlencode
ROOT=Path(__file__).resolve().parents[1]
CSV=(ROOT/'fixtures/events.csv').read_text()
class LocalApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.process=subprocess.Popen([sys.executable,'app.py','--port','0'],cwd=ROOT,stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE,text=True)
        line=cls.process.stdout.readline()
        m=re.fullmatch(r'Open http://127\.0\.0\.1:(\d+)/ \(Ctrl\+C stops\)\n',line)
        if not m:
            _,err=cls.process.communicate(timeout=3);raise RuntimeError(f'{line}{err}')
        cls.port=int(m[1])
    @classmethod
    def tearDownClass(cls):
        cls.process.terminate();cls.process.communicate(timeout=5)
    def request(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        try:
            c.request(method,path,body,headers or {})
            r=c.getresponse();return r.status,dict(r.getheaders()),r.read().decode()
        finally:c.close()
    def post(self,mode='fixture',cutoff='',events='',headers=None):
        return self.request('POST','/analyze',urlencode(dict(mode=mode,cutoff=cutoff,events=events)),
                            {'Content-Type':'application/x-www-form-urlencoded',**(headers or {})})
    def test_home_and_script(self):
        status,headers,text=self.request('GET','/')
        self.assertEqual(status,200);self.assertIn('no-store',headers['Cache-Control'])
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        self.assertIn('name="events"',text);self.assertIn('name="cutoff"',text);self.assertIn('value="campaign"',text)
        self.assertEqual(self.request('GET','/app.js')[0],200)
    def test_both_fixtures(self):
        s,h,t=self.post();self.assertEqual(s,200)
        self.assertIn('<dd>7</dd>',t);self.assertIn('Analyze another dataset',t)
        s,h,t=self.post('campaign','2026-11-30T00:00:00Z')
        self.assertEqual(s,200);self.assertIn('<dd>235</dd>',t);self.assertIn('Not shown',t)
    def test_local_csv(self):
        s,h,t=self.post('custom',events=CSV)
        self.assertEqual(s,200);self.assertIn('<dd>7</dd>',t)
        self.assertIn('local user-supplied CSV',t);self.assertNotIn(CSV.splitlines()[0],t)
    def test_bad_csv_cutoff_and_blank(self):
        for what in (self.post('custom',events='wrong,header'),self.post(cutoff='2026-02-31T00:00:00Z'),self.post('custom')):
            self.assertEqual(what[0],422);self.assertIn('role="alert"',what[2])
    def test_cutoff_field_error_and_recovery(self):
        s, h, text = self.post(cutoff="2026-02-31T00:00:00Z")
        self.assertEqual(s, 422)
        self.assertNotIn("Content-Disposition", h)
        self.assertIn('id="cutoff-error"', text)
        self.assertIn("Enter a real UTC date and time", text)
        self.assertNotIn("Check the CSV header", text)
        self.assertIn('id="cutoff" name="cutoff" value="2026-02-31T00:00:00Z"', text)
        self.assertIn('aria-describedby="cutoff-note cutoff-error" aria-invalid="true"', text)
        s, h, text = self.post(cutoff="2026-03-01T00:00:00Z")
        self.assertEqual(s, 200)
        self.assertNotIn('id="cutoff-error"', text)
        s, h, text = self.post("custom", events="wrong,header")
        self.assertEqual(s, 422)
        self.assertIn("Check the CSV header", text)
        self.assertNotIn('id="cutoff-error"', text)
        self.assertNotIn('aria-invalid="true"', text)
    def test_size_and_cross_origin(self):
        self.assertEqual(self.post('custom',events='x'*524289)[0],413)
        self.assertEqual(self.post(headers={'Origin':'https://not-local.invalid'})[0],403)
        self.assertEqual(self.request('GET','/',headers={'Host':'not-local.invalid'})[0],403)
    def test_missing_path_and_media_type(self):
        self.assertEqual(self.request('GET','/missing')[0],404)
        self.assertEqual(self.request('POST','/analyze','{}',{'Content-Type':'application/json'})[0],415)

if __name__=='__main__':unittest.main()
