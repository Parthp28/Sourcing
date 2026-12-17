"""Scan scannable registry companies and evaluate their jobs (no I/O to Sheets here).

Per source:
  1. list the board (a failure here makes the source *failed*; an empty list is a successful empty board)
  2. skip jobs already tracked, apply the title gate, and for sources whose listing lacks
     descriptions reject jobs whose listed location is already clearly outside the US
  3. fetch descriptions for the remaining jobs, up to a per-source budget. The order rotates each
     hour so a board with more candidates than the budget is covered over successive runs. Jobs
     over budget, or left when a host starts refusing requests, are *deferred* (not rejected, not
     recorded) and picked up by a later run; the source is reported as *partial*
  4. evaluate every job (filters.evaluate); a job whose description could not be loaded is still
     gated on everything available and, if it passes, kept at REVIEW priority
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from job_pulse.dedup import SeenIndex, canonical_url, description_hash, fingerprint, requisition_key
from job_pulse.fetchers import Job, adapter_for
from job_pulse.filters import evaluate, title_gate
from job_pulse.http import FetchError, HttpClient
from job_pulse.locations import classify_location, display_us_locations
from job_pulse.priority import description_status
from job_pulse.profile import Profile, from_env
from job_pulse.registry import Company

PACIFIC = ZoneInfo("America/Los_Angeles")
HOST_REFUSALS = {"rate_limited", "bot_challenge", "forbidden"}


@dataclass
class SourceReport:
    company: str
    company_id: str
    ats: str
    sector: str = ""
    outcome: str = "ok"          # ok | empty | rate_limited | bot_challenge | forbidden | timeout | http_error | parse_error
    error: str = ""
    partial: bool = False
    partial_reasons: list[str] = field(default_factory=list)
    listing_truncated: bool = False
    complete_listing: bool = False   # whole board listed (usable for closed-job detection)
    fetched: int = 0
    details: int = 0
    detail_errors: int = 0
    deferred: int = 0
    accepted: int = 0
    seconds: float = 0.0
    rejected: Counter = field(default_factory=Counter)
    completeness: Counter = field(default_factory=Counter)   # description status of evaluated jobs
    listed_keys: set[str] = field(default_factory=set, repr=False)

    @property
    def coverage(self) -> str:
        """scanned | partial | empty | failed."""
        if self.outcome == "empty":
            return "empty"
        if self.outcome != "ok":
            return "failed"
        return "partial" if self.partial else "scanned"


@dataclass
class ScanResult:
    accepted: list[dict[str, Any]]
    rejected_samples: list[dict[str, Any]]
    reports: list[SourceReport]
    duplicates: Counter
    started: str
    seconds: float
    requests: int
    started_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def _record(job: Job, ev, discovered: str) -> dict[str, Any]:
    level = ev.role.level if ev.role else ""
    exp = ev.experience if ev.experience and ev.experience != "Not stated" else ""
    return {
        "key": job.key, "legacy_key": job.legacy_key, "company": job.company, "company_id": job.company_id,
        "ats": job.ats, "title": job.title,
        # displayed location: verified US places only; the full original list stays in location_raw
        "location": display_us_locations(job.places) or ("United States" if ev.location and ev.location.accepted
                                                          else job.location),
        "location_raw": job.location,
        "us_location": ev.location.us_location if ev.location else "",
        "location_basis": ev.location.reason if ev.location else "", "work_type": job.work_type, "posted": job.posted,
        "discovered": discovered, "url": canonical_url(job.url), "requisition_id": job.requisition_id,
        "role_category": ev.role.family if ev.role else "",
        "level": " / ".join(x for x in (level, exp) if x) or level,
        "employment_type": job.employment_type, "sponsorship_signal": ev.restriction.signal if ev.restriction else "",
        "education": ev.education.requirement if ev.education else "",
        "priority": ev.priority, "priority_reason": ev.priority_reason,
        "description_source": job.description_source, "description_status": ev.completeness,
        "description_hash": description_hash(job.description), "notes": "", "discovery": "",
    }


def _rotation(discovered_hour: str, key: str) -> str:
    return hashlib.sha1(f"{discovered_hour}|{key}".encode()).hexdigest()


def scan_company(company: Company, http: HttpClient, seen: SeenIndex, discovered: str,
                 max_details: int | None = None, sample_rejects: int = 5,
                 profile: Profile | None = None) -> tuple[SourceReport, list[dict], list[dict]]:
    report = SourceReport(company.name, company.id, company.ats, company.sector)
    t0 = time.monotonic()
    accepted: list[dict] = []
    rejects: list[dict] = []
    adapter = adapter_for(company.ats, http)
    cap = adapter.detail_cap if max_details is None else max_details
    try:
        jobs = adapter.list_jobs(company.source_config())
    except FetchError as error:
        report.outcome, report.error = error.kind, str(error)[:200]
        report.seconds = time.monotonic() - t0
        return report, accepted, rejects
    report.fetched = len(jobs)
    # A query-scoped listing that stops at its configured page cap is still a successful scan of
    # its scope (newest postings first); it is reported as capped, and never used to close jobs.
    report.listing_truncated = adapter.truncated
    report.complete_listing = adapter.complete_listing and not adapter.truncated
    for job in jobs:
        report.listed_keys.update({job.key, job.legacy_key})
    if not jobs:
        report.outcome = "empty"

    role_samples = 0

    def reject(job: Job, stage: str, reason: str, evidence: str = "") -> None:
        nonlocal role_samples
        report.rejected[stage] += 1
        # Every post-title rejection is kept for review; title rejections are only sampled.
        if stage == "role":
            role_samples += 1
            if role_samples > sample_rejects:
                return
        rejects.append({"company": job.company, "title": job.title, "location": job.location, "ats": job.ats,
                        "stage": stage, "reason": reason, "evidence": evidence[:240], "url": job.url,
                        "description_status": description_status(job.description_source, job.description)})

    candidates: list[tuple[Job, Any]] = []
    for job in jobs:
        if not job.job_id or not job.url:
            reject(job, "invalid", "missing job id or URL")
            continue
        if seen.tracked(job.key, job.legacy_key):
            report.rejected["already_tracked"] += 1
            continue
        role = title_gate(job.title)
        if not role.accepted:
            reject(job, "role", role.reason)
            continue
        if job.needs_detail:
            pre = classify_location(job.places)
            if not pre.accepted and pre.reason in ("non-US location", "remote without explicit US eligibility"):
                reject(job, "location", pre.reason)
                continue
        candidates.append((job, role))

    # Description retrieval, budgeted and rotated.
    hour = discovered[:13]
    needing = sorted((c for c in candidates if c[0].needs_detail), key=lambda c: _rotation(hour, c[0].key))
    deferred: set[str] = set()
    refused = False
    for job, _ in needing:
        if refused or report.details >= cap:
            deferred.add(job.key)
            continue
        try:
            report.details += 1
            adapter.hydrate(job)
        except FetchError as error:
            report.detail_errors += 1
            if error.kind in HOST_REFUSALS:
                refused = True
                deferred.add(job.key)
                report.partial = True
                report.partial_reasons.append(f"descriptions stopped: {error.kind}")
                report.error = report.error or str(error)[:200]
            else:
                job.description_source = "none"   # evaluate with what the listing gave; REVIEW at best
    if deferred:
        report.deferred = len(deferred)
        report.rejected["deferred"] += len(deferred)
        if not refused:
            report.partial = True
            report.partial_reasons.append(f"{len(deferred)} jobs over the description budget ({cap}); later runs continue")

    profile = profile or from_env()
    for job, role in candidates:
        if job.key in deferred:
            continue
        status = description_status(job.description_source, job.description)
        report.completeness[status] += 1
        ev = evaluate(job.title, job.places, job.description, role, completeness=status, profile=profile)
        if not ev.accepted:
            reject(job, ev.stage, ev.reason, ev.evidence)
            continue
        accepted.append(_record(job, ev, discovered))
    report.accepted = len(accepted)
    report.seconds = time.monotonic() - t0
    return report, accepted, rejects


def _employer(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def run_scan(companies: list[Company], seen: SeenIndex, http: HttpClient | None = None, workers: int = 8,
             max_details: int | None = None, profile: Profile | None = None,
             now: datetime | None = None) -> ScanResult:
    http = http or HttpClient()
    profile = profile or from_env()
    t0 = time.monotonic()
    now = now or datetime.now(timezone.utc)
    # Pacific wall time without a zone suffix, so Sheets stores it as a real date-time value.
    discovered = now.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M:%S")
    for c in companies:
        if not c.scannable:
            raise ValueError(f"refusing to scan non-scannable company {c.name}")
    reports, accepted, rejected = [], [], []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(scan_company, c, http, seen, discovered, max_details, 5, profile) for c in companies]
        for f in futures:
            rep, acc, rej = f.result()
            reports.append(rep)
            accepted.extend(acc)
            rejected.extend(rej)
    # De-duplication against tracked jobs and within this run (strong evidence only; see dedup.py).
    duplicates: Counter = Counter()
    unique = []
    by_requisition: dict[str, dict] = {}
    for rec in sorted(accepted, key=lambda r: (r["posted"] or "", r["key"]), reverse=True):
        fp = fingerprint(_employer(rec["company"]), rec["title"], rec["us_location"] or rec["location"])
        board = f"{rec['ats']}:{rec['company_id']}"
        req = requisition_key(rec["company_id"], rec["requisition_id"])
        why = seen.duplicate_reason(rec["key"], rec["legacy_key"], rec["url"], req, fp, board, rec["description_hash"])
        if why:
            duplicates[why] += 1
            kept = by_requisition.get(req) if why.startswith("same requisition") else None
            if kept is not None and rec["location"] and rec["location"] not in kept["location"]:
                # one requisition posted separately per location: keep one row, list the other locations
                extra = f"also listed: {rec['location']}"
                kept["notes"] = "; ".join(x for x in (kept["notes"], extra) if x)[:300]
            continue
        twin = seen.possible_repost_of(fp, board, rec["description_hash"])
        if twin:
            duplicates["kept: same title, location and description, different posting id"] += 1
            rec["notes"] = f"possible repost of {twin}"
        seen.add(rec["key"], rec["url"], req, fp, board, rec["description_hash"])
        if req:
            by_requisition[req] = rec
        unique.append(rec)
    return ScanResult(unique, rejected, reports, duplicates, discovered, time.monotonic() - t0, http.requests_made,
                      now)
