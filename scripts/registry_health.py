"""Non-destructive registry health check (replaces verify_companies.py, which rewrote the registry).

Probes career sources and REPORTS what it finds. It never edits config/companies.yaml.

    python scripts/registry_health.py                 # all scannable sources
    python scripts/registry_health.py --pending       # also probe rate_limited Workday tenants
    python scripts/registry_health.py --only stripe,salesforce --json out/registry_health.json

For each source: ok (jobs > 0), empty (valid board with 0 postings), or the typed failure
(rate_limited, bot_challenge, forbidden, http_error, parse_error, timeout). A rate-limited or failing source is
listed with a suggested manual action; nothing is dropped automatically.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from job_pulse.fetchers import Adapter, adapter_for  # noqa: E402
from job_pulse.http import FetchError, HttpClient  # noqa: E402
from job_pulse.registry import Company, load_registry  # noqa: E402

WORKDAY_SHARDS = ("wd1", "wd5", "wd3", "wd12", "wd10", "wd103", "wd101", "wd108", "wd501")


def probe(company: Company, http: HttpClient) -> dict:
    src = company.source_config()
    adapter: Adapter = adapter_for(company.ats, http)
    if company.ats == "workday":
        adapter.max_pages = 1
        src["queries"] = ["engineer"]
        shards = [src["shard"]] if src.get("shard") else list(WORKDAY_SHARDS)
    elif company.ats in ("eightfold", "oracle_cloud", "apple_jobs", "ibm_careers", "goldman_higher"):
        adapter.max_pages = 1
        src["queries"] = (src.get("queries") or getattr(adapter, "default_queries", ("",)))[:1]
        shards = [None]
    else:
        shards = [None]
    last = None
    for shard in shards:
        if shard:
            src["shard"] = shard
        try:
            jobs = adapter.list_jobs(src)
            return {"id": company.id, "name": company.name, "ats": company.ats, "registry_status": company.source_status,
                    "result": "ok" if jobs else "empty", "jobs": len(jobs), "shard": shard or "",
                    "action": "" if jobs else "valid board with 0 postings: confirm it is still the live careers source"}
        except FetchError as error:
            last = error
            if error.kind in ("rate_limited", "bot_challenge"):
                break
    action = {"rate_limited": "retry from another network / later; do not hammer",
              "bot_challenge": "host serves a bot challenge to this network: not bypassed; retry from another network",
              "forbidden": "site refuses automated access: mark blocked",
              "parse_error": "endpoint changed shape: inspect and fix adapter",
              }.get(last.kind if last else "", "check token / tenant / site manually")
    return {"id": company.id, "name": company.name, "ats": company.ats, "registry_status": company.source_status,
            "result": last.kind if last else "error", "jobs": 0, "error": str(last)[:160], "action": action}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only")
    ap.add_argument("--pending", action="store_true", help="also probe rate_limited Workday tenants")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    companies = load_registry()
    targets = [c for c in companies if c.scannable or (args.pending and c.ats == "workday" and c.source_status == "rate_limited")]
    if args.only:
        wanted = set(args.only.split(","))
        targets = [c for c in targets if c.id in wanted]
    http = HttpClient()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda c: probe(c, http), targets))
    for r in sorted(results, key=lambda r: (r["result"] == "ok", r["name"])):
        print(f"{r['result']:13} {r['name'][:32]:32} {r['ats']:12} jobs={r['jobs']:<5} {r.get('error', '')[:70]} {r['action']}")
    print("summary:", dict(Counter(r["result"] for r in results)), f"({http.requests_made} requests)")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
