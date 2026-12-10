"""Optional local period explorer; original M02 CLI and reports are unchanged."""
import argparse
import csv
from datetime import datetime
from html import escape
import io
import json
from pathlib import Path

import export_report
import m02

DAY = 86400
MAX_WINDOW_DAYS = 366
GROUPS = ("day", "week")
FOLLOWUP = ("1", "3", "7")


class ConfigError(ValueError):
    """An operator-facing issue in an explicit period control."""


def options(start, end, group, follow):
    def date_limit(s, label):
        try:
            return m02.parse_utc(s)
        except ValueError as exc:
            raise ConfigError(f"{label} must be a real UTC date and time (YYYY-MM-DDTHH:MM:SSZ).") from exc
    lo, hi = date_limit(start, "Start"), date_limit(end, "End")
    if not 0 < hi - lo <= MAX_WINDOW_DAYS * DAY:
        raise ConfigError("End must be after Start, at most 366 calendar days later.")
    if group not in GROUPS or follow not in FOLLOWUP:
        raise ConfigError("Select daily or Monday-week cohorts and a 1, 3 or 7-day follow-up.")
    return lo, hi, group, int(follow) * DAY


def bucket(t, group):
    return t // DAY * DAY if group == "day" else m02.cohort_start(t)


def phase(first, width, follow, lo, hi):
    # A bucket ending at the exact inclusive cutoff is fully observed at day precision.
    # Cohort members on the next boundary start a different cohort.
    if first < lo:
        return "partial-acquisition-range"
    if first + width > hi:
        return "partial-acquisition-range"
    if first + width + follow > hi:
        return "incomplete-follow-up"
    return "complete"


