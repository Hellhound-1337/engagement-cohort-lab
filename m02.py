"""Offline engagement report. Python >=3.11, standard library only."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
from html import escape
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
from time import perf_counter

FIELDS = ("event_id", "visitor_id", "occurred_at", "channel", "event")
STAGES = ("view", "engage", "convert")
UTC = timezone.utc
WINDOW = 7 * 86400
REQUIRED_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
KEY = re.compile(r"[a-zA-Z0-9_.-]{1,64}")
MAX_BYTES = 32 * 1024 * 1024
SQL = """
WITH first_view AS (
  SELECT visitor, t, channel,
    ROW_NUMBER() OVER (PARTITION BY visitor ORDER BY t, id) AS first
  FROM events WHERE stage='view'
), starts AS (
  SELECT visitor, t AS start, channel FROM first_view WHERE first=1
), engagements AS (
  SELECT s.visitor, s.start, s.channel, MIN(e.t) AS engaged
  FROM starts s LEFT JOIN events e ON e.visitor=s.visitor AND e.stage='engage'
    AND e.t>s.start AND e.t<=s.start+604800
  GROUP BY s.visitor, s.start, s.channel
), outcomes AS (
  SELECT a.visitor, a.start, a.channel, a.engaged, MIN(c.t) AS converted
  FROM engagements a LEFT JOIN events c ON c.visitor=a.visitor AND c.stage='convert'
    AND c.t>a.engaged AND c.t<=a.start+604800
  GROUP BY a.visitor, a.start, a.channel, a.engaged
)
SELECT 'all', 'All channels', COUNT(*), COUNT(engaged), COUNT(converted) FROM outcomes
UNION ALL
SELECT 'channel', channel, COUNT(*), COUNT(engaged), COUNT(converted)
FROM outcomes GROUP BY channel
UNION ALL
SELECT 'cohort', date(start,'unixepoch','-6 days','weekday 1'), COUNT(*), COUNT(engaged), COUNT(converted)
FROM outcomes GROUP BY 2
ORDER BY 1,2
"""


def parse_utc(value):
    if not REQUIRED_TIME.fullmatch(value) or not 1970 <= int(value[:4]) <= 2099:
        raise ValueError("expect UTC timestamp YYYY-MM-DDTHH:MM:SSZ in 1970–2099")
    return int(datetime.fromisoformat(value[:-1] + "+00:00").timestamp())


def read_events(path, cutoff=None, *, custom_names=False):
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("CSV exceeds 32 MiB limit")
    csv.field_size_limit(4096)
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if tuple(next(reader, [])) != FIELDS:
        raise ValueError("CSV header must be: " + ",".join(FIELDS))
    quality, variants, issues = Counter(), defaultdict(Counter), Counter()
    for row in reader:
        quality["input_rows"] += 1
        row = [part.strip() for part in row]
        if len(row) != len(FIELDS):
            quality["malformed_rows"] += 1
        elif not all(row):
            quality["missing_field_rows"] += 1
            issues.update(field for field, value in zip(FIELDS, row) if not value)
        else:
            event_id, visitor, timestamp, channel, stage = row
            if not all(KEY.fullmatch(k) for k in (event_id, visitor, channel)) or (not KEY.fullmatch(stage) if custom_names else stage not in STAGES):
                quality["invalid_value_rows"] += 1
                continue
            try:
                t = parse_utc(timestamp)
            except ValueError:
                quality["invalid_value_rows"] += 1
                continue
            if cutoff is not None and t > cutoff:
                quality["after_cutoff_rows"] += 1
                continue
            variants[event_id][(visitor, t, channel.casefold(), stage)] += 1
    records = []
    for event_id, options in variants.items():
        if len(options) > 1:
            quality["conflicting_ids"] += 1
            quality["conflicting_rows"] += sum(options.values())
        else:
            record, count = next(iter(options.items()))
            records.append((event_id, *record))
            quality["duplicate_rows"] += count - 1
    quality["accepted_events"] = len(records)
    keys = ("input_rows", "malformed_rows", "missing_field_rows", "invalid_value_rows",
            "duplicate_rows", "conflicting_rows", "conflicting_ids", "accepted_events")
    if cutoff is not None:
        keys += ("after_cutoff_rows",)
    return records, {**{k: quality[k] for k in keys}, "missing_by_field": dict(sorted(issues.items()))}, hashlib.sha256(raw).hexdigest()


def sql_report(records):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""CREATE TABLE events(id TEXT PRIMARY KEY,visitor TEXT NOT NULL,
            t INTEGER NOT NULL,channel TEXT NOT NULL,stage TEXT NOT NULL);
            CREATE INDEX visitor_stage_time ON events(visitor,stage,t);""")
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", records)
        return db.execute(SQL).fetchall()


