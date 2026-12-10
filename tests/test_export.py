import csv,hashlib,http.client,io,json
from pathlib import Path
import re,subprocess,sys,unittest
from urllib.parse import urlencode
import export_report

ROOT=Path(__file__).resolve().parents[1]
CUSTOM="""event_id,visitor_id,occurred_at,channel,event
raw-unique-e01,raw-secret-id01,2026-11-16T01:00:00Z,channel-secret-42,view
raw-unique-e02,raw-secret-id01,2026-11-16T02:00:00Z,channel-secret-42,engage
raw-unique-e03,raw-secret-id01,2026-11-16T03:00:00Z,channel-secret-42,convert
raw-unique-e04,raw-secret-id02,2026-11-24T01:00:00Z,channel-secret-99,view
raw-unique-e05,raw-secret-id02,2026-11-24T02:00:00Z,channel-secret-99,engage
raw-unique-e06,raw-secret-id03,2026-12-01T01:00:00Z,channel-secret-99,view
"""
CUTOFF="2026-11-30T00:00:00Z"

class Exports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc=subprocess.Popen([sys.executable,'app.py','--port','0'],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        line=cls.proc.stdout.readline()
        m=re.fullmatch(r'Open http://127\.0\.0\.1:(\d+)/ \(Ctrl\+C stops\)\n',line)
        if not m:
            cls.proc.kill();_,stderr=cls.proc.communicate()
            raise RuntimeError(f'Could not start app: {line} {stderr}')
        cls.port=int(m[1]);cls.origin=f'http://127.0.0.1:{m[1]}'
    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate();cls.proc.communicate(timeout=5)
    def request(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        try:
            c.request(method,path,body,headers or {})
            r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
        finally:c.close()
    def post(self,fmt,mode='fixture',cutoff='',data='',headers=None):
        return self.request('POST','/analyze',urlencode(dict(mode=mode,cutoff=cutoff,events=data,output=fmt)),
           {'Content-Type':'application/x-www-form-urlencoded','Origin':self.origin,**(headers or {})})
    def test_buttons_expose_explicit_formats(self):
        s,h,b=self.request('GET','/')
        self.assertEqual(s,200)
        self.assertIn(b'name="output" value="json"',b)
        self.assertIn(b'name="output" value="csv"',b)
        self.assertIn(b'read in memory',b)
    def test_small_fixture_json_attachment(self):
        s,h,b=self.post('json')
        self.assertEqual(s,200)
        self.assertEqual(h['Content-Disposition'],'attachment; filename="M02-aggregates.json"')
        self.assertEqual(h['Content-Type'],'application/json; charset=utf-8')
        self.assertEqual(h['Cache-Control'],'no-store')
        r=json.loads(b)
        self.assertEqual(r['data_class'],'synthetic-fixture')
        row=r['rows'][0]
        self.assertEqual((row['dimension'],row['viewed'],row['engaged'],row['converted']),('all',7,5,1))
        self.assertIsNone(r['as_of_utc'])
    def test_campaign_csv_historical_cutoff(self):
        s,h,b=self.post('csv','campaign',CUTOFF)
        self.assertEqual(s,200)
        self.assertEqual(h['Content-Disposition'],'attachment; filename="M02-aggregates.csv"')
        self.assertEqual(h['Content-Type'],'text/csv; charset=utf-8')
        rows=list(csv.DictReader(io.StringIO(b.decode())))
        total=next(r for r in rows if r['dimension']=='all')
        self.assertEqual(total['as_of_utc'],CUTOFF)
        self.assertEqual((total['viewed'],total['engaged'],total['converted']),('235','127','48'))
        incompletes=[r for r in rows if r['follow_up_status']=='incomplete']
        self.assertTrue(incompletes)
        self.assertTrue(all(not r['engaged'] and not r['converted'] for r in incompletes))
    def test_custom_inclusive_historical_fixture(self):
        s,_,b=self.post('json','custom',CUTOFF,CUSTOM)
        self.assertEqual(s,200)
        r=json.loads(b)
        self.assertEqual(r['data_class'],'local-csv')
        self.assertEqual(r['quality_counts']['after_cutoff_rows'],1)
        self.assertEqual(len(r['rows']),3)
        self.assertEqual(tuple(r['rows'][0][k] for k in ('viewed','engaged','converted')),(1,1,1))
        self.assertEqual(r['rows'][1]['complete_at_utc'],CUTOFF)
        self.assertEqual(r['rows'][1]['follow_up_status'],'complete')
        self.assertEqual(r['rows'][2]['follow_up_status'],'incomplete')
        self.assertIsNone(r['rows'][2]['engaged'])
    def test_privacy_scope_both_formats(self):
        for fmt in ('json','csv'):
            s,_,b=self.post(fmt,'custom',CUTOFF,CUSTOM)
            self.assertEqual(s,200)
            for text in (b'event_id',b'visitor_id',b'raw-unique',b'raw-secret',b'channel-secret',
                         b'source_sha256',hashlib.sha256(CUSTOM.encode()).hexdigest().encode()):
                self.assertNotIn(text,b)
    def test_repeat_deterministic(self):
        for fmt in ('json','csv'):
            self.assertEqual(self.post(fmt,'custom',CUTOFF,CUSTOM)[2],self.post(fmt,'custom',CUTOFF,CUSTOM)[2])
    def test_bad_input_never_downloads_an_error_page(self):
        for req in [self.post('xml'),self.post('json','custom',data='bad-header'),
                    self.post('csv','campaign','2026-02-31T00:00:00Z')]:
            self.assertIn(req[0],(400,422))
            self.assertNotIn('Content-Disposition',req[1])
    def test_cross_origin_and_bad_host_no_attachment(self):
        for args in [{'Origin':'https://bad.invalid'},{'Sec-Fetch-Site':'cross-site'},{'Host':'wrong.local'}]:
            s,h,_=self.post('json',headers=args)
            self.assertEqual(s,403)
            self.assertNotIn('Content-Disposition',h)
    def test_limits_and_duplicate_output_preserved(self):
        self.assertEqual(self.post('csv','custom',data='x'*524289)[0],413)
        s,h,b=self.request('POST','/analyze','mode=fixture&cutoff=&events=&output=json&output=csv',
                       {'Content-Type':'application/x-www-form-urlencoded','Origin':self.origin})
        self.assertEqual(s,400)
        self.assertNotIn('Content-Disposition',h)
    def test_no_data_cache_or_export_get_route(self):
        self.post('csv','custom',CUTOFF,CUSTOM)
        for path in ('/export','/M02-aggregates.csv','/analyze'):
            s,h,b=self.request('GET',path)
            self.assertEqual(s,404)
            self.assertNotIn('Content-Disposition',h)
            self.assertNotIn(b'raw-secret',b)

if __name__=='__main__':unittest.main()
