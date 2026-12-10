import unittest
from html.parser import HTMLParser
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import m02

class Markup(HTMLParser):
    def __init__(self, value):
        super().__init__(); self.starts=[]
        self.feed(value)
    def handle_starttag(self, tag, attrs):
        self.starts.append((tag,dict(attrs)))
    def tags(self, tag):
        return [attrs for t,attrs in self.starts if t == tag]

class ReportStructure(unittest.TestCase):
    def setup_report(self, cutoff=None):
        f=Path(__file__).resolve().parents[1]/'fixtures/r043/synthetic-campaign.csv'
        return m02.analyze(f,'synthetic (operator-labeled CSV)',cutoff)[0]
    def test_semantic_landmarks_and_links(self):
        p=Markup(m02.render(self.setup_report()))
        self.assertEqual(len(p.tags('h1')),1)
        self.assertEqual(p.tags('main'),[{'id':'main','tabindex':'-1'}])
        self.assertEqual(p.tags('nav'),[{'aria-label':'Report sections'}])
        self.assertEqual(p.tags('a')[0]['href'],'#main')
        ids=[a['id'] for _,a in p.starts if 'id' in a]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertTrue(all(a['href'][1:] in ids for a in p.tags('a')))
    def test_labeled_focusable_regions_and_tables(self):
        p=Markup(m02.render(self.setup_report('2026-11-30T00:00:00Z')))
        regions=[a for a in p.tags('div') if a.get('role')=='region']
        self.assertEqual(len(regions),3)
        self.assertEqual(len({a['aria-label'] for a in regions}),3)
        self.assertTrue(all(a['tabindex']=='0' for a in regions))
        self.assertEqual(len(p.tags('caption')),3)
        self.assertTrue({'col','row'} <= {a.get('scope') for a in p.tags('th')})
        self.assertEqual(len(p.tags('dt')),4)
        self.assertEqual(len(p.tags('dd')),4)
    def test_cannot_mistake_incomplete_for_zero(self):
        txt=m02.render(self.setup_report('2026-11-30T00:00:00Z'))
        self.assertIn('Not shown',txt)
        self.assertIn('Complete weekly cohorts only',txt)
        self.assertIn('excluded from overview and acquisition totals',txt)
        txt=m02.render(self.setup_report())
        self.assertIn('follow-up completeness unknown',txt)

if __name__=='__main__':unittest.main()