def reference_report(records):
    """Simple independent Python implementation used as the reconciliation baseline."""
    by_user = defaultdict(list)
    for event_id, uid, timestamp, channel, stage in records:
        by_user[uid].append((timestamp, event_id, channel, stage))
    totals = {("all", "All channels"): [0, 0, 0]}
    for events in by_user.values():
        timeline = sorted(events)
        first = next((e for e in timeline if e[-1] == "view"), None)
        if first is None:
            continue
        start, _, channel, _ = first
        engagement = next((t for t, _, _, st in timeline if start < t <= start + WINDOW and st == "engage"), None)
        conversion = engagement is not None and any(engagement < t <= start + WINDOW and st == "convert"
                                                    for t, _, _, st in timeline)
        day = start // 86400
        monday = day - (day + 3) % 7  # Unix epoch is Thursday
        cohort = datetime.fromtimestamp(monday * 86400, UTC).date().isoformat()
        for group in (("all", "All channels"), ("channel", channel), ("cohort", cohort)):
            counter = totals.setdefault(group, [0, 0, 0])
            counter[0] += 1
            counter[1] += engagement is not None
            counter[2] += conversion
    return [(a, b, *counts) for (a, b), counts in sorted(totals.items())]


def cohort_start(timestamp):
    day = timestamp // 86400
    return (day - (day + 3) % 7) * 86400


def complete_cohort_records(records, cutoff):
    first = {}
    for event_id, uid, timestamp, _, stage in records:
        if stage == "view":
            first[uid] = min(timestamp, first.get(uid, timestamp))
    # Compare whole weekly acquisition period plus a complete follow-up window.
    eligible = {uid for uid,t in first.items() if cutoff >= cohort_start(t) + 2 * WINDOW}
    return [row for row in records if row[1] in eligible]


