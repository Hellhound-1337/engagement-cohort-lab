"""The local M02 configurable workspace with native charts and complete tables."""
from html import escape

import journey


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#eef3f6;color:#172a3a;font:1rem/1.5 system-ui,sans-serif}
main{max-width:76rem;margin:auto;padding:clamp(.85rem,4vw,2rem)}
header,section,form{background:#fff;border:1px solid #adbfc7;border-radius:1rem;padding:clamp(1rem,4vw,2rem);margin-bottom:1.1rem}
header{background:#0e2c3b;color:#fff}header a{color:#c2f1f0}
h1,h2,h3,p{margin-block:.4rem .75rem}h1{font-size:clamp(1.65rem,4vw,2.85rem);line-height:1.15}
a{color:#075f66}label,th{font-weight:700}
input,select,button,textarea{display:block;max-width:100%;font:inherit;color:inherit;padding:.5rem;border:1px solid #667f88;border-radius:.4rem}
input[type=file],textarea{width:100%;min-width:0}textarea{font-family:monospace}label{display:block;margin-top:.65rem}
button{background:#075f66;color:#fff;font-weight:700;cursor:pointer;min-height:2.6rem}
.buttons,.cards{display:flex;gap:.75rem;flex-wrap:wrap;margin-block:1rem}
.stat{flex:1 1 11rem;background:#edf7f7;border-radius:.65rem;padding:.8rem}
.stat strong{display:block;font-size:1.5rem}
.controls{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:0 1rem}
.error{border-left:4px solid #a51d27;padding:.45rem .8rem;color:#8d1920}
:focus-visible{outline:3px solid #14717a;outline-offset:3px}
.scroll{overflow:auto;max-width:100%;margin-top:.7rem}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:.55rem;text-align:left;border-bottom:1px solid #adbfc7}
caption{text-align:left;font-weight:700;margin:.4rem 0}.skip{position:absolute;top:0;left:-100rem;background:#fff;padding:.5rem}.skip:focus{position:static;display:inline-block}.chart{list-style:none;padding:0}
.chart li{display:grid;grid-template-columns:minmax(0,13rem) 1fr auto;gap:.75rem;align-items:center;margin:.35rem 0}
label,th,td,p,.chart span{overflow-wrap:anywhere}
progress{width:100%;min-width:0;accent-color:#075f66;height:1rem}
.eyebrow{letter-spacing:.09em;text-transform:uppercase;font-weight:700;font-size:.8rem}
@media(max-width:400px){th,td{padding:.38rem}.chart li{grid-template-columns:minmax(0,1fr) auto;gap:.35rem .6rem}.chart li progress{grid-column:1 / -1;grid-row:2}}
"""


def page(name, body, *, picker=False, response_focus=False):
    script = '<script src="/app.js" defer></script>' if picker else ""
    if response_focus:
        script += '<script src="/purchases.js" defer></script>'
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{name} · M02</title>
<style>{STYLE}</style>{script}</head><body><main>{body}</main></body></html>'''


def form(error="", remembered=None):
    v = {"mode":"journey-demo", **journey.DEFAULT, "channel_filter":"", "cohort_date":"", **(remembered or {})}
    def select(key, choices):
        items = "".join(f'<option value="{k}"{" selected" if k==v[key] else ""}>{label}</option>'
                        for k,label in choices)
        return f'<select id="{key}" name="{key}">{items}</select>'
    def field(key, typ, length):
        return f'<input id="{key}" name="{key}" type="{typ}" value="{escape(v[key])}" maxlength="{length}" required>'
    notice = f'<p class="error" role="alert" tabindex="-1" autofocus data-response-focus>{escape(error)}</p>' if error else ""
    return page("Journey workspace", f'''
<a class="skip" href="#journey-data">Skip to event settings</a>
<header><p class="eyebrow">M02 &nbsp; / &nbsp; Engagement Analytics</p><h1>Journey workspace</h1>
<p>Find where an audience drops off, then compare who returns across acquisition cohorts.</p>
<a href="/">Original funnel and downloads</a> &nbsp; <a href="/explore">Original period explorer</a> &nbsp; <a href="/scenarios">Compare saved scenarios</a> &nbsp; <a href="/datasets">Import first-party or GA4-shaped data</a></header>
<form action="/journey" method="post" accept-charset="UTF-8">
<h2 id="journey-data" tabindex="-1">1. Choose event data</h2>{notice}
<label for="data">Event dataset</label>{select("mode", (("journey-demo", "Fresh fictional campaign"),
("custom", "My authorized CSV"))).replace('id="mode"', 'id="data"')}
<div id="upload-controls" hidden><label for="pick">Load an authorized CSV</label>
<input type="file" id="pick" accept=".csv,text/csv" aria-describedby="file-status"><p id="file-status" role="status"></p></div>
<label for="events">Or paste CSV text for “My authorized CSV”</label>
<p id="csv-note">UTF-8, up to 512 KiB and 40,000 rows. Required header:
<code>event_id,<wbr>visitor_id,<wbr>occurred_at,<wbr>channel,<wbr>event</code>.
Use pseudonymous IDs and authorized data only. Timestamps must be <code>YYYY-MM-DDTHH:MM:SSZ</code>.
Include earlier history to avoid assigning a return visitor to a new cohort.</p>
<textarea id="events" name="events" rows="4" spellcheck="false" aria-describedby="csv-note"></textarea>
<h2>2. Define the funnel and the return event</h2>
<div class="controls"><div><label for="steps">Ordered event names</label>{field("steps","text",330)}
<p>2–5 different comma-separated names, case-sensitive.</p></div>
<div><label for="return_event">Event that counts as return</label>{field("return_event","text",64)}
<p>Return is reported at ages 1, 3, 7, 14 and 28 days when observable.</p></div></div>
<h2>3. Set the acquisition and observation windows</h2>
<div class="controls">
<div><label for="start">Acquisition starts</label>{field("start","date",10)}</div>
<div><label for="through">Acquisition through (inclusive)</label>{field("through","date",10)}</div>
<div><label for="observed">Observed through (inclusive)</label>{field("observed","date",10)}</div>
<div><label for="group">Acquisition cohort</label>{select("group", (("day","UTC day"),("week","Monday UTC week")))}</div>
<div><label for="follow">Funnel completion window</label>{select("follow", tuple((str(x), f"{x} days") for x in (1,3,7,14,28)))}</div>
</div>
<h2>4. Optional funnel and retention drilldown</h2>
<div class="controls"><div><label for="channel_filter">Exact first-event channel code</label>
<input id="channel_filter" name="channel_filter" maxlength="64" value="{escape(v["channel_filter"])}"></div>
<div><label for="cohort_date">One cohort start date (UTC)</label>
<input id="cohort_date" name="cohort_date" type="date" value="{escape(v["cohort_date"])}"></div></div>
<p>Use the Monday date for a weekly cohort. Blank fields include all dates or channels.</p>
<div class="buttons"><button name="output" value="html">Analyze journey</button>
<button name="output" value="json">Download aggregate JSON</button> <button name="output" value="scenario">Save bounded scenario JSON</button></div>
<p>All dates are UTC. No upload leaves this computer and the app does not save the source. Exports contain only counts, dates and settings without event names, person/event IDs, channel labels or source fingerprint. Aggregate data is not guaranteed anonymous.</p>
</form>''', picker=True, response_focus=bool(error))


def markup(report):
    fmt = lambda x: f"{x:,}" if x is not None else "Not available"
    pct = lambda x: f"{x:.1%}" if x is not None else "—"
    dates = report["dates"]
    steps = report["local_only"]["step_names"]
    funnel = report["funnel"]
    a = report["quality"]
    def table(label, headers, rows, target=None):
        cells = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
        anchor=f' id="{target}"' if target else ''
        return (f'<div{anchor} class="scroll" role="region" tabindex="0" aria-label="{escape(label)}"><table>'
                f'<caption>{escape(label)}</caption><thead><tr>{cells}</tr></thead>'
                f'<tbody>{rows}</tbody></table></div>')
    if funnel:
        chart_items, table_rows = [], []
        for name, step in zip(steps, funnel):
            chart_items.append(f'<li><span>{escape(name)}</span><progress '
                               f'value="{step["users"]}" max="{funnel[0]["users"]}"></progress><span>{fmt(step["users"])}</span></li>')
            table_rows.append(f'<tr><th scope="row">{escape(name)}</th><td>{fmt(step["users"])}</td>'
                              f'<td>{pct(step["share_of_start"])}</td><td>{pct(step["share_of_prior"])}</td></tr>')
        funnel_body = ('<p>The bars illustrate counts relative to starts. <a href="#funnel-counts">Read the exact stage counts and rates</a>.</p>'
                       '<ul class="chart" aria-hidden="true">' + "".join(chart_items) + "</ul>" +
                       table("Funnel stage counts and rates", ("Stage", "Users", "Of starts", "Of prior stage"),
                             "".join(table_rows),"funnel-counts"))
    else:
        funnel_body = '<p role="status">No complete acquisition cohort had an eligible start. Rates are unavailable, not zero.</p>'
    rows = []
    for cohort in report["cohorts"]:
        f = cohort["funnel"]
        n_ret = "".join(f'<td>{pct(d["rate"])} ({fmt(d["returned_users"])}/{fmt(d["eligible_users"])})</td>'
                        if d["eligible_users"] else '<td>Not observed</td>' for d in cohort["retention"].values())
        rows.append(f'<tr><th scope="row">{cohort["cohort_utc"]}</th><td>{fmt(cohort["observed_users"])}</td>'
                    f'<td>{fmt(f[0]["users"] if f else None)}</td><td>{pct(f[-1]["share_of_start"] if f else None)}</td>'
                    + n_ret + "</tr>")
    cohorts = (table("Acquisition cohort comparison", ("UTC cohort", "Observed starts", "Eligible funnel starts",
                 "Final step rate", "Day 1", "Day 3", "Day 7", "Day 14", "Day 28"), "".join(rows))
                 if rows else "<p>No first funnel events in the selected acquisition window.</p>")
    local = report["local_only"]
    source_rows = "".join(f'<tr><th scope="row">{escape(channel)}</th><td>{fmt(f[0]["users"])}</td>'
                          f'<td>{fmt(f[-1]["users"])}</td><td>{pct(f[-1]["share_of_start"])}</td></tr>'
                          for channel,f in local["channel_funnel"].items())
    channel_table = (table("First-event channel drill-down", ("Channel", "Eligible starts", "Completions",
                     "Completion rate"), source_rows) if source_rows else "<p>No eligible first-event channels.</p>")
    scope=report.get("scope",{})
    scope_line=(" · first-event channel "+escape(local["channel_filter"]) if scope.get("channel_restricted") else " · all channels")
    scope_line+=(" · cohort "+escape(scope["cohort_date"]) if scope.get("cohort_date") else " · all cohorts")
    quality_rows = "".join(f'<tr><th scope="row">{escape(k.replace("_"," ").title())}</th><td>{fmt(v)}</td></tr>'
                           for k,v in a.items() if isinstance(v, int))
    quality_table = table("Import gate counts", ("Measure", "Count"), quality_rows)
    return page("Journey analysis", f'''
<a class="skip" href="#funnel-summary">Skip to funnel results</a>
<header><p class="eyebrow">M02 &nbsp; / &nbsp; Engagement Analytics</p><h1>Journey analysis</h1>
<p>{escape(report["source"])} · accepted event dates {dates["first_accepted_date"]} to {dates["last_accepted_date"]} UTC.</p>
<a href="/journey">Change inputs or save a scenario</a> &nbsp; <a href="/scenarios">Compare saved scenarios</a> &nbsp; <a href="/datasets">Import first-party or GA4-shaped data</a></header>
<section><h2>Campaign window</h2>
<p>{dates["acquisition_start"]} to {dates["acquisition_through"]} UTC · observed through {dates["observed_through"]} ·
{report["cohort_period"]} cohorts · {report["follow_up_days"]}-day funnel window{scope_line}.</p>
<div class="cards"><div class="stat">Acquisition events<strong>{fmt(report["acquisition_window_events"])}</strong></div>
<div class="stat">Session starts<strong>{fmt(report["acquisition_window_session_starts"])}</strong></div>
<div class="stat">Eligible funnel users<strong>{fmt(funnel[0]["users"] if funnel else None)}</strong></div></div>
<p>An event is one accepted unique event ID. A user is one pseudonymous visitor ID.
Activity cards cover the full imported acquisition window. Drilldown affects the funnel and retention only. Sessions start after a gap of ≥30 minutes with no accepted event, or at the first event in the export. Earlier rows can anchor a session before the acquisition window.</p></section>
<section><h2 id="funnel-summary" tabindex="-1" autofocus data-response-focus>Where the funnel drops off</h2>{funnel_body}
<p>The first matching event in the file anchors a user. Later steps require strictly newer timestamps and must occur within the completion window.
Python and parameterized SQLite stage counts agreed. {local["missing_step_count"]} configured step names were absent from accepted events.</p></section>
<section><h2>Who comes back</h2>{cohorts}
<p>Return means a matching <code>{escape(local["retention_event"])}</code> event during the stated 24-hour age bucket.
Parentheses show returned users over users with a fully observed age bucket; each day can have a different denominator.
Partial acquisition buckets and immature users are excluded from the applicable outcome; coverage of the original event source cannot be inferred.</p></section>
<section><h2>Channel comparison (local only)</h2>{channel_table}
<p>First-event attribution is descriptive, not causal. Showing up to 30 of {local["channel_count"]} eligible channels, alphabetical. Channels never appear in exports.</p></section>
<section><h2>Import quality</h2>{quality_table}
<p>Conflicting IDs are quarantined, exact duplicates collapsed, and malformed or missing rows excluded. Request a wider date extract when coverage is uncertain.</p></section>''', response_focus=True)
