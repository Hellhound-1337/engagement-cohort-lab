"""Structure and exact-count checks for the results-only presentation repair."""
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
class Structure(HTMLParser):
 def __init__(self,s):
    super().__init__();self.start=[];self.links=[];self.feed(s)
 def handle_starttag(self,t,attrs):
    a=dict(attrs);self.start.append((t,a))
    if t=="a" and a.get("href","").startswith("#cohort-"):self.links.append(a["href"][1:])

class PeriodOverview(unittest.TestCase):
 def cli(self,source,start,end,follow=3):
    return subprocess.check_output([sys.executable,"-B","explore_m02.py","--input",str(source),
      "--start",start,"--end",end,"--group","day","--follow-up-days",str(follow),"--format","html"],
      cwd=ROOT,text=True,timeout=10)
 def test_reference_campaign_summary_precedes_collapsed_navigation(self):
    s=self.cli(ROOT/"fixtures/r043/synthetic-campaign.csv","2026-11-01T00:00:00Z","2026-12-02T00:00:00Z")
    self.assertIn('<dt>Viewed</dt><dd>373</dd>',s);self.assertIn('<dt>Engaged</dt><dd>206</dd>',s)
    self.assertIn('<dt>Converted</dt><dd>37</dd>',s);self.assertIn("15 of 15 observed cohorts complete",s)
    tags=Structure(s)
    stat=next(i for i,(t,a) in enumerate(tags.start) if t=="section" and a.get("class")=="overview")
    nav=next(i for i,(t,a) in enumerate(tags.start) if t=="details" and a.get("class")=="cohort-nav")
    self.assertLess(stat,nav);self.assertNotIn("open",tags.start[nav][1])
    self.assertEqual(len(tags.links),15)
    destinations={a["id"]:a for t,a in tags.start if t=="tr" and "id" in a}
    self.assertEqual(set(tags.links),set(destinations))
    self.assertTrue(all(a["tabindex"]=="-1" for a in destinations.values()))
 def test_unavailable_vs_measured_zero(self):
    with tempfile.TemporaryDirectory() as t:
     f=Path(t)/"admitted-fiction.csv";f.write_text("event_id,visitor_id,occurred_at,channel,event\na1,fiction,2026-11-04T09:00:00Z,email,view\n")
     i=self.cli(f,"2026-11-04T00:00:00Z","2026-11-05T00:00:00Z")
     self.assertIn("0 of 1 observed cohorts complete",i)
     self.assertEqual(i.split("</dl>")[0].count("<dd>Not available</dd>"),3)
     self.assertIn("<th scope=\"row\">All channels</th><td>Not available</td><td>Not available</td><td>Not available</td>",i)
     self.assertIn("<td>1</td><td>Not shown</td><td>Not shown</td>",i) # observed incomplete view
     z=self.cli(f,"2026-11-04T00:00:00Z","2026-11-09T00:00:00Z")
     self.assertIn("1 of 1 observed cohorts complete",z)
     self.assertIn("<dt>Viewed</dt><dd>1</dd>",z);self.assertIn("<dt>Engaged</dt><dd>0</dd>",z)
     self.assertIn("<dt>Converted</dt><dd>0</dd>",z)
     empty=self.cli(f,"2026-11-05T00:00:00Z","2026-11-09T00:00:00Z")
     self.assertNotIn('class="cohort-nav"',empty)
