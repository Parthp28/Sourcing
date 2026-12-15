"""Company registry (config/companies.yaml, schema v2): loading, validation, active selection.

The registry is self-contained: it needs nothing outside config/ to run in GitHub Actions.
Activation is enforced here, not trusted from the file: a company is scanned only when
  - active: true, and
  - sponsorship.class is an eligible class with at least one evidence item, and
  - source_status is verified / verified_empty / challenged, and
  - the source has a supported adapter and the fields that adapter needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from job_pulse.fetchers import SUPPORTED_ATS

ELIGIBLE_CLASSES = frozenset({"SPONSOR_CONFIRMED", "SPONSOR_CONDITIONAL", "HISTORICAL_SPONSOR"})
EVIDENCE_TYPES = frozenset({"career_portal", "uscis_approvals", "dol_lca"})
# challenged = a once-verified source that now answers every request with a bot challenge. It stays
# active but is attempted only by the daily recheck (see main.recheck_due), never hourly.
RECHECK_STATUSES = frozenset({"challenged"})
SCANNABLE_STATUSES = frozenset({"verified", "verified_empty"}) | RECHECK_STATUSES
SOURCE_STATUSES = SCANNABLE_STATUSES | {"rate_limited", "needs_adapter", "blocked", "unresolved"}
REQUIRED_SOURCE_FIELDS = {
    "greenhouse": ("token",), "ashby": ("token",), "lever": ("token",), "smartrecruiters": ("token",),
    "workable": ("token",), "recruitee": ("token",), "amazon": (), "workday": ("tenant", "site", "shard"),
    "eightfold": ("host", "domain"), "oracle_cloud": ("host", "site"), "goldman_higher": (), "apple_jobs": (),
    "ibm_careers": (), "deshaw": (),
}
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "companies.yaml"


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Company:
    id: str
    name: str
    sector: str
    size: str
    careers_url: str
    source: dict[str, Any]
    source_status: str
    sponsorship_class: str
    evidence: tuple[dict[str, Any], ...]
    active: bool
    industry: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def ats(self) -> str:
        return str(self.source.get("ats", ""))

    @property
    def scannable(self) -> bool:
        return (self.active and self.sponsorship_class in ELIGIBLE_CLASSES and bool(self.evidence)
                and self.source_status in SCANNABLE_STATUSES and self.ats in SUPPORTED_ATS
                and all(self.source.get(f) for f in REQUIRED_SOURCE_FIELDS.get(self.ats, ("token",))))

    @property
    def recheck_only(self) -> bool:
        return self.source_status in RECHECK_STATUSES

    def source_config(self) -> dict[str, Any]:
        """Flat dict consumed by adapters."""
        return {"id": self.id, "name": self.name, **self.source}


def _validate(entry: dict[str, Any], index: int) -> list[str]:
    problems = []
    where = f"companies[{index}] ({entry.get('name', '?')})"
    for key in ("id", "name", "sector", "source", "source_status", "sponsorship", "active"):
        if key not in entry:
            problems.append(f"{where}: missing '{key}'")
    if problems:
        return problems
    if not isinstance(entry["source"], dict) or "ats" not in entry["source"]:
        problems.append(f"{where}: source must be a mapping with 'ats'")
    if entry["source_status"] not in SOURCE_STATUSES:
        problems.append(f"{where}: unknown source_status '{entry['source_status']}'")
    sp = entry["sponsorship"] or {}
    if sp.get("class") not in ELIGIBLE_CLASSES:
        problems.append(f"{where}: sponsorship.class '{sp.get('class')}' is not an eligible class")
    for ev in sp.get("evidence") or []:
        if ev.get("type") not in EVIDENCE_TYPES:
            problems.append(f"{where}: unknown evidence type '{ev.get('type')}'")
    if not isinstance(entry["active"], bool):
        problems.append(f"{where}: active must be true/false")
    if entry["active"]:
        if not sp.get("evidence"):
            problems.append(f"{where}: active without sponsorship evidence")
        if entry["source_status"] not in SCANNABLE_STATUSES:
            problems.append(f"{where}: active but source_status is '{entry['source_status']}'")
        ats = (entry["source"] or {}).get("ats")
        if ats not in SUPPORTED_ATS:
            problems.append(f"{where}: active but no adapter for ats '{ats}'")
        else:
            missing = [f for f in REQUIRED_SOURCE_FIELDS[ats] if not entry["source"].get(f)]
            if missing:
                problems.append(f"{where}: active {ats} source missing {missing}")
    return problems


def load_registry(path: str | Path = DEFAULT_PATH) -> list[Company]:
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if data.get("schema_version") != 2:
        raise RegistryError("config/companies.yaml must declare schema_version: 2")
    entries = data.get("companies") or []
    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_boards: dict[tuple, str] = {}
    companies = []
    for i, entry in enumerate(entries):
        problems += _validate(entry, i)
        if entry.get("id") in seen_ids:
            problems.append(f"duplicate id '{entry.get('id')}'")
        seen_ids.add(entry.get("id"))
        src = entry.get("source") or {}
        board = tuple(sorted((k, str(v)) for k, v in src.items() if k != "queries"))
        if entry.get("active") and len(board) > 1:
            if board in seen_boards:
                problems.append(f"duplicate active board {dict(board)} for '{entry.get('name')}' and '{seen_boards[board]}'")
            seen_boards[board] = entry.get("name")
    if problems:
        raise RegistryError("invalid registry:\n  " + "\n  ".join(problems))
    for entry in entries:
        sp = entry["sponsorship"]
        companies.append(Company(
            id=entry["id"], name=entry["name"], sector=entry["sector"], size=str(entry.get("size", "")),
            careers_url=entry.get("careers_url", ""), source=dict(entry["source"]),
            source_status=entry["source_status"], sponsorship_class=sp["class"],
            evidence=tuple(sp.get("evidence") or ()), active=entry["active"],
            industry=entry.get("industry", ""), raw=entry))
    return companies


def scannable(companies: list[Company]) -> list[Company]:
    return [c for c in companies if c.scannable]
