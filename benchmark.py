"""Deterministic 30k-event workload; seven timed rounds after one warm-up."""
import json
from pathlib import Path
import platform
import sqlite3
from statistics import median
from time import perf_counter
from m02 import sql_report, reference_report

RECORDS = [(f"e{i}-{j}", f"v{i}", 1793610000 + (i % 21) * 86400 + 60*j,
            ["email", "organic", "social"][i % 3], ["view", "engage", "convert"][j])
           for i in range(10000) for j in range(3)]


def timed(func):
    func(RECORDS)
    samples = []
    for _ in range(7):
        started = perf_counter()
        result = func(RECORDS)
        samples.append(round((perf_counter() - started) * 1000, 3))
    return result, samples


sql, sql_times = timed(sql_report)
baseline, baseline_times = timed(reference_report)
assert sql == baseline and sql[0] == ("all", "All channels", 10000, 10000, 10000)
out = dict(records=len(RECORDS), visitors=10000, fixture="synthetic ordered 1:1:1 benchmark",
           method="wall-clock; in-memory setup/insertion included for SQLite; no file I/O",
           rounds=7, sql_ms=sql_times, sql_median_ms=median(sql_times),
           python_ms=baseline_times, python_median_ms=median(baseline_times),
           python=platform.python_version(), sqlite=sqlite3.sqlite_version,
           environment=platform.platform(), reconciled=True, production_slo_claim=False)
path = Path("evidence/benchmark.json")
path.parent.mkdir(exist_ok=True)
path.write_text(json.dumps(out, indent=2) + "\n")
print(path.read_text(), end="")