def analyze(path, mode, as_of=None):
    cutoff = parse_utc(as_of) if as_of is not None else None
    started = perf_counter()
    records, quality, digest = read_events(path, cutoff)
    read_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    results = sql_report(records)
    sql_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    baseline = reference_report(records)
    baseline_ms = (perf_counter() - started) * 1000
    if baseline != results:
        raise RuntimeError("SQL and independent Python baseline disagree")
    if cutoff is not None:
        complete = complete_cohort_records(records, cutoff)
        start_complete = perf_counter()
        mature_results = sql_report(complete)
        sql_ms += (perf_counter() - start_complete) * 1000
        start_complete = perf_counter()
        if mature_results != reference_report(complete):
            raise RuntimeError("Complete cohort SQL and Python baseline disagree")
        baseline_ms += (perf_counter() - start_complete) * 1000
        results = [row for row in mature_results if row[0] != "cohort"] + [row for row in results if row[0] == "cohort"]
    accounted = sum(quality[k] for k in ("malformed_rows", "missing_field_rows", "invalid_value_rows",
                                  "duplicate_rows", "conflicting_rows", "accepted_events"))
    accounted += quality.get("after_cutoff_rows", 0)
    if accounted != quality["input_rows"]:
        raise RuntimeError("Input row counts did not reconcile")
    quality["visitors_without_view"] = len({e[1] for e in records} - {e[1] for e in records if e[-1]=="view"})
    groups = []
    for dimension, group, v, e, c in results:
        row = dict(dimension=dimension, group=group, viewed=v, engaged=e, converted=c,
                   engaged_per_view=e/v if v else None, converted_per_view=c/v if v else None,
                   converted_per_engaged=c/e if e else None)
        if cutoff is not None:
            if dimension == "cohort":
                finish = int(datetime.fromisoformat(group).replace(tzinfo=UTC).timestamp()) + 2 * WINDOW
                mature = cutoff >= finish
                row["follow_up_status"] = "complete" if mature else "incomplete"
                row["complete_at_utc"] = datetime.fromtimestamp(finish,UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                if not mature:
                    for field in ("engaged","converted","engaged_per_view","converted_per_view","converted_per_engaged"):
                        row[field] = None
            else:
                row["follow_up_status"] = "complete-cohorts-only"
        groups.append(row)
    report = dict(schema_version=1, source_mode=mode, source_sha256=digest, window_seconds=WINDOW,
                  quality=quality, reconciliation={"sql_matches_python":True,"row_counts_balance":True}, groups=groups)
    if cutoff is not None:
        report.update(schema_version=2, as_of_utc=as_of, cutoff_inclusive=True,
                      aggregate_scope="complete weekly cohorts only",
                      completeness_definition="Monday UTC start + 14 days: 7-day acquisition week and 7-day follow-up; assumes export coverage")
        counts = {g["group"]:g["viewed"] for g in groups if g["dimension"]=="cohort" and g["follow_up_status"]=="complete"}
        if sum(counts.values()) != next(g["viewed"] for g in groups if g["dimension"]=="all"):
            raise RuntimeError("Complete cohort counts and aggregate denominator disagree")
    return report, dict(parse_ms=read_ms, sql_ms=sql_ms, baseline_ms=baseline_ms)


def render(report):
    def pct(value):
        return "N/A" if value is None else f"{value:.1%}"
    timed = "as_of_utc" in report
    def table(dimension):
        titles = {"all":"Funnel totals", "channel":"First-view acquisition channels", "cohort":"Acquisition week starting Monday (UTC)"}
        captions = titles[dimension] + (" — complete cohorts only" if timed and dimension != "cohort" else "")
        headers = ["Group", "Viewed", "Engaged", "Converted", "Engaged ÷ viewed", "Converted ÷ viewed", "Converted ÷ engaged"]
        if timed and dimension == "cohort":
            headers += ["Follow-up status", "Complete at (UTC)"]
        rows=[]
        for g in report["groups"]:
            if g["dimension"] != dimension:
                continue
            values=[g["viewed"],g["engaged"],g["converted"],pct(g["engaged_per_view"]),pct(g["converted_per_view"]),pct(g["converted_per_engaged"])]
            if timed and dimension == "cohort":
                status = g["follow_up_status"]
                if status == "incomplete":
                    values=[g["viewed"],*["Not shown"]*5]
                values += [status.capitalize(),g["complete_at_utc"]]
            rows.append(f"<tr><th scope='row'>{escape(g['group'])}</th>" + "".join(f"<td>{escape(str(v))}</td>" for v in values) + "</tr>")
        if not rows:
            rows.append(f"<tr><td colspan='{len(headers)}'>No groups in this scope.</td></tr>")
        head="".join(f"<th scope='col'>{escape(v)}</th>" for v in headers)
        return (f"<div class='table-scroll' role='region' tabindex='0' aria-label='{escape(captions)}'>"
                f"<table><caption>{escape(captions)}</caption><thead><tr>{head}</tr>"
                f"</thead><tbody>{''.join(rows)}</tbody></table></div>")
    if timed:
        status = ("<p><strong>Observation cutoff:</strong> " + escape(report["as_of_utc"]) +
                  " inclusive. Incomplete cohorts show observed views only. Their outcomes and rates are withheld, and they are excluded from overview and acquisition totals.</p>")
    else:
        status = "<p><strong>Observation cutoff:</strong> Not supplied. Follow-up completeness is unknown; totals are observed, not final.</p>"
    q = report["quality"]
    items = "".join(f"<li>{escape(k.replace('_',' ').capitalize())}: {v}</li>"
                    for k, v in q.items() if isinstance(v, int))
    overview = next(g for g in report["groups"] if g["dimension"] == "all")
    cards = (("Viewed", overview["viewed"]), ("Engaged", overview["engaged"]),
             ("Converted", overview["converted"]),
             ("Conversion per viewed visitor", pct(overview["converted_per_view"])))
    card_html = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>"
                        for label, value in cards)
    scope = "Complete weekly cohorts only" if timed else "Observed results; follow-up completeness unknown"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>M02 Engagement Tracker</title><style>
