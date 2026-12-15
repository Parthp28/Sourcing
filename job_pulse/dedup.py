"""Job identity and duplicate detection.

A job is a duplicate of one already tracked only on strong evidence:
  1. same stable job key: "<registry id>:<ATS job id>" (unchanged when the title, URL or
     description changes, so an edited posting is not re-added); Sourcing v1 keys
     ("<display name>:<job id>") are honoured too;
  2. same canonical application URL (tracking parameters removed);
  3. same employer requisition number (Workday jobReqId, Greenhouse requisition_id, Oracle Id):
     a repost of one requisition under a new posting id;
  4. within one run, the same employer, normalized title, location AND identical description
     text listed on a *different* career board.

Not duplicates: postings that share employer, title and location but have different requisition
ids or posting ids on the same board. Employers often open several identical requisitions for
different teams; each is kept. When their descriptions are also identical the record is annotated
as a possible repost, but nothing is suppressed.

Limits: repost detection across runs relies on requisition numbers and URLs, which are only
available for some ATSs (Lever, Ashby, Eightfold and Amazon expose no separate requisition
number). A repost that receives a new posting id, a new URL and no requisition number is
treated as a new job. Descriptions of jobs tracked in earlier runs are not stored.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = re.compile(
    r"^(utm_\w+|gh_src|source|src|ref|referrer|refer|lever-source|lever-origin|lever-via|trk|trkid|"
    r"gclid|fbclid|mc_cid|mc_eid|_hsenc|_hsmi|hsa_\w+|campaign|medium|iis|iisn|codes|ashby_jid_src|"
    r"t|amp|share|sharing|cmp|ccuid|ss)$", re.I)


def canonical_url(url: str) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not TRACKING_PARAMS.match(k)]
    return urlunsplit((parts.scheme.lower() or "https", parts.netloc.lower(), parts.path.rstrip("/") or "/",
                       urlencode(query), ""))


_TITLE_NOISE = re.compile(r"\((?:remote|hybrid|onsite|on-site|us|usa)[^)]*\)|\b(?:req|job)\s*(?:id)?\s*[:#]?\s*[a-z]*\d+\b|"
                          r"\bjr\d+\b|\br\d{4,}\b", re.I)


def normalize_title(title: str) -> str:
    t = _TITLE_NOISE.sub(" ", (title or "").lower())
    t = re.sub(r"[^a-z0-9+#]+", " ", t)
    return " ".join(t.split())


def normalize_location(location: str) -> str:
    first = re.split(r"[;|]", location or "")[0].lower()
    first = re.sub(r"\b(united states( of america)?|usa|us)\b", " ", first)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", first).split())


def fingerprint(company_id: str, title: str, location: str) -> str:
    return f"{company_id}|{normalize_title(title)}|{normalize_location(location)}"


def description_hash(description: str) -> str:
    text = re.sub(r"<[^>]+>", " ", description or "").lower()
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    return hashlib.sha1(text.encode()).hexdigest()[:16] if len(text) > 40 else ""


def requisition_key(company_id: str, requisition_id: str) -> str:
    req = (requisition_id or "").strip().lower()
    return f"{company_id}|{req}" if req else ""


@dataclass
class SeenIndex:
    keys: set[str] = field(default_factory=set)
    urls: set[str] = field(default_factory=set)
    requisitions: set[str] = field(default_factory=set)
    # Run-local: fingerprint -> list of (board, description hash, job key) accepted in this run.
    run_postings: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)

    def tracked(self, key: str, legacy_key: str = "") -> bool:
        return key in self.keys or bool(legacy_key and legacy_key in self.keys)

    def duplicate_reason(self, key: str, legacy_key: str, url: str = "", requisition: str = "",
                         fp: str = "", board: str = "", desc_hash: str = "") -> str:
        if key in self.keys:
            return "already tracked (job key)"
        if legacy_key and legacy_key in self.keys:
            return "already tracked (v1 job key)"
        if url and canonical_url(url) in self.urls:
            return "same application URL"
        if requisition and requisition in self.requisitions:
            return "same requisition (repost)"
        if fp and desc_hash:
            for other_board, other_hash, _ in self.run_postings.get(fp, []):
                if other_board != board and other_hash == desc_hash:
                    return "same posting on another career board"
        return ""

    def possible_repost_of(self, fp: str, board: str, desc_hash: str) -> str:
        """Same board, same title/location/description, different id: kept, but annotated."""
        if not desc_hash:
            return ""
        for other_board, other_hash, other_key in self.run_postings.get(fp, []):
            if other_board == board and other_hash == desc_hash:
                return other_key
        return ""

    def add(self, key: str, url: str = "", requisition: str = "", fp: str = "", board: str = "",
            desc_hash: str = "") -> None:
        self.keys.add(key)
        if url:
            self.urls.add(canonical_url(url))
        if requisition:
            self.requisitions.add(requisition)
        if fp:
            self.run_postings.setdefault(fp, []).append((board, desc_hash, key))

    def to_state(self) -> dict[str, list[str]]:
        return {"keys": sorted(self.keys), "urls": sorted(self.urls), "requisitions": sorted(self.requisitions)}

    @classmethod
    def from_state(cls, state: dict) -> "SeenIndex":
        return cls(set(state.get("keys", [])), set(state.get("urls", [])), set(state.get("requisitions", [])))
