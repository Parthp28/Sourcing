"""Sourcing v2 entry point.

Production (GitHub Actions):   python main.py [--migrate-sheet-header]
Local / CI dry run (no Sheets): python main.py --dry-run [--state out/state.json] [--only stripe,anthropic]

Every run writes out/feed.csv, out/accepted.json, out/rejected.csv and out/health.{json,md}.
Dry runs never read or write Google Sheets; with --state they persist tracked keys, discovery
labels and availability so repeated dry runs exercise de-duplication, baseline and closed-job logic.
Production appends new rows and updates only the Availability / Last Seen cells of existing rows.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

from job_pulse.dedup import SeenIndex
from job_pulse.http import HttpClient
from job_pulse.pipeline import ScanResult, run_scan
from job_pulse.profile import from_env, problems as profile_problems
from job_pulse.registry import load_registry, scannable
from job_pulse.sheet import (HEADER, append_rows, build_row, ensure_header, open_sheet, read_rows, state_from_rows,
                             today_pacific, update_tracking)
from job_pulse.tracking import TrackingState, availability_updates, label_discovery, record_new

FEED_COLUMNS = ["discovered", "company", "title", "location", "role_category", "level", "employment_type",
                "work_type", "posted", "priority", "priority_reason", "discovery", "description_status", "notes",
                "url", "key"]
REJECT_COLUMNS = ["company", "ats", "title", "location", "stage", "reason", "evidence", "description_status", "url"]
ERROR_OUTCOMES = {"http_error", "parse_error", "timeout"}
RECHECK_HOUR_PT = 6   # challenged sources are attempted only in the run that starts in this Pacific hour


def recheck_due(now=None) -> bool:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo("America/Los_Angeles"))
    return now.astimezone(ZoneInfo("America/Los_Angeles")).hour == RECHECK_HOUR_PT


def select_targets(targets, include_challenged: bool):
    """Split active sources into (attempted now, held for the daily recheck)."""
    held = [c for c in targets if c.recheck_only and not include_challenged]
    return [c for c in targets if not (c.recheck_only and not include_challenged)], held


def profile_gate(dry_run: bool, require_profile: bool, env=None) -> list[str]:
    """Problems that must stop the run. Production always needs a valid profile; a value that is set
    but invalid stops every run, so a typo never silently disables the eligibility filters."""
    found = profile_problems(env)
    if not dry_run or require_profile:
        return found
    return [p for p in found if p.endswith("invalid")]


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="do not touch Google Sheets; write local outputs")
    p.add_argument("--out", default="out", help="output directory for feed/health files")
    p.add_argument("--state", help="dry-run state file to simulate repeated scans")
    p.add_argument("--only", help="comma-separated registry ids to scan")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--max-details", type=int, default=None, help="cap description requests per source")
    p.add_argument("--migrate-sheet-header", action="store_true",
                   help="append the v2 columns to the sheet header (additive; needed once before v2 writes)")
    p.add_argument("--max-error-rate", type=float, default=0.25,
                   help="exit non-zero when more than this share of sources fail with errors (refusals excluded)")
    p.add_argument("--require-profile", action="store_true",
                   help="fail unless SOURCING_DEGREE and SOURCING_GRADUATION are set and valid (implied in production)")
    p.add_argument("--recheck-challenged", choices=("auto", "yes", "no"), default="auto",
                   help="attempt challenged sources: auto = only in the daily recheck hour")
    return p.parse_args(argv)


def summarize(result: ScanResult, companies_all, targets) -> dict:
    reports = result.reports
    coverage = Counter(r.coverage for r in reports)
    by_sector: dict[str, Counter] = defaultdict(Counter)
    for r in reports:
        by_sector[r.sector][r.coverage] += 1
    completeness_by_ats: dict[str, Counter] = defaultdict(Counter)
    for r in reports:
        completeness_by_ats[r.ats].update(r.completeness)
    accepted_completeness: dict[str, Counter] = defaultdict(Counter)
    for rec in result.accepted:
        accepted_completeness[rec["ats"]][f"{rec['description_source']}/{rec['description_status']}"] += 1
    rejected = Counter()
    for r in reports:
        rejected.update(r.rejected)
    failures = [{"company": r.company, "ats": r.ats, "sector": r.sector, "outcome": r.outcome, "error": r.error}
                for r in reports if r.coverage == "failed"]
    partial = [{"company": r.company, "ats": r.ats, "reasons": r.partial_reasons, "deferred": r.deferred,
                "error": r.error} for r in reports if r.coverage == "partial"]
    active = [c for c in companies_all if c.scannable]
    profile = from_env()
    return {
        "started": result.started, "seconds": round(result.seconds, 1), "http_requests": result.requests,
        "registry": {"approved": len(companies_all), "active_configured": len(active), "attempted": len(targets),
                     "source_status": dict(Counter(c.source_status for c in companies_all))},
        "coverage": {"scanned": coverage["scanned"], "partial": coverage["partial"], "empty": coverage["empty"],
                     "failed": coverage["failed"], "failed_by_outcome": dict(Counter(f["outcome"] for f in failures))},
        "coverage_by_sector": {s: dict(c) for s, c in sorted(by_sector.items())},
        "profile_filters": {"education": profile.degree is not None, "graduation_window": profile.graduation is not None},
        "jobs_fetched": sum(r.fetched for r in reports),
        "detail_requests": sum(r.details for r in reports),
        "detail_errors": sum(r.detail_errors for r in reports),
        "deferred": sum(r.deferred for r in reports),
        "rejected_by_stage": dict(rejected),
        "duplicates": dict(result.duplicates),
        "accepted_new": len(result.accepted),
        "priority": dict(Counter(r["priority"] for r in result.accepted)),
        "discovery": dict(Counter(r["discovery"] for r in result.accepted)),
        "role_category": dict(Counter(r["role_category"] for r in result.accepted)),
        "description_completeness_evaluated_by_ats": {a: dict(c) for a, c in sorted(completeness_by_ats.items())},
        "description_completeness_accepted_by_ats": {a: dict(c) for a, c in sorted(accepted_completeness.items())},
        "failures": failures, "partial_sources": partial,
        "empty_boards": sorted(r.company for r in reports if r.coverage == "empty"),
        "query_capped_sources": sorted(r.company for r in reports if r.listing_truncated and r.coverage != "failed"),
        "per_source": [{k: v for k, v in asdict(r).items() if k not in ("rejected", "completeness", "listed_keys")}
                       | {"coverage": r.coverage, "rejected": dict(r.rejected), "completeness": dict(r.completeness)}
                       for r in sorted(reports, key=lambda r: r.company)],
    }


def write_health(out: Path, health: dict) -> None:
    (out / "health.json").write_text(json.dumps(health, indent=1))
    cov, reg = health["coverage"], health["registry"]
    lines = [
        f"# Sourcing scan {health['started']}", "",
        f"- Active employers configured: {reg['active_configured']} (approved: {reg['approved']}; attempted this run: {reg['attempted']})",
        f"- Successfully scanned: {cov['scanned']}; partially scanned: {cov['partial']}; empty boards: {cov['empty']}; "
        f"failed: {cov['failed']} {cov['failed_by_outcome']}",
        f"- Jobs fetched: {health['jobs_fetched']}; description requests: {health['detail_requests']} "
        f"(errors {health['detail_errors']}, deferred to later runs {health['deferred']}); HTTP requests: {health['http_requests']}",
        f"- New relevant US jobs: {health['accepted_new']}; priority {health['priority']}; discovery {health['discovery']}",
        f"- Rejected by stage: {health['rejected_by_stage']}",
        f"- Duplicates: {health['duplicates']}",
        f"- Profile-dependent filters enabled: {health['profile_filters']}",
        f"- Challenged sources (daily recheck at {health['challenged']['recheck_hour_pacific']}:00 PT): "
        f"{'attempted this run' if health['challenged']['recheck_run'] else 'held until the recheck run'} "
        f"({len(health['challenged']['held_until_recheck'])} held; recovered: {health['challenged']['recovered'] or 'none'})",
        f"- Runtime: {health['seconds']} s", "",
        "## Coverage by sector", "", "| Sector | scanned | partial | empty | failed |", "|---|---|---|---|---|",
    ]
    for sector, c in health["coverage_by_sector"].items():
        lines.append(f"| {sector} | {c.get('scanned', 0)} | {c.get('partial', 0)} | {c.get('empty', 0)} | {c.get('failed', 0)} |")
    lines += ["", "## Description completeness of evaluated jobs, by ATS", "",
              "| ATS | complete | partial | missing |", "|---|---|---|---|"]
    for ats, c in health["description_completeness_evaluated_by_ats"].items():
        lines.append(f"| {ats} | {c.get('complete', 0)} | {c.get('partial', 0)} | {c.get('missing', 0)} |")
    lines += ["", "## Failed sources", ""]
    lines += [f"- {f['company']} ({f['ats']}): {f['outcome']} {f['error'][:120]}" for f in health["failures"]] or ["- none"]
    lines += ["", "## Query-scoped sources that reached their page cap (newest postings scanned)", "",
              ", ".join(health["query_capped_sources"]) or "none"]
    lines += ["", "## Partially scanned sources", ""]
    lines += [f"- {p['company']} ({p['ats']}): {'; '.join(p['reasons'])}" for p in health["partial_sources"]] or ["- none"]
    (out / "health.md").write_text("\n".join(lines) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def write_outputs(out: Path, result: ScanResult) -> None:
    with open(out / "feed.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FEED_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(result.accepted)
    (out / "accepted.json").write_text(json.dumps(result.accepted, indent=1))
    with open(out / "rejected.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=REJECT_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(result.rejected_samples)


def complete_listings(result: ScanResult) -> dict[str, set[str]]:
    """Only fully scanned, complete-board sources are evidence for availability changes."""
    return {r.company_id: r.listed_keys for r in result.reports if r.coverage == "scanned" and r.complete_listing}


def main(argv=None) -> int:
    args = parse_args(argv)
    blocking = profile_gate(args.dry_run, args.require_profile)
    if blocking:
        print("candidate profile not usable: " + "; ".join(blocking) + ". Refusing to run without eligibility filters.",
              file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    companies_all = load_registry()
    targets = scannable(companies_all)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",")}
        targets = [c for c in targets if c.id in wanted]
    include_challenged = {"yes": True, "no": False}.get(args.recheck_challenged, recheck_due())
    targets, held = select_targets(targets, include_challenged)
    name_to_id = {c.name: c.id for c in companies_all}
    today = today_pacific()

    ws = header = None
    state_path = Path(args.state) if args.state else None
    if args.dry_run:
        seen, tracking = SeenIndex(), TrackingState()
        if state_path and state_path.exists():
            st = json.loads(state_path.read_text())
            seen = SeenIndex.from_state(st.get("seen", {}))
            tracking = TrackingState.from_state(st.get("tracking", {}))
    else:
        ws = open_sheet()
        header = ensure_header(ws, migrate=args.migrate_sheet_header)
        if header != HEADER:
            print("sheet header lacks the v2 columns; run once with --migrate-sheet-header", file=sys.stderr)
            return 2
        seen, tracking = state_from_rows(read_rows(ws, header), header, name_to_id)

    result = run_scan(targets, seen, HttpClient(), workers=args.workers, max_details=args.max_details)
    label_discovery(result.accepted, tracking, today)
    changes = availability_updates(tracking, complete_listings(result), today)

    write_outputs(out, result)
    if ws is not None:
        update_tracking(ws, header, changes)       # existing rows first, located by Job Key
        append_rows(ws, [build_row(r, header) for r in result.accepted])
    record_new(result.accepted, tracking, today)
    if args.dry_run and state_path:
        state_path.write_text(json.dumps({"seen": seen.to_state(), "tracking": tracking.to_state()}))

    health = summarize(result, companies_all, targets)
    health["challenged"] = {
        "recheck_run": include_challenged, "recheck_hour_pacific": RECHECK_HOUR_PT,
        "held_until_recheck": sorted(c.name for c in held),
        "recovered": sorted(r.company for r in result.reports
                            if r.coverage in ("scanned", "partial", "empty") and r.company_id in
                            {c.id for c in targets if c.recheck_only}),
    }
    health["availability_changes"] = dict(Counter(v[0].split(" since ")[0] for v in changes.values()))
    write_health(out, health)
    cov = health["coverage"]
    print(f"attempted {len(targets)} sources in {health['seconds']} s: scanned {cov['scanned']}, partial {cov['partial']}, "
          f"empty {cov['empty']}, failed {cov['failed']} {cov['failed_by_outcome']}; {health['jobs_fetched']} jobs fetched; "
          f"{len(result.accepted)} new relevant US jobs {health['priority']}; rejected {health['rejected_by_stage']}; "
          f"duplicates {health['duplicates']}")
    hard_failures = sum(1 for r in result.reports if r.outcome in ERROR_OUTCOMES)
    if targets and hard_failures / len(targets) > args.max_error_rate:
        print(f"too many failing sources: {hard_failures}/{len(targets)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
