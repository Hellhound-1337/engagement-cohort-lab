"""Bounded, local funnel computation. Historical M02 definitions remain unchanged."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import json
import sqlite3

import m02

DAY = 86400
MAX_ROWS = 40_000
NAME_LIMIT = 256
DEFAULT = {"start":"2026-11-02", "through":"2026-11-15", "observed":"2026-11-23",
           "group":"week", "follow":"7", "steps":"visit,trial,purchase",
           "return_event":"return_visit"}
COUNT_FIELDS = ("input_rows", "malformed_rows", "missing_field_rows", "invalid_value_rows",
                "duplicate_rows", "conflicting_rows", "accepted_events", "after_cutoff_rows")


class JourneyError(ValueError):
    """A safe, operator-facing configuration problem."""


def config(fields):
    try:
        lo, through, observed = (m02.parse_utc(fields[k] + "T00:00:00Z")
                                 for k in ("start", "through", "observed"))
    except ValueError as exc:
        raise JourneyError("Enter valid UTC dates for both acquisition bounds and observation end.") from exc
    stop, cutoff = through + DAY, observed + DAY - 1
    if not lo < stop <= cutoff + 1 or cutoff - lo >= 366 * DAY:
        raise JourneyError("Order the acquisition and observation dates within 366 days.")
    steps = tuple(x.strip() for x in fields["steps"].split(","))
    if not 2 <= len(steps) <= 5 or len(set(steps)) != len(steps) or not all(m02.KEY.fullmatch(s) for s in steps):
        raise JourneyError("Enter 2 to 5 different event names separated by commas, without spaces within a name.")
    group, follow, activity = (fields[k] for k in ("group", "follow", "return_event"))
    if group not in ("day", "week") or follow not in ("1", "3", "7", "14", "28"):
        raise JourneyError("Choose a cohort period and follow-up using the listed options.")
    if not m02.KEY.fullmatch(activity):
        raise JourneyError("Enter one valid retention event name.")
    return lo, stop, cutoff, steps, group, int(follow), activity


def day(t):
    return datetime.fromtimestamp(t, m02.UTC).date().isoformat()


def summarize(data):
    return [{"step": i + 1, "users": n, "share_of_start": round(n/data[0],6) if data[0] else None,
             "share_of_prior": round(n/data[i-1],6) if i and data[i-1] else None}
            for i, n in enumerate(data)] if data is not None else None


def retention(data):
    return {"eligible_users": data[0], "returned_users": data[1],
            "rate": round(data[1]/data[0],6) if data[0] else None}


def sql_counts(records, steps, lo, stop, cutoff, group, follow, channel=None, cohort_timestamp=None):
    """Independent relational funnel reconstruction over the same accepted records."""
    width = DAY if group == "day" else 7 * DAY
    # Unix epoch is Thursday. Restrict week buckets to Monday UTC.
    anchor = "a.t - a.t % 86400" if group == "day" else "a.t - (a.t + 259200) % 604800"
    queries = [f"""a AS (SELECT u,t,channel,ROW_NUMBER() OVER (PARTITION BY u ORDER BY t,id) as n FROM e WHERE stage=?),
      s0 AS (SELECT u,t,t AS prev FROM a WHERE n=1 AND t>=? AND t<?
      AND ({anchor})>=? AND ({anchor})+?<=? AND t+?<=?
      AND (? IS NULL OR a.channel=?) AND (? IS NULL OR ({anchor})=?))"""]
    params = [steps[0], lo, stop, lo, width, stop, follow * DAY, cutoff, channel, channel, cohort_timestamp, cohort_timestamp]
    for i, stage in enumerate(steps[1:], 1):
        queries.append(f"s{i} AS (SELECT u,t,(SELECT MIN(e.t) FROM e WHERE e.u=s{i-1}.u "
                       f"AND e.stage=? AND e.t> s{i-1}.prev AND e.t<=s{i-1}.t+?) AS prev FROM s{i-1})")
        params.extend((stage, follow * DAY))
    totals = ",".join(f"(SELECT COUNT(prev) FROM s{i})" for i in range(len(steps)))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE e (id TEXT,u TEXT,t INT,channel TEXT,stage TEXT)")
        db.executemany("INSERT INTO e VALUES (?,?,?,?,?)", records)
        db.execute("CREATE INDEX event_search ON e(u,stage,t)")
        return list(db.execute("WITH " + ",".join(queries) + " SELECT " + totals, params).fetchone())


def analyze(path, mode, fields):
    lo, stop, cutoff, steps, group, follow, activity = config(fields)
    channel_filter = fields.get("channel_filter","").strip().casefold()
    if channel_filter and not m02.KEY.fullmatch(channel_filter):
        raise JourneyError("Use a valid exact first-event channel code, or leave it blank.")
    scope_day=fields.get("cohort_date","")
    scope_bucket=None
    if scope_day:
        try:
            scope_bucket=m02.parse_utc(scope_day+"T00:00:00Z")
        except ValueError:
            raise JourneyError("The cohort selection must be a valid UTC date.") from None
        if ((group=="week" and m02.cohort_start(scope_bucket)!=scope_bucket)
             or scope_bucket>=stop or scope_bucket+(DAY if group=="day" else 7*DAY)<=lo):
            raise JourneyError("Choose a cohort date overlapping the acquisition range. Weekly cohorts start Monday UTC.")
    records, quality, _ = m02.read_events(path, cutoff, custom_names=True)
    if quality["input_rows"] > MAX_ROWS:
        raise JourneyError("This import exceeds the 40,000-row limit.")
    if not records:
        raise JourneyError("No eligible events were accepted at this cutoff. Check the schema and dates.")
    if sum(quality[k] for k in COUNT_FIELDS[1:]) != quality["input_rows"]:
        raise RuntimeError("Input accounting failed.")
    names = {r[4] for r in records}
    if len(names) > NAME_LIMIT:
        raise JourneyError("Too many distinct event names. Keep at most 256 event types per import.")
    # A missing later step is exposed, not rejected: zero with eligible exposures is meaningful.
    if steps[0] not in names:
        raise JourneyError("The first funnel event does not exist in the accepted data.")
    people = defaultdict(list)
    for eid, uid, when, channel, kind in records:
        people[uid].append((when, eid, channel, kind))
    width = DAY if group == "day" else 7 * DAY
    totals = [0] * len(steps)
    cohorts = {}
    channels = defaultdict(lambda: [0] * len(steps))
    old, no_anchor, immature = 0, 0, 0
    sessions = 0
    excluded_scope = 0
    for ordered in people.values():
        ordered.sort()
        lookup = defaultdict(list)
        last = None
        for t, _, _, name in ordered:
            lookup[name].append(t)
            if lo <= t < stop and (last is None or t - last >= 1800):
                sessions += 1
            last = t
        anchor = next((row for row in ordered if row[3] == steps[0]), None)
        if anchor is None:
            no_anchor += 1
            continue
        first, _, channel, _ = anchor
        if first < lo:
            old += 1
        if not lo <= first < stop:
            continue
        bucket = first // DAY * DAY if group == "day" else m02.cohort_start(first)
        if (channel_filter and channel!=channel_filter) or (scope_bucket is not None and bucket!=scope_bucket):
            excluded_scope += 1
            continue
        cohort = cohorts.setdefault(bucket, {"observed_users": 0, "counts": [0] * len(steps),
                                             "retention": {n: [0,0] for n in (1,3,7,14,28)}})
        cohort["observed_users"] += 1
        full_bucket = lo <= bucket and bucket + width <= stop
        for n, pair in cohort["retention"].items():
            lower, upper = first + n*DAY, first + (n+1)*DAY
            if full_bucket and upper - 1 <= cutoff:
                pair[0] += 1
                points = lookup[activity]
                i = bisect_right(points, lower - 1)
                pair[1] += int(i < len(points) and points[i] < upper)
        deadline = first + follow*DAY
        if not full_bucket or deadline > cutoff:
            immature += 1
            continue
        prev, reached = first, 1
        for name in steps[1:]:
            points = lookup[name]
            i = bisect_right(points, prev)
            if i == len(points) or points[i] > deadline:
                break
            prev, reached = points[i], reached + 1
        for i in range(reached):
            totals[i] += 1
            cohort["counts"][i] += 1
            channels[channel][i] += 1
    if sql_counts(records, steps, lo, stop, cutoff, group, follow, channel_filter or None, scope_bucket) != totals:
        raise RuntimeError("Python and SQLite funnel counts did not reconcile.")
    quality.update({"users_with_pre_window_anchor": old, "users_without_anchor": no_anchor,
                    "excluded_partial_or_immature_users": immature})
    if channel_filter or scope_bucket is not None:
        quality["acquisition_anchors_outside_drilldown"] = excluded_scope
    # Raw filter value is present only in the current local rendering.
    filter_scope={"channel_restricted":bool(channel_filter),"cohort_date":scope_day or None}
    buckets = [{"cohort_utc": day(t), "observed_users": values["observed_users"],
                "funnel": summarize(values["counts"] if values["counts"][0] else None),
                "retention": {str(n): retention(pair) for n, pair in values["retention"].items()}}
               for t, values in sorted(cohorts.items())]
    return {"schema":"m02.journey.aggregate.v1", "source":mode,
            "dates":{"acquisition_start":fields["start"], "acquisition_through":fields["through"],
                     "observed_through":fields["observed"], "first_accepted_date":day(min(r[2] for r in records)),
                     "last_accepted_date": day(max(r[2] for r in records))},
            "cohort_period":group, "follow_up_days":follow, "funnel":summarize(totals if totals[0] else None),
            "cohorts":buckets, "quality":quality, "acquisition_window_session_starts":sessions,
            "acquisition_window_events":sum(lo <= r[2] < stop for r in records),
            "sql_reconciliation":"matched", "scope":filter_scope, "local_only":{"step_names":steps, "retention_event":activity,
                "channel_filter":channel_filter,
                "acquisition_window_active_users":len({r[1] for r in records if lo <= r[2] < stop}),
                "channel_funnel":{k:summarize(nums) for k,nums in sorted(channels.items())[:30]},
                "channel_count":len(channels), "missing_step_count":sum(s not in names for s in steps)}}


def aggregate(report):
    safe = {k:v for k,v in report.items() if k != "local_only"}
    return json.dumps(safe, indent=2, allow_nan=False) + "\n"
