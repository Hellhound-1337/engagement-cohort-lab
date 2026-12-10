"""M02's separate, historical purchase-only browser view."""
from html import escape
import json
from pathlib import Path
from urllib.parse import parse_qs

from distribution_manifest import validate_aggregate
from purchase_cohorts import DOI, LICENSE, SOURCE

DATA = Path(__file__).with_name('fixtures') / 'uci-352-purchase-cohorts.json'
LABELS = {1:'Month +1', 2:'Month +2', 3:'Month +3'}
MATRIX = 'matched'
FOCUS_JS = """'use strict';
window.addEventListener('pageshow', () => {
  const target = document.querySelector('[data-response-focus]');
  if (target && (document.activeElement === document.body || document.activeElement === document.documentElement)) target.focus();
});
"""
SCOPE = ('First observed positive purchase month in this dataset, not true acquisition. '
         'December 2010 is lookback only. Complete target months end November 2011. '
         'No page views, checkout, channels, conversion, net sales, or causal claims.')


class Unavailable(ValueError):
    pass


def dataset():
    try:
        with DATA.open('rb') as f:
            raw=f.read(131_073)
        if len(raw)>131_072:
            raise ValueError("Aggregate snapshot exceeds its bound.")
        validate_aggregate(raw)
        return json.loads(raw)
    except (OSError,ValueError,UnicodeError,TypeError,KeyError):
        raise Unavailable("Reviewed aggregate unavailable.") from None


def unavailable(handler):
    handler.reply(503, """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>M02 · Historical purchase study unavailable</title></head><body><main>
<h1>Historical purchase study unavailable</h1>
<p role="alert">The reviewed local aggregate is missing or does not match this release.
No values or file were returned. Restore the exact approved tracked checkout and verify its private receipt.
The event CSV workspace is separate and still available.</p>
<p><a href="/">Return to Engagement Tracker</a> · <a href="/purchases">Retry study</a></p>
</main></body></html>""")


def show(handler):
    try:
        handler.reply(200,view())
    except Unavailable:
        unavailable(handler)


def filtered(doc,horizon):
    return dict(schema=doc['schema'],source=doc['source'],horizon=horizon,scope=SCOPE,
                cells=[cell for cell in doc['cells'] if cell['horizon']==horizon])


def matched(doc):
    """Same eligibility across exact horizons; don't export partial-row values."""
    cohorts={}
    for cell in doc["cells"]:
        horizons=cohorts.setdefault(cell["cohort"],{})
        if cell["horizon"] not in LABELS or cell["horizon"] in horizons:
            raise Unavailable("Ambiguous reviewed cohort.")
        horizons[cell["horizon"]]=cell
    rows=[]
    for cohort, cells in sorted(cohorts.items()):
        if set(cells)!=set(LABELS):
            raise Unavailable("Missing reviewed horizon.")
        order=[cells[k] for k in LABELS]
        denominators={c["eligible"] for c in order if c["state"]=="published"}
        if len(denominators)>1:
            raise Unavailable("Reviewed cohort denominators disagree.")
        complete=all(c["state"]=="published" for c in order)
        rows.append(dict(cohort=cohort,shared_eligible=order[0]["eligible"] if complete else None,
            horizons=[dict(horizon=c["horizon"],target=c["target"],state=c["state"],
                           returned=c["returned"] if complete else None) for c in order]))
    return dict(schema="m02-uci-purchase-matched-horizons-v1",source=doc["source"],scope=SCOPE,cohorts=rows,
                interpretation="Three exact, noncumulative offsets on each admitted cohort's shared denominator. "
                               "Do not add returns across offsets: the same purchaser can return more than once. "
                               "No pooling across cohorts; any non-published horizon withholds all counts in that row.")


