"""Loopback-only M02 browser app. Analytics and CSV validation reuse m02.py."""
import argparse
import csv
import io
import json
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs

import m02
import export_report
import explore_m02
import journey
import journey_view
import journey_scenarios
import dataset_import
import purchase_view

CSV_LIMIT = 512 * 1024
REQUEST_LIMIT = 1_600_000  # includes bounded URL-form escaping
ROOT = Path(__file__).resolve().parent
FIXTURES = {"fixture": ROOT / "fixtures" / "events.csv",
            "campaign": ROOT / "fixtures" / "r043" / "synthetic-campaign.csv"}
JOURNEY_DEMO = ROOT / "fixtures" / "forge-journey.csv"
SCRIPT = b"""'use strict';
const pick = document.querySelector('#pick'), input = document.querySelector('#events'),
      kind = document.querySelector('#data'), notice = document.querySelector('#file-status'),
      extra = document.querySelector('#upload-controls');
extra.hidden = false;
pick.addEventListener('change', async () => {
  const file = pick.files[0];
  if (!file) return;
  const choose = file;
  kind.value = 'custom';
  input.value = '';
  if (file.size > 524288) { notice.textContent = 'That file is too large. Choose a CSV no larger than 512 KiB.'; return; }
  try {
    const text = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
    if (pick.files[0] !== choose) return;
    input.value = text;
    notice.textContent = 'CSV loaded into the text field. Choose Analyze or a download to run locally.';
  } catch (_) { notice.textContent = 'Could not read this as UTF-8 text.'; }
});
"""
STYLE = """*{box-sizing:border-box}body{font:1rem/1.55 system-ui;color:#172033;background:#f4f6fa;max-width:46rem;margin:2rem auto;padding:0 1rem}
main{background:white;padding:clamp(1rem,4vw,2rem);border:1px solid #64748b;border-radius:.75rem}
label{display:block;font-weight:700;margin-top:1rem}a{color:#1d4ed8}
select,textarea,input{font:inherit;max-width:100%;border:1px solid #64748b;border-radius:.3rem;padding:.5rem}
textarea{width:100%;font-family:monospace}
#csv-header,#file-status,.error{overflow-wrap:anywhere}
input[type=file]{display:block;width:100%;max-width:26rem;min-width:0}
button{max-width:100%;white-space:normal;overflow-wrap:anywhere;margin-top:1rem;padding:.7rem 1.1rem;color:white;background:#1d4ed8;
font:inherit;font-weight:700;border:0;border-radius:.35rem}
:focus-visible{outline:3px solid #1d4ed8;outline-offset:3px}.assist{color:#475569}.error{border-left:.35rem solid #991b1b;padding:.6rem;color:#991b1b}
"""
POLICY = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
          "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")

class InvalidCutoff(ValueError):
    """The supplied observation cutoff is not a supported UTC timestamp."""


