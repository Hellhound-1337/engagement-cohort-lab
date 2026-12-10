"""Create or verify a private exact-tree M02 reproduction receipt. Never packages data."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from purchase_cohorts import DOI, LICENSE, MINIMUM, SCHEMA, SH256, SOURCE

ROOT=Path(__file__).resolve().parent
REL="fixtures/uci-352-purchase-cohorts.json"
AGGREGATE_HASH="eb9f50603f52f380d1d92d5db94af58f0d0dc07d7524d91bcd49f291716d9dd1"
FORMAT="m02-private-reproduction-v1"
MAX_FILE=12_000_000


def canonical(doc):
    return (json.dumps(doc,sort_keys=True,indent=2,ensure_ascii=True,allow_nan=False)+"\n").encode("ascii")


def strict(raw):
    def unique(pairs):
        out={}
        for key,value in pairs:
            if key in out:raise ValueError("Duplicate JSON field.")
            out[key]=value
        return out
    return json.loads(raw,object_pairs_hook=unique)


def run(*args):
    return subprocess.run(["git","-C",str(ROOT),*args],check=True,capture_output=True,timeout=8).stdout


def validate_aggregate(raw):
    if sha256(raw).hexdigest()!=AGGREGATE_HASH:
        raise ValueError("Aggregate fixture no longer matches its reviewed bytes.")
    d=strict(raw)
    if set(d)!={"schema","source","eligibility","oracle","cells"} or d["schema"]!=SCHEMA:
        raise ValueError("Unexpected aggregate format.")
    src=d["source"]
    if (set(src)!={"name","catalog","doi","license","archive_sha256"}
        or (src["catalog"],src["doi"],src["license"],src["archive_sha256"])!=(SOURCE,DOI,LICENSE,SH256)):
        raise ValueError("Aggregate rights or provenance fields changed.")
    allow={"source_rows","excluded_invoice_code","excluded_nonpositive","excluded_malformed",
           "excluded_customer_id","positive_eligible_line_rows_all_dates"}
    audit=d["eligibility"]
    if set(audit)!=allow or any(type(v) is not int or v<0 for v in audit.values()) or sum(audit.values())!=2*audit["source_rows"]:
        raise ValueError("Aggregate source counts do not reconcile.")
    grid=set()
    states=Counter()
    jan={}
    for row in d["cells"]:
        if set(row)!={"cohort","horizon","target","state","eligible","returned"}:
            raise ValueError("Unexpected aggregate row fields.")
        cohort,h,state=row["cohort"],row["horizon"],row["state"]
        if cohort not in {f"2011-{m:02}" for m in range(1,12)} or type(h) is not int or h not in (1,2,3):
            raise ValueError("Invalid cohort or horizon.")
        base=int(cohort[-2:])
        target=base+h
        if row["target"]!=(f"2011-{target:02}" if target<=12 else f"2012-{target-12:02}") or (base,h) in grid:
            raise ValueError("Misaligned or duplicate aggregate window.")
        grid.add((base,h))
        if state not in ("published","suppressed","incomplete") or (state=="incomplete")!=(target>11):
            raise ValueError("Invalid eligibility status.")
        n,r=row["eligible"],row["returned"]
        if state=="published":
            if type(n) is not int or type(r) is not int or min(r,n-r)<MINIMUM:
                raise ValueError("Published cell failed count or complement policy.")
        elif n is not None or r is not None:
            raise ValueError("Hidden cells must not disclose counts.")
        states[state]+=1
        if base==1:jan[str(h)]={"eligible":n,"returned":r}
    if len(grid)!=33 or jan["2"]!={"eligible":417,"returned":111} or jan["3"]!={"eligible":417,"returned":96}:
        raise ValueError("Reviewed cohort grid no longer matches its evidence.")
    return {"fixture_path":REL,"representation":"historical monthly purchase aggregates only",
            "aggregate_sha256":AGGREGATE_HASH,"source":src,"minimum_positive_and_complement":MINIMUM,
            "cell_states":dict(states),"january_2011":jan,"oracle":d["oracle"],
            "optional_regenerate":"python3 -B purchase_cohorts.py /approved/local/EXACT-UCI-352.zip /approved/local/new-aggregate.json",
            "default_requires_raw_archive":False,"includes_source_rows_or_identifiers":False,
            "limitations":"Published source attribution applies to UCI data only; not session activity, anonymization, application licensing or publication permission."}



def verify_checkout_blob(path, name, blob):
    source=path/name
    # On the supported SSD filesystem the Git executable modes are verified
    # through tree entries, not through the platform's projected mode bits.
    if source.resolve()!=source or not source.is_file():
        raise ValueError(f"Tracked input is not an ordinary checkout file: {name}")
    with source.open("rb") as f:
        actual=f.read(len(blob)+1)
    if actual!=blob:
        raise ValueError(f"Checkout bytes differ from committed blob: {name}")

def receipt():
    git_root=Path(run("rev-parse","--show-toplevel").decode().strip()).resolve()
    if git_root!=ROOT.resolve() or run("status","--porcelain","--untracked-files=normal"):
        raise ValueError("Use the clean tracked M02 checkout; store the receipt outside it.")
    commit=run("rev-parse","HEAD").decode().strip()
    tree=run("rev-parse","HEAD^{tree}").decode().strip()
    entries=[]
    aggregate=None
    seen=set()
    for item in run("ls-tree","-rz","--full-tree",commit).split(b"\0"):
        if not item:continue
        ident,path=item.split(b"\t",1)
        mode,kind,oid=ident.decode("ascii").split()
        name=path.decode("utf-8")
        if mode not in ("100644","100755") or kind!="blob" or name in seen or len(entries)>=500:
            raise ValueError("Unsupported tracked entry in this private tree.")
        seen.add(name)
        if int(run("cat-file","-s",oid))>MAX_FILE:raise ValueError("Tracked file exceeds manifest bounds.")
        blob=run("cat-file","blob",oid)
        verify_checkout_blob(git_root,name,blob)
        entries.append({"path":name,"mode":mode,"sha256":sha256(blob).hexdigest(),"bytes":len(blob)})
        if name==REL:aggregate=blob
    if aggregate is None:raise ValueError("Missing tracked aggregate fixture.")
    if run("rev-parse","HEAD").decode().strip()!=commit or run("status","--porcelain","--untracked-files=normal"):
        raise ValueError("Checkout changed during receipt generation.")
    return {"schema":FORMAT,"project":"M02","distribution_status":"private only; no external distribution, approval or code license implied",
            "git_commit":commit,"git_tree":tree,"git_object_format":run("rev-parse","--show-object-format").decode().strip(),
            "tracked_file_count":len(entries),"tree_content_sha256":sha256(canonical(sorted(entries,key=lambda x:x["path"]))).hexdigest(),
            "aggregate_recipe":validate_aggregate(aggregate),
            "scope":"Tree hash binds all tracked blobs and Git modes and validates actual checkout bytes; manifest contains no blob contents, raw source files, or operator imports."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("create","verify"))
    p.add_argument("receipt",type=Path)
    a=p.parse_args()
    try:
        if ROOT in a.receipt.resolve().parents:
            raise ValueError("Choose an approved receipt path outside the checkout.")
        current=canonical(receipt())
        if a.action=="create":
            with a.receipt.open("xb") as f:f.write(current)
        else:
            with a.receipt.open("rb") as f:prior=f.read(100_001)
            if prior!=current:raise ValueError("Receipt differs from this exact private tree or aggregate recipe.")
        print("Verified exact private tree and reviewed UCI aggregate recipe.")
    except (OSError,ValueError,UnicodeError,KeyError,TypeError,subprocess.SubprocessError) as e:
        p.exit(2,f"Refused: {e}\n")


if __name__=="__main__":main()