*{{box-sizing:border-box}}
body{{font:16px/1.55 system-ui;max-width:70rem;margin:auto;padding:1rem;color:#172033;background:#f4f6fa}}
header,section,details{{padding:clamp(.8rem,3vw,1.35rem);margin:1rem 0;border:1px solid #64748b;border-radius:.75rem;background:#fff}}
h1,h2,p{{margin:.35em 0 .65em}}p{{max-width:68ch}}.muted{{color:#475569}}
a{{color:#1d4ed8}}a:hover{{text-decoration-thickness:.16em}}
:focus-visible{{outline:3px solid #1d4ed8;outline-offset:3px}}#main:focus{{outline:3px solid #1d4ed8}}
.skip{{position:absolute;left:1rem;top:-6rem;padding:.6rem;background:white}}
.skip:focus{{top:.25rem;z-index:1}}
nav ul{{padding:0;display:flex;flex-wrap:wrap;gap:.5rem 1rem;list-style:none}}
dl.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,10rem),1fr));gap:.65rem;margin:.75rem 0}}
.kpis div{{border:1px solid #64748b;border-radius:.5rem;padding:.7rem}}
.kpis dt{{color:#475569}}.kpis dd{{margin:0;font-size:1.4rem;font-weight:700;font-variant-numeric:tabular-nums}}
.table-scroll{{overflow-x:auto;max-width:100%;margin:.3rem}}
table{{width:100%;border-collapse:collapse}}
td,th{{padding:.55rem;text-align:left;border-bottom:1px solid #64748b}}
td{{font-variant-numeric:tabular-nums}}th{{background:#eaf0fc}}caption{{font-weight:700;text-align:left;padding:.5rem 0}}
summary{{cursor:pointer;font-weight:700;min-height:2.75rem;padding:.6rem 0}}
code{{overflow-wrap:anywhere}}time{{font-variant-numeric:tabular-nums}}
</style></head><body>
<a class="skip" href="#main">Skip to report</a>
<header><p class="muted">M02 · Campaign analytics</p><h1>Engagement Tracker</h1>
<p>Source: <strong>{escape(report["source_mode"])}</strong>. SQLite totals reconciled to Python.</p>{status}
<nav aria-label="Report sections"><ul><li><a href="#overview">Overview</a></li><li><a href="#channels">Channels</a></li>
<li><a href="#cohorts">Weekly cohorts</a></li><li><a href="#quality">Data quality</a></li></ul></nav></header>
<main id="main" tabindex="-1">
<section id="overview" aria-labelledby="overview-heading"><h2 id="overview-heading">Funnel overview</h2>
<p class="muted">{escape(scope)}.</p><dl class="kpis">{card_html}</dl>{table("all")}</section>
<details id="channels" open><summary>Acquisition channels</summary>{table("channel")}</details>
<details id="cohorts" open><summary>Weekly acquisition cohorts (Monday UTC)</summary>{table("cohort")}</details>
<details id="quality" open><summary>Data quality and metric definitions</summary><ul>{items}</ul>
<p>First observed view determines channel. Stages must occur in strict chronological order, up to
seven days after view. Counts are unique visitors, not events. Undefined ratios show N/A.
An as-of cutoff assesses calendar-window completeness, not whether the input truly covers every event in that window.
Results never imply causal attribution.</p>
<p>CSV SHA-256: <code>{escape(report["source_sha256"])}</code></p></details>
</main></body></html>
"""



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("out"))
    parser.add_argument("--as-of", metavar="YYYY-MM-DDTHH:MM:SSZ",
                        help="Inclusive UTC cutoff; omit incomplete cohorts from aggregate results")
    parser.add_argument("--synthetic", action="store_true", help="Label the supplied CSV as synthetic (operator attestation)")
    args = parser.parse_args(argv)
    source = args.input or Path(__file__).with_name("fixtures") / "events.csv"
    mode = ("synthetic (operator-labeled CSV)" if args.synthetic else "user-supplied CSV (authorization assumed)") if args.input else "synthetic fixture"
    try:
        report, timing = analyze(source, mode, args.as_of)
        args.output.mkdir(parents=True, exist_ok=True)
        outputs = {"report.json": json.dumps(report, indent=2) + "\n",
                   "report.html": render(report),
                   "timing.json": json.dumps(timing, indent=2) + "\n"}
        if source.resolve() in {(args.output / name).resolve() for name in outputs}:
            raise ValueError("Output path would overwrite the source")
        for name, content in outputs.items():
            (args.output / name).write_text(content, encoding="utf-8")
    except (OSError, ValueError, csv.Error, sqlite3.Error, RuntimeError) as exc:
        print(f"m02: {exc}", file=sys.stderr)
        return 2
    print(f"Report: {args.output / 'report.html'} ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