def form(error="", mode="fixture", cutoff="", *, cutoff_invalid=False):
    error_id = ' id="cutoff-error"' if cutoff_invalid else ""
    error_box = f'<p class="error" role="alert"{error_id}>{escape(error)}</p>' if error else ""
    cutoff_description = "cutoff-note cutoff-error" if cutoff_invalid else "cutoff-note"
    cutoff_state = ' aria-invalid="true"' if cutoff_invalid else ""
    names = {"fixture":"Small synthetic fixture", "campaign":"Larger synthetic campaign", "custom":"My CSV"}
    options = "".join(f'<option value="{key}"{" selected" if key==mode else ""}>{label}</option>'
                      for key,label in names.items())
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>M02 local analytics</title>
<style>{STYLE}</style><script src="/app.js" defer></script></head><body>
<main><p class="assist">M02 · Engagement analytics</p><h1>Analyze a campaign funnel</h1>
<p><a href="/journey"><strong>Open the configurable journey workspace</strong></a> for custom funnel stages and measured cohort retention. <a href="/datasets">Import first-party or GA4-shaped event CSVs</a>. <a href="/purchases">Historical repeat purchase study (UCI)</a>.</p>
<p>Run the view, engagement and conversion report on this computer. Export coverage and causal attribution are not inferred.</p><p><a href="/explore">Explore another date range, cohort period, or follow-up</a></p>{error_box}
<form action="/analyze" method="post" accept-charset="UTF-8">
<label for="data">Dataset</label><select id="data" name="mode">{options}</select>
<div id="upload-controls" hidden><label for="pick">Load a CSV into the field</label>
<input type="file" id="pick" accept=".csv,text/csv" aria-describedby="file-status">
<p id="file-status" role="status"></p></div>
<label for="events">CSV text for “My CSV”</label>
<p class="assist" id="csv-note">Paste UTF-8 CSV or use the file picker. Maximum 512 KiB.
Header: <code id="csv-header">event_id,<wbr>visitor_id,<wbr>occurred_at,<wbr>channel,<wbr>event</code>. Use authorized data only.</p>
<textarea id="events" name="events" rows="5" aria-describedby="csv-note" spellcheck="false"></textarea>
<label for="cutoff">Observation cutoff (optional)</label>
<p class="assist" id="cutoff-note">Inclusive UTC, e.g. 2026-11-30T00:00:00Z. Incomplete weekly cohorts are omitted from overview totals.</p>
<input type="text" id="cutoff" name="cutoff" value="{escape(cutoff)}" placeholder="YYYY-MM-DDTHH:MM:SSZ"
maxlength="20" aria-describedby="{cutoff_description}"{cutoff_state} autocomplete="off"><br><button type="submit" name="output" value="html">Analyze</button>
<button type="submit" name="output" value="json">Download aggregate JSON</button>
<button type="submit" name="output" value="csv">Download aggregate CSV</button>
<p class="assist">Downloads contain only overall and weekly cohort aggregates, not channel labels, source fingerprints, event rows or visitor IDs. Share aggregate files only with authorized recipients.</p>
</form><p class="assist">The app sends nothing externally. Uploaded text is read in memory, not saved by the app. A chosen download is saved only by your browser.</p>
</main></body></html>"""

def analyze(fields):
    mode, cutoff, data = (fields[k] for k in ("mode", "cutoff", "events"))
    if cutoff:
        try:
            m02.parse_utc(cutoff)
        except ValueError as exc:
            raise InvalidCutoff(
                "Enter a real UTC date and time in YYYY-MM-DDTHH:MM:SSZ format (1970–2099), or leave the cutoff blank."
            ) from exc
    if mode in FIXTURES:
        return m02.analyze(FIXTURES[mode], "synthetic fixture", cutoff or None)[0]
    blob = data.encode("utf-8")
    if not blob:
        raise ValueError("Paste a CSV or choose the file first.")
    if len(blob) > CSV_LIMIT:
        raise ValueError("CSV is larger than 512 KiB.")
    return m02.analyze(MemoryCSV(blob), "local user-supplied CSV (authorization assumed)", cutoff or None)[0]


class MemoryCSV:
    def __init__(self, blob):
        self.blob = blob

    def open(self, mode):
        if mode != "rb":
            raise ValueError("Expected a binary in-memory CSV reader.")
        return io.BytesIO(self.blob)


def explore_form(error="", remembered=None):
    v = remembered or {}
    opt = lambda values, key: "".join(
        f'<option value="{k}"{" selected" if v.get(key)==k else ""}>{label}</option>' for k,label in values)
    datasets = opt((("fixture","Small synthetic fixture"),("campaign","Larger synthetic campaign"),
                    ("custom","My authorized CSV")), "mode")
    groups = opt((("day","Daily UTC"),("week","Monday UTC week")), "group")
    follow = opt(((x, x+" day"+("" if x=="1" else "s")) for x in explore_m02.FOLLOWUP), "follow")
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>M02 optional period explorer</title><style>{STYLE}</style><script src="/app.js" defer></script>
<main><p><a href="/">Return to the original funnel</a></p><h1>Explore a campaign period</h1>
<p>Choose a first-view acquisition range and follow-up. End is inclusive UTC and sets the observation cutoff.
Complete outcomes require an entire cohort plus its follow-up; input coverage itself is not inferred.</p>
{f'<p role="alert" class="error">{escape(error)}</p>' if error else ""}
<form action="/explore" method="post" accept-charset="UTF-8">
<label for="data">Dataset</label><select id="data" name="mode">{datasets}</select>
<div id="upload-controls" hidden><label for="pick">Load an authorized CSV</label>
<input type="file" id="pick" accept=".csv,text/csv" aria-describedby="file-status"><p id="file-status" role="status"></p></div>
<label for="events">CSV text for “My authorized CSV”</label>
<p id="csv-note" class="assist">UTF-8, up to 512 KiB. Header: <code id="csv-header">event_id,<wbr>visitor_id,<wbr>occurred_at,<wbr>channel,<wbr>event</code>. Include legitimate earlier history to anchor first views. Text is never retained on error.</p>
<textarea id="events" name="events" aria-describedby="csv-note" rows="5" spellcheck="false"></textarea>
<p id="period-note" class="assist">Format: YYYY-MM-DDTHH:MM:SSZ, at most 366 days apart. Use dates within your chosen data.</p>
<label for="start">Acquisition start (inclusive UTC)</label>
<input id="start" name="start" required maxlength="20" autocomplete="off" aria-describedby="period-note" value="{escape(v.get("start",""))}">
<label for="end">Observation end (inclusive UTC)</label>
<input id="end" name="end" required maxlength="20" autocomplete="off" aria-describedby="period-note" value="{escape(v.get("end",""))}">
<label for="group">Cohort period</label><select id="group" name="group">{groups}</select>
<label for="follow">Follow-up from first view</label><select id="follow" name="follow">{follow}</select><br>
<button type="submit" name="output" value="html">Explore funnel</button>
<button type="submit" name="output" value="json">Download aggregate JSON</button>
</form></main></html>'''


def collect_explore(fields):
    mode = fields["mode"]
    if mode in FIXTURES:
        data, source = FIXTURES[mode], "synthetic fixture"
    else:
        if not fields["events"].strip():
            raise explore_m02.ConfigError("Choose or paste an authorized CSV first.")
        data = MemoryCSV(fields["events"].encode("utf-8"))
        source = "local user-supplied CSV (authorization assumed)"
    return explore_m02.analyze(data, source, fields["start"], fields["end"], fields["group"], fields["follow"])

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.request.settimeout(8)
    def log_message(self, *_args):
        pass
    def reply(self, status, html, mime="text/html; charset=utf-8", filename=None):
        body=html if isinstance(html,bytes) else html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",len(body))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy",POLICY)
        self.send_header("Referrer-Policy","same-origin")
        if filename is not None:
            self.send_header("Content-Disposition",f'attachment; filename="{filename}"')
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers();self.wfile.write(body)
    def trusted(self):
        host=f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [host]:
            self.reply(403, "Use the exact localhost URL shown in the terminal.")
            return False
        origin=self.headers.get_all("Origin") or []
        if origin not in ([],[f"http://{host}"]) or self.headers.get("Sec-Fetch-Site")=="cross-site":
            self.reply(403,"Cross-origin requests are not accepted.")
            return False
        return True
    def do_GET(self):
        if not self.trusted():return
        if self.path=="/":self.reply(200,form())
        elif self.path=="/explore":self.reply(200,explore_form())
        elif self.path=="/journey":self.reply(200,journey_view.form())
        elif self.path=="/datasets":self.reply(200,dataset_import.form())
        elif self.path=="/purchases":purchase_view.show(self)
        elif self.path=="/purchases.js":self.reply(200,purchase_view.FOCUS_JS,"text/javascript; charset=utf-8")
        elif self.path=="/datasets.js":self.reply(200,dataset_import.SCRIPT,"text/javascript; charset=utf-8")
        elif self.path=="/scenarios":self.reply(200,journey_scenarios.form())
        elif self.path=="/scenarios.js":self.reply(200,journey_scenarios.SCRIPT,"text/javascript; charset=utf-8")
        elif self.path=="/app.js":self.reply(200,SCRIPT,"text/javascript; charset=utf-8")
        else:self.reply(404,form("Page not found."))
    def do_POST(self):
        if not self.trusted():return
        if self.path not in ("/analyze","/explore","/journey","/scenarios","/datasets","/purchases"):
            self.reply(404,form("Page not found."));return
        if (self.headers.get_content_type()!="application/x-www-form-urlencoded" or
                self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding")):
            self.reply(415,form("Submit the local dataset form."));return
        sizes=self.headers.get_all("Content-Length") or []
        if len(sizes)!=1 or not sizes[0].isascii() or not sizes[0].isdigit() or len(sizes[0])>8:
            self.reply(400,form("Invalid request size."));return
        length=int(sizes[0])
        if length>REQUEST_LIMIT:
            self.reply(413,form("Request is larger than the local form limit."));return
        if self.path=="/purchases":
            purchase_view.serve(self,length);return
        if self.path=="/datasets":
            dataset_import.serve(self,length);return
        if self.path=="/scenarios":
            self.post_scenarios(length);return
        if self.path=="/journey":
            self.post_journey(length)
            return
        if self.path=="/explore":
            self.post_explore(length)
            return
        try:
            body=self.rfile.read(length)
            if len(body)!=length: raise ValueError("Incomplete form.")
            parsed=parse_qs(body.decode("ascii"),keep_blank_values=True,max_num_fields=4,strict_parsing=True,
                            encoding="utf-8",errors="strict")
            needed={"mode","cutoff","events"}
            if set(parsed) not in (needed,needed|{"output"}) or any(len(v)!=1 for v in parsed.values()):
                raise ValueError("Missing or duplicate form field.")
            fields={k:v[0] for k,v in parsed.items()}
            output=fields.get("output","html")
            if fields["mode"] not in (*FIXTURES,"custom") or len(fields["cutoff"])>20 or output not in ("html","json","csv"):
                raise ValueError("Invalid dataset or cutoff.")
            if len(fields["events"].encode("utf-8"))>CSV_LIMIT:
                self.reply(413,form("CSV is larger than 512 KiB.",fields["mode"],fields["cutoff"]));return
        except (UnicodeError,ValueError):
            self.reply(400,form("Could not parse the dataset form."));return
        except (TimeoutError, OSError):
            return
        if fields["mode"]=="custom" and not fields["events"].strip():
            self.reply(422,form("Paste a CSV or choose the file first.","custom",fields["cutoff"]));return
        try:
            r=analyze(fields)
        except InvalidCutoff as exc:
            self.reply(422,form(str(exc),fields["mode"],fields["cutoff"],cutoff_invalid=True));return
        except (UnicodeError,ValueError,csv.Error):
            self.reply(422,form("Check the CSV header, UTF-8 encoding, and the optional UTC cutoff.",
                                fields["mode"],fields["cutoff"]));return
        except (OSError,sqlite3.Error,RuntimeError):
            self.reply(500,form("The local analysis could not complete; no results were reported."));return
        if output!="html":
            try:
                body,mime,name=export_report.attachment(r,output)
            except (KeyError,TypeError,ValueError):
                self.reply(500,form("Could not construct the aggregate export; no file was sent."))
                return
            self.reply(200,body,mime,name)
            return
        result=m02.render(r).replace("<header>",'<header><p><a href="/">Analyze another dataset</a></p>',1)
        self.reply(200,result)

    def post_journey(self, length):
        needed = set(journey.DEFAULT) | {"mode", "events", "output"}
        optional = {"channel_filter","cohort_date"}
        limits = {"channel_filter":64, "cohort_date":10,"start":10, "through":10, "observed":10, "group":4,
                  "follow":2, "steps":330, "return_event":64}
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete request.")
            parsed = parse_qs(body.decode("ascii"), keep_blank_values=True, max_num_fields=len(needed|optional),
                              strict_parsing=True, encoding="utf-8", errors="strict")
            if not needed<=set(parsed)<=needed|optional or any(len(v) != 1 for v in parsed.values()):
                raise ValueError("Invalid form.")
            fields = {"channel_filter":"","cohort_date":"", **{k:v[0] for k,v in parsed.items()}}
            if (any(len(fields[k]) > n for k,n in limits.items())
                or fields["mode"] not in ("journey-demo","custom") or fields["output"] not in ("html","json","scenario")):
                raise ValueError("Invalid fields.")
        except (ValueError, UnicodeError):
            self.reply(400, journey_view.form("Use the supplied controls; each field is bounded."))
            return
        except (TimeoutError, OSError):
            return
        blob = fields["events"].encode("utf-8")
        if len(blob) > CSV_LIMIT:
            self.reply(413, journey_view.form("CSV is larger than 512 KiB."))
            return
        # No uploaded CSV, event names, or other user-entered values are echoed on error.
        mode = fields["mode"]
        if mode != "custom" and blob.strip():
            self.reply(422, journey_view.form("Choose My authorized CSV before pasting events. The fictional example was not run."))
            return
        if mode == "custom" and not blob.strip():
            self.reply(422, journey_view.form("Choose or paste an authorized CSV first.", {"mode":"custom"}))
            return
        path = JOURNEY_DEMO if mode == "journey-demo" else MemoryCSV(blob)
        source = "Fresh fictional campaign" if mode == "journey-demo" else "Authorized local CSV (operator supplied)"
        try:
            report = journey.analyze(path, source, fields)
            if fields["output"] == "json":
                self.reply(200, journey.aggregate(report), "application/json; charset=utf-8", "M02-journey-aggregates.json")
            elif fields["output"] == "scenario":
                out=journey_scenarios.packet(report,mode)
                self.reply(200,json.dumps(out,indent=2,allow_nan=False)+"\n","application/json; charset=utf-8","M02-journey-scenario.json")
            else:
                self.reply(200, journey_view.markup(report))
        except journey.JourneyError as exc:
            self.reply(422, journey_view.form(str(exc), {"mode":mode}))
        except (UnicodeError, ValueError, csv.Error):
            self.reply(422, journey_view.form("Check the UTF-8 CSV schema, size and row syntax, then reload.", {"mode":mode}))
        except (OSError, sqlite3.Error, RuntimeError):
            self.reply(500, journey_view.form("The local analysis could not complete; no results were reported."))

    def post_scenarios(self,length):
        if length>6*journey_scenarios.MAX_BYTES+1024:
            self.reply(413,journey_scenarios.form("Scenario form exceeds its size limit."))
            return
        try:
            raw=self.rfile.read(length)
            if len(raw)!=length:raise ValueError("Incomplete scenario form.")
            p=parse_qs(raw.decode("ascii"),keep_blank_values=True,max_num_fields=4,strict_parsing=True,errors="strict")
            if set(p)!={"baseline","challenger","compatible","output"} or any(len(v)!=1 for v in p.values()):
                raise ValueError("Select both snapshots and confirm matching metric definitions.")
            if p["compatible"]!=["yes"] or p["output"][0] not in ("html","json"):
                raise ValueError("Confirm compatible definitions and select one output.")
            a=journey_scenarios.load(p["baseline"][0]);b=journey_scenarios.load(p["challenger"][0])
            out=journey_scenarios.compare(a,b)
        except (ValueError,TypeError,UnicodeError,RecursionError):
            self.reply(422,journey_scenarios.form("Could not compare. Check snapshot integrity, source class, cohort basis, funnel length and follow-up. Reload both snapshots."))
            return
        except (OSError,TimeoutError):
            return
        if p["output"]==["json"]:
            self.reply(200,json.dumps(out,indent=2,allow_nan=False)+"\n","application/json; charset=utf-8","M02-journey-comparison.json")
        else:
            self.reply(200,journey_scenarios.markup(out))

    def post_explore(self, length):
        # Shares the base Host, Origin, Content-Type, request size and socket
        # timeout gates. Its controls have a distinct fixed field allowlist.
        needed = {"mode", "events", "start", "end", "group", "follow", "output"}
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete form.")
            parsed = parse_qs(body.decode("ascii"), keep_blank_values=True, max_num_fields=len(needed),
                              strict_parsing=True, encoding="utf-8", errors="strict")
            if set(parsed) != needed or any(len(v) != 1 for v in parsed.values()):
                raise ValueError("Invalid fields.")
            fields = {k: v[0] for k, v in parsed.items()}
            if (fields["mode"] not in (*FIXTURES, "custom") or fields["output"] not in ("html", "json")
                or any(len(fields[k]) > 20 for k in ("start", "end", "group", "follow"))):
                raise ValueError("Invalid selections.")
        except (ValueError, UnicodeError):
            self.reply(400, explore_form("Use the supplied explorer controls and a valid dataset selection."))
            return
        except (TimeoutError, OSError):
            return
        keep = {k: fields[k] for k in ("mode", "start", "end", "group", "follow")}
        if len(fields["events"].encode("utf-8")) > CSV_LIMIT:
            self.reply(413, explore_form("CSV is larger than 512 KiB.", keep))
            return
        try:
            r, period = collect_explore(fields)
            if fields["output"] == "json":
                self.reply(200, explore_m02.aggregate(r, period), "application/json; charset=utf-8",
                           "M02-period-aggregates.json")
            else:
                self.reply(200, explore_m02.markup(r, period))
        except explore_m02.ConfigError as exc:
            self.reply(422, explore_form(str(exc), keep))
        except (UnicodeError, ValueError, csv.Error):
            self.reply(422, explore_form("Check the CSV header, encoding and row syntax, then reload your file.", keep))
        except (OSError, sqlite3.Error, RuntimeError):
            self.reply(500, explore_form("The local explorer could not complete; no results were reported.", keep))


def server(port):
    # No configurable host or external listener.
    return HTTPServer(("127.0.0.1",port),Handler)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,default=8765)
    a=p.parse_args()
    if not 0<=a.port<=65535:p.error("port out of range")
    with server(a.port) as srv:
        print(f"Open http://127.0.0.1:{srv.server_port}/ (Ctrl+C stops)",flush=True)
        try:srv.serve_forever()
        except KeyboardInterrupt:pass

if __name__=="__main__":main()
