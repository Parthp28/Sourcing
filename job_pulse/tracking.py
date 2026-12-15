"""Discovery labels (Baseline / New) and job availability (Open / Not seen / Possibly closed).

State lives in the feed itself (the sheet's Discovery, Availability and Last Seen columns, or the
dry-run state file), so there is no extra infrastructure and a crashed run leaves nothing half-done:
rows are only ever appended, and these three columns are the only cells of existing rows the
tracker writes. Manual columns (Status, Applied Date, Notes, Resume) are never touched.

Discovery
  - The first successful v2 scan is the *baseline*: every eligible job it finds is recorded with
    Discovery = "Baseline". Baseline jobs are real, open opportunities, but they are not newly
    posted and must not drive notifications.
  - Afterwards a job is "New" when it was not tracked before. Exception: the first time an employer
    yields rows (e.g. a source that only started working later), its jobs are "Baseline" unless the
    ATS gives a reliable posting date on or after the tracking start.
  - Restart recovery: labels are derived from rows already written, so a run that failed before
    writing simply repeats the baseline; a run that wrote rows is never repeated.

Availability (closed-job detection)
  - Only sources whose listing returns the employer's whole board (Greenhouse, Ashby, Lever,
    Workable, Recruitee, SmartRecruiters) and that were scanned completely in this run count as
    evidence. Failed, empty-with-error, rate-limited, partial and query-based scans never change
    availability.
  - Present in a complete listing -> "Open" and Last Seen = today.
  - Absent from a complete listing -> "Not seen since <date>"; still absent in a complete listing
    at least CLOSE_AFTER_DAYS later -> "Possibly closed". Reappearing -> "Open" again.
  - Rows are never deleted, and the applicant's Status column is never changed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable

BASELINE, NEW = "Baseline", "New"
OPEN, POSSIBLY_CLOSED = "Open", "Possibly closed"
NOT_SEEN = "Not seen since"
CLOSE_AFTER_DAYS = 2


@dataclass
class TrackedJob:
    key: str
    company_id: str
    discovery: str = ""        # Baseline | New | "" (rows written before v2)
    discovered: str = ""       # YYYY-MM-DD (tracker discovery date)
    availability: str = ""
    last_seen: str = ""


@dataclass
class TrackingState:
    jobs: dict[str, TrackedJob] = field(default_factory=dict)

    @property
    def tracking_start(self) -> str:
        dates = [j.discovered for j in self.jobs.values() if j.discovery and j.discovered]
        return min(dates) if dates else ""

    @property
    def companies_with_rows(self) -> set[str]:
        return {j.company_id for j in self.jobs.values() if j.discovery}

    def to_state(self) -> dict[str, dict[str, str]]:
        return {k: {"company_id": j.company_id, "discovery": j.discovery, "discovered": j.discovered,
                    "availability": j.availability, "last_seen": j.last_seen} for k, j in self.jobs.items()}

    @classmethod
    def from_state(cls, data: dict) -> "TrackingState":
        return cls({k: TrackedJob(k, **v) for k, v in (data or {}).items()})


def label_discovery(records: list[dict], state: TrackingState, today: date) -> None:
    """Set record['discovery'] in place."""
    start = state.tracking_start
    with_rows = state.companies_with_rows
    for rec in records:
        if not start:
            rec["discovery"] = BASELINE                      # very first v2 scan
        elif rec["company_id"] in with_rows:
            rec["discovery"] = NEW
        else:
            posted = rec.get("posted") or ""
            rec["discovery"] = NEW if posted and posted >= start else BASELINE


def record_new(records: list[dict], state: TrackingState, today: date) -> None:
    for rec in records:
        state.jobs[rec["key"]] = TrackedJob(rec["key"], rec["company_id"], rec["discovery"], today.isoformat(),
                                            OPEN, today.isoformat())


def _not_seen_since(value: str) -> date | None:
    m = re.match(rf"{NOT_SEEN} (\d{{4}}-\d{{2}}-\d{{2}})", value or "")
    return date.fromisoformat(m.group(1)) if m else None


def availability_updates(state: TrackingState, complete_listings: dict[str, set[str]], today: date,
                         aliases: dict[str, Iterable[str]] | None = None) -> dict[str, tuple[str, str]]:
    """Return {job key: (availability, last_seen)} for rows whose values change.

    complete_listings maps company id -> every job key listed by a complete, successful scan of
    that company in this run (keys in both v2 and v1 form). aliases optionally maps a tracked key to
    other keys the same posting may be listed under.
    """
    changes: dict[str, tuple[str, str]] = {}
    iso = today.isoformat()
    for key, job in state.jobs.items():
        listing = complete_listings.get(job.company_id)
        if listing is None:
            continue
        keys = {key, *(aliases or {}).get(key, ())}
        if keys & listing:
            new = (OPEN, iso)
        else:
            since = _not_seen_since(job.availability)
            if job.availability == POSSIBLY_CLOSED:
                continue
            if since is None:
                new = (f"{NOT_SEEN} {iso}", job.last_seen)
            elif today - since >= timedelta(days=CLOSE_AFTER_DAYS):
                new = (POSSIBLY_CLOSED, job.last_seen)
            else:
                continue
        if new != (job.availability, job.last_seen):
            changes[key] = new
            job.availability, job.last_seen = new
    return changes
