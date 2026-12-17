"""Google Sheets feed: append-only rows, header-safe, manual columns untouched.

- New rows are inserted at row 2 (newest first) in one batched call.
- Values are written by header name, so the column order of the live sheet is respected.
- Header migration is additive only: the v1 header gains the v2 columns at the end (cells to the
  right of the existing header). Any other unexpected header is an error; row 1 is never rewritten.
- The only cells of *existing* rows the tracker ever writes are Availability and Last Seen, located
  by Job Key re-read immediately before the write (a row moved or deleted in between is skipped).
- Status, Applied Date, Notes and Resume are never written.

Column use (v2):
  Classification         application priority: HIGH | MEDIUM | REVIEW
  Classification Reason  why that priority (e.g. "internship", "description missing") + notes
  Discovery              Baseline (existed when tracking began) | New (first seen by a later scan)
  Posted                 posting date from the ATS when it provides a reliable one, else blank
  Discovered             when the tracker first saw the job (Pacific time); never overwritten
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from typing import Any

from job_pulse.dedup import SeenIndex, canonical_url
from job_pulse.tracking import TrackedJob, TrackingState

LEGACY_HEADER = [
    "Company", "Role", "Location", "Work Type", "Posted", "Discovered", "Apply Link", "Job Key",
    "Status", "Applied Date", "Notes", "Resume", "Classification", "Classification Reason",
]
ADDED_COLUMNS = ["Role Category", "Level / Experience", "Employment Type", "Discovery", "Availability", "Last Seen"]
HEADER = LEGACY_HEADER + ADDED_COLUMNS
MANUAL_COLUMNS = {"Status", "Applied Date", "Notes", "Resume"}
TRACKER_UPDATABLE = ("Availability", "Last Seen")


class SheetSchemaError(RuntimeError):
    pass


def hyperlink(url: str, label: str = "Apply") -> str:
    return f'=HYPERLINK("{url.replace(chr(34), "%22")}", "{label}")'


def url_from_cell(value: str) -> str:
    m = re.match(r'=HYPERLINK\("([^"]+)"', value or "", re.I)
    return m.group(1) if m else (value if (value or "").startswith("http") else "")


def build_row(record: dict[str, Any], header: list[str]) -> list[str]:
    reason = "; ".join(x for x in (record.get("priority_reason", ""), record.get("notes", "")) if x)
    values = {
        "Company": record["company"], "Role": record["title"], "Location": record["location"],
        "Work Type": record["work_type"], "Posted": record["posted"], "Discovered": record["discovered"],
        "Apply Link": hyperlink(record["url"]), "Job Key": record["key"],
        "Classification": record.get("priority", ""), "Classification Reason": reason,
        "Role Category": record["role_category"], "Level / Experience": record["level"],
        "Employment Type": record["employment_type"], "Discovery": record.get("discovery", ""),
        "Availability": "Open", "Last Seen": record["discovered"][:10],
    }
    return [values.get(col, "") if col not in MANUAL_COLUMNS else "" for col in header]


def ensure_header(ws, migrate: bool) -> list[str]:
    current = [c.strip() for c in ws.row_values(1)]
    if current == HEADER:
        return HEADER
    n = len(LEGACY_HEADER)
    if current[:n] == LEGACY_HEADER and current[n:] == ADDED_COLUMNS[:len(current) - n]:
        if not migrate:
            return current
        start = len(current) + 1
        missing = HEADER[len(current):]
        ws.update(values=[missing], range_name=f"{_col(start)}1:{_col(start + len(missing) - 1)}1")
        return HEADER
    raise SheetSchemaError(f"unexpected sheet header {current!r}; refusing to rewrite row 1")


def _col(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def open_sheet():
    import gspread  # imported lazily so dry runs and tests need no Google credentials

    creds = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    client = gspread.service_account_from_dict(creds)
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            return client.open_by_key(os.environ["SHEET_ID"]).sheet1
        except gspread.exceptions.APIError as error:
            last_error = error
            time.sleep(2 ** attempt)
    raise last_error  # type: ignore[misc]


def _company_id(key: str, company: str, company_ids: dict[str, str], registry_ids: set[str]) -> str:
    prefix = key.split(":", 1)[0] if ":" in key else ""
    if prefix in registry_ids:
        return prefix
    return company_ids.get(company, company)


def read_rows(ws, header: list[str]) -> list[list[str]]:
    """All rows as displayed, except Apply Link, which carries the cell formula.

    Formatted values render =HYPERLINK("url", "Apply") as just "Apply", which hid every existing
    destination URL from de-duplication. The Job Key and Apply Link columns are read together in
    one formula-mode request and joined to the rows by Job Key, so a row inserted between the two
    reads cannot misalign links.
    """
    rows = ws.get_all_values()
    if "Apply Link" not in header or "Job Key" not in header:
        return rows
    ki, li = header.index("Job Key"), header.index("Apply Link")
    di = header.index("Discovered") if "Discovered" in header else None
    cols = [ki, li] + ([di] if di is not None else [])
    ranges = [f"{_col(c + 1)}:{_col(c + 1)}" for c in cols]
    got = ws.batch_get(ranges, value_render_option="FORMULA", date_time_render_option="SERIAL_NUMBER")
    flat = lambda vr: [r[0] if r else "" for r in vr]
    keys, links = [str(x) for x in flat(got[0])], [str(x) for x in flat(got[1])]
    disc = flat(got[2]) if di is not None else []
    found = {k: i for i, k in enumerate(keys) if k}
    for row in rows[1:]:
        i = found.get(row[ki]) if ki < len(row) else None
        if i is None:
            continue
        if i < len(links) and links[i]:
            row.extend([""] * (li + 1 - len(row)))
            row[li] = links[i]
        if di is not None:
            serial = disc[i] if i < len(disc) else ""
            if isinstance(serial, (int, float)) and not isinstance(serial, bool):
                row.extend([""] * (di + 1 - len(row)))
                row[di] = serial_to_text(serial)       # date-time cells, whatever their display format
    return rows


def serial_to_text(serial: float) -> str:
    """Sheets date serial (days since 1899-12-30, wall time) -> 'YYYY-MM-DD HH:MM:SS'."""
    from datetime import datetime, timedelta
    return (datetime(1899, 12, 30) + timedelta(seconds=round(float(serial) * 86400))).strftime("%Y-%m-%d %H:%M:%S")


def state_from_rows(rows: list[list[str]], header: list[str], company_ids: dict[str, str]) -> tuple[SeenIndex, TrackingState]:
    """Index existing sheet rows. company_ids maps display name -> registry id."""
    seen, tracking = SeenIndex(), TrackingState()
    registry_ids = set(company_ids.values())
    col = {name: i for i, name in enumerate(header)}

    for row in rows[1:]:
        def get(name: str) -> str:
            i = col.get(name)
            return row[i].strip() if i is not None and i < len(row) else ""

        key = get("Job Key")
        if not key:
            continue
        seen.keys.add(key)
        url = url_from_cell(get("Apply Link"))
        if url:
            seen.urls.add(canonical_url(url))
        tracking.jobs[key] = TrackedJob(key, _company_id(key, get("Company"), company_ids, registry_ids),
                                        get("Discovery"), get("Discovered")[:10], get("Availability"), get("Last Seen"))
    return seen, tracking


def update_tracking(ws, header: list[str], changes: dict[str, tuple[str, str]]) -> int:
    """Write Availability / Last Seen for existing rows, located by a fresh read of Job Key."""
    if not changes or any(c not in header for c in TRACKER_UPDATABLE):
        return 0
    key_col = header.index("Job Key") + 1
    keys = ws.col_values(key_col)
    data = []
    for row_number, key in enumerate(keys, start=1):
        if row_number == 1 or key not in changes:
            continue
        for name, value in zip(TRACKER_UPDATABLE, changes[key]):
            cell = f"{_col(header.index(name) + 1)}{row_number}"
            data.append({"range": cell, "values": [[value]]})
    if data:
        ws.batch_update(data, value_input_option="RAW")
    return len(data) // len(TRACKER_UPDATABLE)


def append_rows(ws, rows: list[list[str]]) -> None:
    if rows:
        # One batched insert at row 2 keeps manual entries attached to their rows and stays
        # within the Sheets write quota.
        ws.insert_rows(rows, row=2, value_input_option="USER_ENTERED")


def today_pacific() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()