def stamp(t):
    return datetime.fromtimestamp(t, m02.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def metrics(dim, name, v, e, c, state, eligible_at=None):
    ans = {"dimension": dim, "group": name, "viewed": v, "engaged": e, "converted": c,
           "engaged_per_view": e/v if e is not None and v else None,
           "converted_per_view": c/v if c is not None and v else None,
           "converted_per_engaged": c/e if c is not None and e else None, "follow_up_status": state}
    if eligible_at is not None:
        ans["complete_at_utc"] = stamp(eligible_at)
    return ans


def analyze(path, mode, start, end, group, follow):
    lo, hi, group, window = options(start, end, group, follow)
    records, quality, _ = m02.read_events(path, hi)
    # Keep earlier history to determine real first-observed attribution, then select
    # only acquisition anchors in range. Never rebase an old visitor on a later view.
    visitors = {}
    for eid, uid, when, channel, event in records:
        visitors.setdefault(uid, []).append((when, eid, channel, event))
    width = (1 if group == "day" else 7) * DAY
    by_cohort, by_channel = {}, {}
    overall = [0, 0, 0]
    excluded_early = 0
    orphans = 0
    for history in visitors.values():
        ordered = sorted(history)
        anchor = next((x for x in ordered if x[3] == "view"), None)
        if anchor is None:
            orphans += 1
            continue
        when, _, channel, _ = anchor
        if when < lo:
            excluded_early += 1
            continue
        first = bucket(when, group)
        cohort = by_cohort.setdefault(first, [0, 0, 0])
        cohort[0] += 1
        if phase(first, width, window, lo, hi) != "complete":
            continue
        deadline = when + window
        engagement = next((t for t, _, _, kind in ordered if kind == "engage" and when < t <= deadline), None)
        converted = engagement is not None and any(kind == "convert" and engagement < t <= deadline
                                                     for t, _, _, kind in ordered)
        triple = (1, int(engagement is not None), int(converted))
        by_channel.setdefault(channel, [0, 0, 0])
        for sums in (overall, by_channel[channel]):
            for i, v in enumerate(triple):
                sums[i] += v
        cohort[1] += triple[1]
        cohort[2] += triple[2]
    rows = [metrics("all", "All channels", *overall, "complete-cohorts-only")]
    rows.extend(metrics("channel", key, *count, "complete-cohorts-only") for key, count in sorted(by_channel.items()))
    states = {}
    for first, count in sorted(by_cohort.items()):
        key = stamp(first)[:10]
        state = phase(first, width, window, lo, hi)
        states[key] = state
        v, e, c = count
        rows.append(metrics("cohort", key, v, e if state == "complete" else None,
                            c if state == "complete" else None, "complete" if state == "complete" else "incomplete",
                            first + width + window))
    if sum(x["viewed"] for x in rows if x["dimension"] == "cohort" and x["follow_up_status"] == "complete") != overall[0]:
        raise RuntimeError("Cohort counts did not reconcile.")
    # The accepted-input parser is reused; its counts still describe all rows
    # up to observation end, including the historical attribution lookback.
    counts = ("malformed_rows", "missing_field_rows", "invalid_value_rows", "duplicate_rows",
              "conflicting_rows", "accepted_events", "after_cutoff_rows")
    if sum(quality[k] for k in counts) != quality["input_rows"]:
        raise RuntimeError("Input row counts did not reconcile.")
    quality["visitors_without_view"] = orphans
    period = {"start_utc": start, "end_utc_inclusive": end, "cohort_period": group,
              "follow_up_days": window//DAY, "excluded_pre_start_first_views": excluded_early,
              "complete_cohort_count": sum(s == "complete" for s in states.values()), "cohort_states": states,
              "observation_note": "Calendar completeness assumes the input has full source coverage; unknown source gaps are not measured zero."}
    return {"groups": rows, "quality": quality, "source_mode": mode, "as_of_utc": end}, period


def aggregate(report, period):
    export = export_report.safe_export(report)
    export["format"] = "m02-period-aggregate-v1"
    export["aggregate_scope"] = {"day": "complete daily cohorts only",
                                 "week": "complete weekly cohorts only"}[period["cohort_period"]]
    export["period"] = period
    return json.dumps(export, indent=2, allow_nan=False, ensure_ascii=True) + "\n"


def markup(report, period):
    labels = {"complete": "Complete", "partial-acquisition-range": "Partial acquisition range",
              "incomplete-follow-up": "Incomplete follow-up", "complete-cohorts-only": "Complete cohorts only"}
    rows = []
    links = []
    complete = period["complete_cohort_count"]
    observed = len(period["cohort_states"])
    total = next(x for x in report["groups"] if x["dimension"] == "all")
    stage_labels = ("Viewed", "Engaged", "Converted")
    stage_keys = ("viewed", "engaged", "converted")

    def display(v, missing="Not shown"):
        return f"{v:,}" if v is not None else missing

    cards = "".join(f'<div><dt>{label}</dt><dd>{display(total[key]) if complete else "Not available"}</dd></div>'
                    for label, key in zip(stage_labels, stage_keys))
    coverage = f"{complete:,} of {observed:,} observed cohorts complete."
    if not complete:
        coverage += " No complete observed cohorts in this selection. Complete-cohort totals are unavailable, not measured zeros."
    else:
        coverage += " Only complete cohorts contribute to these totals."

    for x in report["groups"]:
        key = x["group"]
        esc = escape(key)
        cohort = x["dimension"] == "cohort"
        if cohort:
            links.append(f'<li><a href="#cohort-{esc}">{esc}</a></li>')
        ident = ' id="cohort-' + esc + '" tabindex="-1"' if cohort else ""
        row_status = period["cohort_states"].get(key, "complete-cohorts-only") if cohort else "complete-cohorts-only"
        vals = [x[k] for k in stage_keys]
        if not complete and x["dimension"] == "all":
            cells = "<td>Not available</td>" * len(stage_keys)
        else:
            cells = "".join(f'<td>{display(v)}</td>' for v in vals)
        rows.append(f'<tr{ident}><td>{x["dimension"].title()}</td><th scope="row">{esc}</th>{cells}<td>{labels[row_status]}</td></tr>')

    nav = (f'<details class="cohort-nav"><summary>Jump to a cohort ({observed:,})</summary>'
           f'<nav aria-label="Jump to cohort"><ul>{"".join(links)}</ul></nav></details>') if links else ""
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>M02 period explorer results</title><style>
body{{font:1rem/1.5 system-ui;color:#172033;background:#fff;margin:1rem auto;padding:0 1rem;max-width:60rem}}
h1{{font-size:clamp(1.45rem,4vw,2rem);line-height:1.15;margin:0 0 .7rem}}
h2{{font-size:1.05rem;margin:0 0 .4rem}}
.overview{{padding:.75rem .8rem;background:#f3f7fc;border:1px solid #b5c4d7;border-radius:.6rem}}
.totals{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.45rem;margin:0}}
.totals dt{{font-size:.875rem;font-weight:700}}
.totals dd{{overflow-wrap:anywhere;font-size:clamp(.875rem,3.8vw,1.55rem);font-weight:750;line-height:1.2;margin:.12rem 0 0;font-variant-numeric:tabular-nums}}
.overview p{{margin:.55rem 0 0;font-size:.9rem}}
.period{{overflow-wrap:anywhere}}
.cohort-nav{{margin:.75rem 0;padding:.4rem .6rem;border:1px solid #b5c4d7;border-radius:.4rem}}
.cohort-nav summary{{cursor:pointer;min-height:2.25rem;padding:.35rem 0;box-sizing:border-box}}
.cohort-nav ul{{display:flex;flex-wrap:wrap;gap:.4rem .8rem;padding:0;margin:.15rem 0 .5rem;list-style:none}}
.cohort-nav a{{display:inline-block;padding:.25rem 0}}
table{{border-collapse:collapse}}td,th{{text-align:left;padding:.5rem;border-bottom:1px solid #64748b}}
.scroll{{overflow:auto;max-width:100%}}:focus-visible{{outline:3px solid #1d4ed8}}:target{{outline:3px solid #1d4ed8}}
@media(max-width:340px){{.totals{{gap:.3rem}}.overview{{padding:.6rem}}}}
</style>
<main><h1>Campaign period explorer</h1>
<section class="overview" aria-labelledby="period-overview-title" aria-describedby="cohort-coverage">
<h2 id="period-overview-title">Complete-cohort overview</h2><dl class="totals">{cards}</dl>
<p id="cohort-coverage">{coverage}</p></section>
<p class="period">{period["start_utc"]} through {period["end_utc_inclusive"]} inclusive UTC · {period["cohort_period"]} cohorts · {period["follow_up_days"]}-day follow-up.</p>
<p><a href="/explore">Change period or cohort settings</a></p>
{nav}
<div class="scroll" role="region" tabindex="0" aria-label="Funnel comparison"><table><caption>Funnel stages and observation status</caption>
<thead><tr>{"".join(f'<th scope="col">{k}</th>' for k in ("Dimension","Group","Viewed","Engaged","Converted","Status"))}</tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<p>{escape(period["observation_note"])}</p>
<p>Earlier first-view records still anchor attribution; {period["excluded_pre_start_first_views"]} visitors with earlier first views are excluded.</p>
<p>Channel names appear only in this local view. The aggregate export excludes them, all source rows and IDs.</p></main></html>'''

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--group", choices=GROUPS, required=True)
    p.add_argument("--follow-up-days", choices=FOLLOWUP, required=True)
    p.add_argument("--format", choices=("json", "html"), default="json")
    a = p.parse_args(argv)
    try:
        source = a.input or (Path(__file__).resolve().parent / "fixtures/events.csv")
        mode = "local user-supplied CSV (authorization assumed)" if a.input else "synthetic fixture"
        if source.is_symlink() or not source.is_file():
            raise ConfigError("Choose a regular authorized CSV file.")
        r, period = analyze(source, mode, a.start, a.end, a.group, a.follow_up_days)
        print(aggregate(r, period) if a.format == "json" else markup(r, period), end="")
    except (ConfigError, OSError, ValueError, csv.Error, RuntimeError) as exc:
        p.exit(2, f"M02 explorer: {exc}\n")


if __name__ == "__main__":
    main()