def matched_rows(shown):
    states={"published":"Reviewed; not shown in this row","suppressed":"Suppressed · small cell",
            "incomplete":"Incomplete coverage · not zero"}
    rows=[]
    for row in shown["cohorts"]:
        n=row["shared_eligible"]
        entries=[]
        for cell in row["horizons"]:
            target=escape(cell["target"])
            if n is None:
                entries.append(f'<td>{target}<br><small>{states[cell["state"]]}</small></td>')
            else:
                r=cell["returned"]
                entries.append(f'<td>{target}<br><strong>{r:,} / {n:,}</strong> ({100*r/n:.1f}%)</td>')
        eligible=f"{n:,}" if n is not None else "Withheld"
        rows.append(f'<tr><th scope="row">{escape(row["cohort"])}</th><td>{eligible}</td>{"".join(entries)}</tr>')
    return rows


def view(horizon=1,error='',updated=False):
    doc=dataset()
    is_matrix=horizon==MATRIX
    shown=matched(doc) if is_matrix else filtered(doc,horizon)
    rows=[]
    for cell in shown.get('cells',[]):
        target=cell['target']
        if cell['state']=='published':
            n,r=cell['eligible'],cell['returned']
            rate=f'{100*r/n:.1f}%'
            fields=f'<td>{n:,}</td><td>{r:,}</td><td><meter aria-hidden="true" min="0" max="100" value="{100*r/n:.4f}">{rate}</meter> {rate}</td>'
        elif cell['state']=='incomplete':
            fields='<td colspan="3" class="muted">Incomplete coverage · not zero</td>'
        else:
            fields='<td colspan="3" class="muted">Suppressed · small numerator or complement</td>'
        rows.append(f'<tr><th scope="row">{escape(cell["cohort"])}</th><td>{escape(target)}</td>{fields}</tr>')
    options=''.join(f'<label><input type="radio" id="horizon-{k}" name="horizon" value="{k}"{" checked" if k==horizon else ""}> {v}</label>' for k,v in LABELS.items())
    options+=f'<label><input type="radio" id="horizon-matched" name="horizon" value="{MATRIX}"{" checked" if is_matrix else ""}> Compare +1, +2 and +3 on matched cohorts</label>'
    headers=("Observed first","Shared eligible","Month +1","Month +2","Month +3") if is_matrix else ("Observed first","Target","Eligible","Returned","Rate")
    table_head="".join(f'<th scope="col">{x}</th>' for x in headers)
    title="Repeat purchase across three exact months" if is_matrix else f"Observed first purchase → repeat in {LABELS[horizon].lower()}"
    note=shown["interpretation"] if is_matrix else "One eligible person per cohort; at least one qualifying line in the target month counts once. Counts and rates are withheld if fewer than ten returned or ten did not. No totals or country slicing."
    if is_matrix:
        rows=matched_rows(shown)
    warning=f'<p role="alert" tabindex="-1" autofocus data-response-focus>{escape(error)}</p>' if error else ''
    result_focus=' tabindex="-1" autofocus data-response-focus' if updated and not error else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>M02 · Historical purchase cohorts</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{{color-scheme:dark}}*{{box-sizing:border-box}}body{{font:1rem/1.55 system-ui;margin:0;background:#101b26;color:#eaf2f5}}
main{{max-width:1020px;margin:auto;padding:1rem}}a,strong{{color:#9ce7d2}}h1{{font-size:clamp(2rem,6vw,3.5rem);line-height:1.08;margin:.35em 0}}
section{{background:#1c3041;border:1px solid #537489;border-radius:12px;margin:1rem 0;padding:1rem}}small,.muted{{color:#bdd1df}}
fieldset{{min-width:0;border:1px solid #537489;border-radius:6px;margin:.5rem 0;padding:.5rem .7rem}}fieldset label{{display:inline-block;margin:.25rem 1rem .25rem 0;white-space:normal}}button{{font:inherit;max-width:100%;white-space:normal;overflow-wrap:anywhere;padding:.4rem .55rem;margin:.25rem .25rem .25rem 0}}button{{background:#9ce7d2;color:#10261e;border:0;border-radius:4px;font-weight:bold}}
table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{padding:.45rem .7rem;border-bottom:1px solid #405f73;text-align:right}}th:first-child{{text-align:left}}
.scroll{{overflow:auto;max-width:100%}}caption{{text-align:left;color:#bdd1df;padding:.35rem 0}}
.skip{{position:absolute;top:.3rem;left:-100rem;background:#101b26;padding:.5rem}}.skip:focus{{left:.3rem}}meter{{width:5rem}}:focus-visible{{outline:3px solid #ffc688;outline-offset:3px}}p[role=alert]{{color:#ffbfad}}
</style><script src="/purchases.js" defer></script></head><body><main>
<a class="skip" href="#comparison-controls">Skip to comparison controls</a>
<nav aria-label="Workspace"><a href="/">Engagement Tracker dashboard</a> · <a href="/datasets">Event CSV workspace</a></nav>
<p><strong>M02 · HISTORICAL COMMERCE EVIDENCE</strong></p>
<h1>Repeat purchase cohorts</h1><p>Explore actual, historical orders from one UK-based online retailer. This separate purchase-only study does not represent visitor engagement or GA4 events.</p>
<section><h2 id="comparison-controls" tabindex="-1">Choose a return window</h2><p>{SCOPE}</p>{warning}
<form method="post" action="/purchases"><fieldset><legend>Return in exact later calendar month</legend>{options}</fieldset>
<button name="action" value="view">Update cohort table</button>
<button name="action" value="export">Export visible aggregate JSON</button></form></section>
<section><h2 id="label"{result_focus}>{title}</h2><p><a href="#comparison-controls">Change return window</a></p>
<p>{note}</p>
<div class="scroll" role="region" aria-labelledby="label" tabindex="0"><table><caption>Selected later-month counts. Scroll the table horizontally if needed.</caption>
<thead><tr>{table_head}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></section>
<section><h2>Source and measures</h2><p>Chen, D. (2015), <a href="{SOURCE}" rel="noreferrer">Online Retail</a>, UCI ML Repository.
<a href="{DOI}" rel="noreferrer">DOI 10.24432/C5BW33</a> · <a href="{LICENSE}" rel="noreferrer">CC BY 4.0</a>.
Snapshot transformed by M02; no raw records or buyer identifiers leave the private analysis. Published month counts were checked by an independent SQLite aggregation.</p>
<p>Positive quantity and price, ordinary numeric invoice, usable source customer number. Cancellations and unsupported rows excluded. Returns do not net away previously observed purchases. Source dates used as provided, not assigned a UTC timezone.</p></section>
</main></body></html>'''


def serve(handler,length):
    try:
        if not 1<=length<=128:
            raise ValueError
        raw=handler.rfile.read(length)
        if len(raw)!=length:
            raise ValueError
        data=parse_qs(raw.decode('ascii'),strict_parsing=True,max_num_fields=2,errors='strict')
        if set(data)!={'horizon','action'} or data['horizon'] not in [['1'],['2'],['3'],[MATRIX]] or data['action'] not in [['view'],['export']]:
            raise ValueError
        selected=data['horizon'][0]
        horizon=MATRIX if selected==MATRIX else int(selected)
        if data['action']==['export']:
            doc=dataset()
            result=matched(doc) if horizon==MATRIX else filtered(doc,horizon)
            handler.reply(200,json.dumps(result,ensure_ascii=False)+'\n',
                          'application/json; charset=utf-8','m02-purchase-cohorts.json')
        else:
            handler.reply(200,view(horizon,updated=True))
    except Unavailable:
        unavailable(handler)
    except (ValueError,UnicodeError):
        try:
            handler.reply(422,view(error='Select one listed horizon and a valid action.'))
        except Unavailable:
            unavailable(handler)
    except OSError:
        return
