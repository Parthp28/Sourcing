"""Fetch job postings from public, unauthenticated career-board endpoints.

Each adapter turns one registry source into Job objects. Adapters whose list endpoint lacks
descriptions or full locations (Workday, SmartRecruiters, Eightfold, Oracle) mark jobs
`needs_detail`; the pipeline calls `hydrate()` only for jobs whose title already passed, so
detail requests stay proportional to relevant postings.

Every response is validated: an unexpected shape raises ParseError, an HTTP failure raises a
typed FetchError, and an empty list is a successful empty board.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote

from job_pulse.http import FetchError, HttpClient, ParseError
from job_pulse.locations import Place


@dataclass
class Job:
    company: str
    company_id: str
    ats: str
    job_id: str
    title: str
    places: list[Place]
    url: str
    description: str = ""
    posted: str = ""            # YYYY-MM-DD when the ATS provides a real posting date
    employment_type: str = ""   # Full-time | Internship | Part-time | Contract | Temporary
    work_type: str = ""         # Remote | Hybrid | Onsite
    needs_detail: bool = False
    detail_ref: dict[str, Any] = field(default_factory=dict, repr=False)
    # Where the description came from: listing | detail | summary (teaser only) | none (not fetched)
    description_source: str = "listing"
    requisition_id: str = ""    # employer requisition number when the ATS exposes one

    @property
    def key(self) -> str:
        return f"{self.company_id}:{self.job_id}"

    @property
    def legacy_key(self) -> str:
        # Key format used by Sourcing v1 rows already in the sheet.
        return f"{self.company}:{self.job_id}"

    @property
    def location(self) -> str:
        seen: list[str] = []
        for place in self.places:
            text = place.text or place.country
            if text.strip().lower() in ("n/a", "na", "none", "-", "tbd"):
                continue
            if text and text not in seen:
                seen.append(text)
        return "; ".join(seen)


# --- helpers ---------------------------------------------------------------------------------
def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ParseError(message)


def _date_from_ms(value: Any) -> str:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return ""
    if ts > 1e12:
        ts /= 1000.0
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _date_prefix(value: Any) -> str:
    text = str(value or "")
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""


def _date_words(value: Any) -> str:
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def employment_type(title: str, explicit: str = "") -> str:
    text = f"{explicit} {title}".lower()
    if re.search(r"\b(intern|internship|co-?op|summer analyst|summer associate)\b", text):
        return "Internship"
    if re.search(r"\b(contract|contractor|temporary|temp|fixed[- ]term)\b", text):
        return "Contract"
    if re.search(r"part[\s_-]?time", text):
        return "Part-time"
    if re.search(r"full[\s_-]?time|regular|permanent", text) or not explicit:
        return "Full-time"
    return ""  # unrecognized ATS value: leave unspecified rather than guess


def work_type(location: str, explicit: str = "") -> str:
    text = f"{explicit} {location}".lower()
    if "hybrid" in text:
        return "Hybrid"
    if re.search(r"remote|telecommut|work from home|distributed", text):
        return "Remote"
    return "Onsite"


# --- adapters ----------------------------------------------------------------------------------
class Adapter:
    name = ""
    detail_cap = 60  # max detail calls per source per run
    # True when one successful list call returns the employer's whole board (used for closed-job
    # detection); query-based sources (Workday, Amazon, Eightfold, Oracle ...) are never complete.
    complete_listing = False

    def __init__(self, http: HttpClient):
        self.http = http
        self.truncated = False  # set when pagination stopped at a cap before the reported total

    def list_jobs(self, src: dict[str, Any]) -> list[Job]:
        raise NotImplementedError

    def hydrate(self, job: Job) -> Job:
        return job


class Greenhouse(Adapter):
    name = "greenhouse"
    complete_listing = True

    def list_jobs(self, src):
        token = src["token"]
        data = self.http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
        _require(isinstance(data, dict) and isinstance(data.get("jobs"), list), "greenhouse: missing jobs list")
        jobs = []
        for j in data["jobs"]:
            loc = ((j.get("location") or {}).get("name") or "").strip()
            places = [Place(loc)] if loc else []
            for office in j.get("offices") or []:
                text = (office.get("location") or office.get("name") or "").strip()
                if text and text != loc:
                    places.append(Place(text))
            emp = ""
            for md in j.get("metadata") or []:
                if re.search(r"employment|job\s+type|time\s+type", str(md.get("name", "")), re.I):
                    emp = str(md.get("value") or "")
            title = j.get("title", "")
            jobs.append(Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("id", "")),
                title=title, places=places, url=j.get("absolute_url", ""), description=j.get("content") or "",
                posted=_date_prefix(j.get("first_published") or ""), employment_type=employment_type(title, emp),
                work_type=work_type(loc, title), requisition_id=str(j.get("requisition_id") or "")))
        return jobs


class Ashby(Adapter):
    name = "ashby"
    complete_listing = True

    def list_jobs(self, src):
        data = self.http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(src['token'])}?includeCompensation=false")
        _require(isinstance(data, dict) and isinstance(data.get("jobs"), list), "ashby: missing jobs list")
        jobs = []
        for j in data["jobs"]:
            if j.get("isListed") is False:
                continue
            country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
            places = [Place(j.get("location") or "", country)]
            for sec in j.get("secondaryLocations") or []:
                sc = (((sec.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
                places.append(Place(sec.get("location") or "", sc))
            title = j.get("title", "")
            explicit_work = "remote" if j.get("isRemote") else (j.get("workplaceType") or "")
            jobs.append(Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("id", "")),
                title=title, places=[p for p in places if p.text or p.country],
                url=j.get("jobUrl") or j.get("applyUrl") or "",
                description=j.get("descriptionPlain") or j.get("descriptionHtml") or "",
                posted=_date_prefix(j.get("publishedAt")), employment_type=employment_type(title, j.get("employmentType") or ""),
                work_type=work_type(j.get("location") or "", explicit_work)))
        return jobs


class Lever(Adapter):
    name = "lever"
    complete_listing = True

    def list_jobs(self, src):
        host = "api.eu.lever.co" if src.get("region") == "eu" else "api.lever.co"
        data = self.http.get_json(f"https://{host}/v0/postings/{src['token']}?mode=json")
        _require(isinstance(data, list), f"lever: expected list, got {type(data).__name__}")
        jobs = []
        for j in data:
            cat = j.get("categories") or {}
            primary = cat.get("location") or ""
            places = [Place(primary, j.get("country") or "")]
            for loc in cat.get("allLocations") or []:
                if loc and loc != primary:
                    places.append(Place(loc))
            lists = " ".join(f"<h3>{li.get('text', '')}</h3>{li.get('content', '')}" for li in j.get("lists") or [])
            title = j.get("text", "")
            jobs.append(Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("id", "")),
                title=title, places=[p for p in places if p.text or p.country], url=j.get("hostedUrl", ""),
                description=f"{j.get('description') or j.get('descriptionPlain') or ''} {lists} {j.get('additional') or ''}",
                posted=_date_from_ms(j.get("createdAt")), employment_type=employment_type(title, cat.get("commitment") or ""),
                work_type=work_type(primary, j.get("workplaceType") or "")))
        return jobs


class Workday(Adapter):
    """Public Workday CXS endpoints. Registry gives tenant, site and shard (wd1, wd5, wd12 ...)."""

    name = "workday"
    page_size = 20
    max_pages = 3
    detail_cap = 40
    default_queries = ("software engineer", "data", "machine learning", "quantitative", "developer",
                       "intern", "new grad")

    def _base(self, src):
        return f"https://{src['tenant']}.{src['shard']}.myworkdayjobs.com"

    @staticmethod
    def us_facet(facets: Any) -> tuple[str, str] | None:
        """Find the tenant's country facet value for the United States (facet names vary by tenant)."""
        stack = list(facets or [])
        while stack:
            facet = stack.pop()
            if not isinstance(facet, dict):
                continue
            param = str(facet.get("facetParameter") or "")
            label = f"{param} {facet.get('descriptor') or ''}"
            for value in facet.get("values") or []:
                if isinstance(value, dict) and "facetParameter" in value:
                    stack.append(value)
                elif (re.search(r"country", label, re.I) and isinstance(value, dict)
                      and str(value.get("descriptor", "")).strip() in ("United States of America", "United States")
                      and value.get("id")):
                    return param, str(value["id"])
        return None

    def list_jobs(self, src):
        base = self._base(src)
        url = f"{base}/wday/cxs/{src['tenant']}/{src['site']}/jobs"
        seen: dict[str, Job] = {}
        facets: dict[str, list[str]] = {}
        probe = self.http.post_json(url, {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
        _require(isinstance(probe, dict) and isinstance(probe.get("jobPostings"), list), "workday: missing jobPostings")
        us = self.us_facet(probe.get("facets"))
        if us:
            facets = {us[0]: [us[1]]}  # server-side US filter: fewer pages, same verification afterwards
        for query in src.get("queries") or self.default_queries:
            for page in range(self.max_pages):
                data = self.http.post_json(url, {"appliedFacets": facets, "limit": self.page_size,
                                                 "offset": page * self.page_size, "searchText": query})
                _require(isinstance(data, dict) and isinstance(data.get("jobPostings"), list), "workday: missing jobPostings")
                for p in data["jobPostings"]:
                    path = p.get("externalPath") or ""
                    if not path or path in seen:
                        continue
                    req = next((b for b in p.get("bulletFields") or [] if re.match(r"^[A-Z]*-?\d", str(b))), "")
                    job_id = req or path.rsplit("_", 1)[-1]
                    title = p.get("title", "")
                    seen[path] = Job(
                        company=src["name"], company_id=src["id"], ats=self.name, job_id=job_id, title=title,
                        places=[Place(p.get("locationsText") or "")], url=f"{base}/en-US/{src['site']}{path}",
                        employment_type=employment_type(title), needs_detail=True, description_source="none",
                        requisition_id=req, detail_ref={"url": f"{base}/wday/cxs/{src['tenant']}/{src['site']}{path}"})
                total = data.get("total") or 0
                if (page + 1) * self.page_size >= total:
                    break
            else:
                self.truncated = True
        return list(seen.values())

    def hydrate(self, job):
        data = self.http.get_json(job.detail_ref["url"])
        info = (data or {}).get("jobPostingInfo")
        _require(isinstance(info, dict), "workday: missing jobPostingInfo")
        country = (info.get("country") or {}).get("descriptor", "") if isinstance(info.get("country"), dict) else ""
        places = [Place(info.get("location") or "", country)]
        places += [Place(x) for x in info.get("additionalLocations") or []]
        job.places = [p for p in places if p.text or p.country]
        job.description = info.get("jobDescription") or ""
        job.posted = _date_prefix(info.get("startDate"))
        job.url = info.get("externalUrl") or job.url
        job.requisition_id = str(info.get("jobReqId") or job.requisition_id)
        job.employment_type = employment_type(job.title, info.get("timeType") or "")
        job.work_type = work_type(info.get("location") or "", info.get("remoteType") or "")
        job.needs_detail = False
        job.description_source = "detail"
        return job


class Amazon(Adapter):
    name = "amazon"
    max_offset = 500

    def list_jobs(self, src):
        queries = src.get("queries") or [src.get("token") or "software development engineer"]
        seen: dict[str, Job] = {}
        for query in queries:
            offset = 0
            while offset < self.max_offset:
                url = ("https://www.amazon.jobs/en/search.json?country=USA&result_limit=100&sort=recent"
                       f"&base_query={quote(query)}&offset={offset}")
                data = self.http.get_json(url)
                _require(isinstance(data, dict) and isinstance(data.get("jobs"), list), "amazon: missing jobs")
                for j in data["jobs"]:
                    jid = str(j.get("id_icims") or j.get("job_id") or "")
                    if not jid or jid in seen:
                        continue
                    title = j.get("title", "")
                    desc = (f"{j.get('description') or ''}<h3>Basic Qualifications</h3>{j.get('basic_qualifications') or ''}"
                            f"<h3>Preferred Qualifications</h3>{j.get('preferred_qualifications') or ''}")
                    seen[jid] = Job(
                        company=src["name"], company_id=src["id"], ats=self.name, job_id=jid, title=title,
                        places=[Place(j.get("normalized_location") or j.get("location") or "", j.get("country_code") or "")],
                        url=f"https://www.amazon.jobs{j.get('job_path', '')}", description=desc,
                        posted=_date_words(j.get("posted_date")),
                        employment_type=employment_type(title, j.get("job_schedule_type") or ""),
                        work_type=work_type(j.get("normalized_location") or ""))
                hits = data.get("hits") or 0
                offset += 100
                if not data["jobs"] or offset >= hits:
                    break
            else:
                self.truncated = True
        return list(seen.values())


class SmartRecruiters(Adapter):
    name = "smartrecruiters"
    complete_listing = True
    max_pages = 10

    def list_jobs(self, src):
        token = src["token"]
        jobs: list[Job] = []
        for page in range(self.max_pages):
            data = self.http.get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100&offset={page * 100}")
            _require(isinstance(data, dict) and isinstance(data.get("content"), list), "smartrecruiters: missing content")
            for j in data["content"]:
                loc = j.get("location") or {}
                text = ", ".join(filter(None, [loc.get("city"), loc.get("region")])) or loc.get("fullLocation") or ""
                title = j.get("name", "")
                jobs.append(Job(
                    company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("id", "")), title=title,
                    places=[Place(text, (loc.get("country") or "").upper())],
                    url=f"https://jobs.smartrecruiters.com/{token}/{j.get('id', '')}",
                    posted=_date_prefix(j.get("releasedDate")),
                    employment_type=employment_type(title, (j.get("typeOfEmployment") or {}).get("label", "")),
                    work_type=work_type(text, "remote" if loc.get("remote") else ""), needs_detail=True,
                    description_source="none",
                    detail_ref={"url": f"https://api.smartrecruiters.com/v1/companies/{token}/postings/{j.get('id', '')}"}))
            if (page + 1) * 100 >= (data.get("totalFound") or 0):
                break
        else:
            self.truncated = True
        return jobs

    def hydrate(self, job):
        data = self.http.get_json(job.detail_ref["url"])
        sections = ((data or {}).get("jobAd") or {}).get("sections")
        _require(isinstance(sections, dict), "smartrecruiters: missing jobAd.sections")
        job.description = " ".join(f"<h3>{(v or {}).get('title', '')}</h3>{(v or {}).get('text', '')}" for v in sections.values())
        job.url = data.get("postingUrl") or data.get("applyUrl") or job.url
        job.needs_detail = False
        job.description_source = "detail"
        return job


class Workable(Adapter):
    name = "workable"
    complete_listing = True

    def list_jobs(self, src):
        data = self.http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{src['token']}?details=true")
        _require(isinstance(data, dict) and isinstance(data.get("jobs"), list), "workable: missing jobs")
        jobs = []
        for j in data["jobs"]:
            text = ", ".join(filter(None, [j.get("city"), j.get("state")]))
            title = j.get("title", "")
            jobs.append(Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("shortcode") or j.get("id") or ""),
                title=title, places=[Place(text, j.get("country") or "")], url=j.get("url") or j.get("shortlink") or "",
                description=f"{j.get('description') or ''} {j.get('requirements') or ''} {j.get('benefits') or ''}",
                posted=_date_prefix(j.get("published_on")), employment_type=employment_type(title, j.get("employment_type") or ""),
                work_type=work_type(text, "remote" if j.get("telecommuting") else "")))
        return jobs


class Recruitee(Adapter):
    name = "recruitee"
    complete_listing = True

    def list_jobs(self, src):
        data = self.http.get_json(f"https://{src['token']}.recruitee.com/api/offers/")
        _require(isinstance(data, dict) and isinstance(data.get("offers"), list), "recruitee: missing offers")
        jobs = []
        for j in data["offers"]:
            title = j.get("title", "")
            jobs.append(Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=str(j.get("id", "")), title=title,
                places=[Place(j.get("location") or "", j.get("country_code") or "")],
                url=j.get("careers_url") or "", description=f"{j.get('description') or ''} {j.get('requirements') or ''}",
                posted=_date_prefix(j.get("published_at") or j.get("created_at")),
                employment_type=employment_type(title, j.get("employment_type_code") or ""),
                work_type=work_type(j.get("location") or "", "remote" if j.get("remote") else "")))
        return jobs


class Eightfold(Adapter):
    """Eightfold career sites. api 'v2' (/api/apply/v2/jobs) or 'pcsx' (/api/pcsx/search)."""

    name = "eightfold"
    max_pages = 10
    detail_cap = 40
    default_queries = ("software engineer", "data", "machine learning", "intern", "new grad", "quantitative")

    def list_jobs(self, src):
        host, domain, api = src["host"], src["domain"], src.get("api", "v2")
        seen: dict[str, Job] = {}
        for query in src.get("queries") or self.default_queries:
            start = 0
            for _ in range(self.max_pages):
                if api == "pcsx":
                    data = self.http.get_json(f"https://{host}/api/pcsx/search?domain={domain}&query={quote(query)}"
                                              f"&location={quote('United States')}&start={start}")
                    _require(isinstance(data, dict) and isinstance((data.get("data") or {}).get("positions"), list),
                             "eightfold pcsx: missing data.positions")
                    positions, count = data["data"]["positions"], data["data"].get("count") or 0
                else:
                    data = self.http.get_json(f"https://{host}/api/apply/v2/jobs?domain={domain}&start={start}&num=20"
                                              f"&query={quote(query)}&location={quote('United States')}")
                    _require(isinstance(data, dict) and isinstance(data.get("positions"), list), "eightfold v2: missing positions")
                    positions, count = data["positions"], data.get("count") or 0
                for p in positions:
                    pid = str(p.get("id") or "")
                    if not pid or pid in seen:
                        continue
                    seen[pid] = self._job(src, p)
                start += len(positions)
                if not positions or start >= count:
                    break
            else:
                self.truncated = True
        return list(seen.values())

    def _job(self, src, p):
        host, domain, api = src["host"], src["domain"], src.get("api", "v2")
        places = []
        for loc in p.get("standardizedLocations") or []:
            parts = [x.strip() for x in str(loc).split(",")]
            country = parts[-1] if parts and len(parts[-1]) == 2 and parts[-1].isupper() else ""
            places.append(Place(loc, country))
        if not places:
            places = [Place(loc) for loc in (p.get("locations") or [p.get("location") or ""]) if loc]
        pid = str(p.get("id"))
        title = p.get("name") or p.get("posting_name") or ""
        if api == "pcsx":
            url = f"https://{host}{p.get('positionUrl') or f'/careers/job/{pid}'}"
            detail = f"https://{host}/api/pcsx/position_details?position_id={pid}&domain={domain}&hl=en"
            posted = _date_from_ms(p.get("postedTs"))
        else:
            url = p.get("canonicalPositionUrl") or f"https://{host}/careers/job/{pid}"
            detail = f"https://{host}/api/apply/v2/jobs/{pid}?domain={domain}"
            posted = _date_from_ms(p.get("t_create"))
        return Job(company=src["name"], company_id=src["id"], ats=self.name,
                   job_id=str(p.get("ats_job_id") or p.get("atsJobId") or p.get("displayJobId") or pid), title=title,
                   places=places, url=url, posted=posted, employment_type=employment_type(title),
                   work_type=work_type(" ".join(pl.text for pl in places), p.get("work_location_option") or p.get("workLocationOption") or ""),
                   needs_detail=True, description_source="none", detail_ref={"url": detail, "api": api})

    def hydrate(self, job):
        data = self.http.get_json(job.detail_ref["url"])
        body = data.get("data") if job.detail_ref.get("api") == "pcsx" else data
        _require(isinstance(body, dict), "eightfold: missing position detail")
        job.description = body.get("jobDescription") or body.get("job_description") or ""
        job.url = body.get("publicUrl") or body.get("canonicalPositionUrl") or job.url
        job.needs_detail = False
        job.description_source = "detail"
        return job


class OracleCloud(Adapter):
    """Oracle Cloud Recruiting candidate-experience REST (public, unauthenticated)."""

    name = "oracle_cloud"
    page_size = 25
    max_pages = 4
    detail_cap = 40
    default_queries = ("software engineer", "data", "machine learning", "quantitative", "intern", "analyst program")

    def list_jobs(self, src):
        host, site = src["host"], src["site"]
        api = f"https://{host}/hcmRestApi/resources/latest"
        seen: dict[str, Job] = {}
        for query in src.get("queries") or self.default_queries:
            for page in range(self.max_pages):
                finder = (f'findReqs;siteNumber={site},keyword="{query}",limit={self.page_size},'
                          f'offset={page * self.page_size},sortBy=POSTING_DATES_DESC')
                data = self.http.get_json(f"{api}/recruitingCEJobRequisitions?onlyData=true"
                                          f"&expand=requisitionList.secondaryLocations&finder={quote(finder, safe=';=,')}")
                items = (data or {}).get("items")
                _require(isinstance(items, list) and items and isinstance(items[0].get("requisitionList"), list),
                         "oracle: missing requisitionList")
                reqs = items[0]["requisitionList"]
                for r in reqs:
                    rid = str(r.get("Id") or "")
                    if not rid or rid in seen:
                        continue
                    places = [Place(r.get("PrimaryLocation") or "", r.get("PrimaryLocationCountry") or "")]
                    places += [Place(s.get("Name") or "", s.get("CountryCode") or "") for s in r.get("secondaryLocations") or []]
                    title = r.get("Title") or ""
                    seen[rid] = Job(
                        company=src["name"], company_id=src["id"], ats=self.name, job_id=rid, title=title,
                        places=[p for p in places if p.text or p.country],
                        url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{rid}",
                        posted=_date_prefix(r.get("PostedDate")),
                        employment_type=employment_type(title, r.get("JobSchedule") or ""),
                        work_type=work_type(r.get("PrimaryLocation") or "", r.get("WorkplaceType") or ""), needs_detail=True,
                        description_source="none", requisition_id=rid,
                        detail_ref={"url": f"{api}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
                                           f"&finder={quote(f'ById;Id=\"{rid}\",siteNumber={site}', safe=';=,')}"})
                total = items[0].get("TotalJobsCount") or 0
                if not reqs or (page + 1) * self.page_size >= total:
                    break
            else:
                self.truncated = True
        return list(seen.values())

    def hydrate(self, job):
        data = self.http.get_json(job.detail_ref["url"])
        items = (data or {}).get("items")
        _require(isinstance(items, list) and items, "oracle: missing requisition detail")
        d = items[0]
        job.description = (f"{d.get('ExternalDescriptionStr') or ''}<h3>Qualifications</h3>{d.get('ExternalQualificationsStr') or ''}"
                           f"<h3>Responsibilities</h3>{d.get('ExternalResponsibilitiesStr') or ''}")
        job.needs_detail = False
        job.description_source = "detail"
        return job


def _embedded_json(html_text: str, pattern: str, what: str) -> Any:
    """Parse JSON a public career page embeds for its own rendering (no scripts are executed)."""
    import json as _json
    m = re.search(pattern, html_text or "", re.S)
    _require(m is not None, f"{what}: embedded data not found")
    raw = m.group(1)
    try:
        if raw.startswith('"'):
            raw = _json.loads(raw)            # a JS string literal around the JSON document
        return _json.loads(raw)
    except ValueError as error:
        raise ParseError(f"{what}: embedded data unreadable: {error}")


class GoldmanHigher(Adapter):
    """Goldman Sachs careers (higher.gs.com): the public role-search API behind the site.

    One query lists every open early-career and professional role with its description, so the
    listing is complete and no detail requests are needed."""

    name = "goldman_higher"
    complete_listing = True
    page_size = 50
    max_pages = 40
    url = "https://api-higher.gs.com/gateway/api/v1/graphql"
    query = ("query RoleSearch($input: RoleSearchQueryInput!) { roleSearch(searchQueryInput: $input) { totalCount "
             "items { roleId jobTitle descriptionHtml corporateTitle locations { city state country } "
             "externalSource { sourceId } } } }")

    def list_jobs(self, src):
        jobs: dict[str, Job] = {}
        for page in range(self.max_pages):
            variables = {"input": {"page": {"pageSize": self.page_size, "pageNumber": page}, "filters": [],
                                   "experiences": src.get("experiences") or ["EARLY_CAREER", "PROFESSIONAL"],
                                   "searchTerm": ""}}
            data = self.http.post_json(self.url, {"query": self.query, "variables": variables})
            search = ((data or {}).get("data") or {}).get("roleSearch")
            _require(isinstance(search, dict) and isinstance(search.get("items"), list), "goldman: missing roleSearch.items")
            for r in search["items"]:
                rid = str(r.get("roleId") or "")
                if not rid or rid in jobs:
                    continue
                places = [Place(", ".join(x for x in (loc.get("city"), loc.get("state")) if x), loc.get("country") or "")
                          for loc in r.get("locations") or []]
                title = r.get("jobTitle") or ""
                jobs[rid] = Job(
                    company=src["name"], company_id=src["id"], ats=self.name, job_id=rid, title=title,
                    places=[p for p in places if p.text or p.country], url=f"https://higher.gs.com/roles/{rid}",
                    description=r.get("descriptionHtml") or "", employment_type=employment_type(title),
                    work_type=work_type(" ".join(p.text for p in places)),
                    requisition_id=str((r.get("externalSource") or {}).get("sourceId") or ""))
            if not search["items"] or (page + 1) * self.page_size >= (search.get("totalCount") or 0):
                break
        else:
            self.truncated = True
        return list(jobs.values())


APPLE_DATA = r'window\.__staticRouterHydrationData\s*=\s*JSON\.parse\(("(?:[^"\\]|\\.)*")\)'


class AppleJobs(Adapter):
    """jobs.apple.com public search and job pages (the data each page embeds for rendering).

    Search is query-scoped and newest-first; results carry a summary, the job page the full text."""

    name = "apple_jobs"
    max_pages = 4
    detail_cap = 40
    # Apple's search matches any query word anywhere in the posting and sorts newest first, so
    # narrow queries plus a small page cap cover new postings each run.
    default_queries = ("internship", "university graduate", "machine learning engineer", "software engineer",
                       "data scientist")

    def list_jobs(self, src):
        jobs: dict[str, Job] = {}
        for query in src.get("queries") or self.default_queries:
            for page in range(1, self.max_pages + 1):
                text = self.http.get_text(f"https://jobs.apple.com/en-us/search?search={quote(query)}"
                                          f"&location=united-states-USA&page={page}")
                search = ((_embedded_json(text, APPLE_DATA, "apple search").get("loaderData") or {}).get("search") or {})
                results = search.get("searchResults")
                _require(isinstance(results, list), "apple: missing searchResults")
                for r in results:
                    pid = str(r.get("positionId") or "")
                    if not pid or pid in jobs:
                        continue
                    places = [Place(loc.get("name") or loc.get("city") or "", loc.get("countryName") or "")
                              for loc in r.get("locations") or []]
                    title = r.get("postingTitle") or ""
                    jobs[pid] = Job(
                        company=src["name"], company_id=src["id"], ats=self.name, job_id=pid, title=title,
                        places=[p for p in places if p.text or p.country],
                        url=f"https://jobs.apple.com/en-us/details/{pid}/{r.get('transformedPostingTitle') or ''}",
                        description=r.get("jobSummary") or "", description_source="summary",
                        posted=_date_prefix(r.get("postDateInGMT")), employment_type=employment_type(title),
                        work_type="Remote" if str(r.get("homeOffice")).lower() == "true" else "Onsite",
                        requisition_id=str(r.get("reqId") or ""), needs_detail=True)
                if not results or page * 20 >= (search.get("totalRecords") or 0):
                    break
            else:
                self.truncated = True
        return list(jobs.values())

    def hydrate(self, job):
        text = self.http.get_text(job.url)
        details = (_embedded_json(text, APPLE_DATA, "apple job").get("loaderData") or {}).get("jobDetails") or {}
        data = details.get("jobsData")
        _require(isinstance(data, dict), "apple: missing jobsData")
        parts = [data.get("jobSummary"), data.get("description"),
                 "<h3>Minimum Qualifications</h3>" + str(data.get("minimumQualifications") or ""),
                 "<h3>Preferred Qualifications</h3>" + str(data.get("preferredQualifications") or ""),
                 "<h3>Education & Experience</h3>" + str(data.get("educationAndExperience") or "")]
        job.description = "\n".join(str(p).replace("\n", "<br>") for p in parts if p)
        job.description_source = "detail"
        job.needs_detail = False
        return job


class IBMCareers(Adapter):
    """IBM careers search API (public). Results include only a description summary; IBM's job pages
    answer automated requests with an empty challenge response, so descriptions stay partial and
    accepted IBM jobs are always REVIEW priority."""

    name = "ibm_careers"
    page_size = 100
    max_pages = 3
    url = "https://www-api.ibm.com/search/api/v2"
    default_queries = ("software engineer", "data", "machine learning", "intern", "entry level")

    def list_jobs(self, src):
        jobs: dict[str, Job] = {}
        for query in src.get("queries") or self.default_queries:
            for page in range(self.max_pages):
                body = {"appId": "careers", "scopes": ["careers2"], "size": self.page_size, "from": page * self.page_size,
                        "query": {"bool": {"must": [{"simple_query_string": {"query": query,
                                                                             "fields": ["title^3", "description^2", "body"]}}],
                                           "filter": [{"term": {"field_keyword_05": "United States"}}]}},
                        "lang": "zz", "localeSelector": {}, "sm": {"query": query, "lang": "zz"},
                        "_source": ["_id", "title", "url", "description", "field_keyword_05", "field_keyword_17",
                                    "field_keyword_18", "field_keyword_19"]}
                data = self.http.post_json(self.url, body)
                hits = ((data or {}).get("hits") or {})
                _require(isinstance(hits.get("hits"), list), "ibm: missing hits")
                for h in hits["hits"]:
                    s = h.get("_source") or {}
                    url = s.get("url") or ""
                    m = re.search(r"jobId=(\d+)", url)
                    if not m or m.group(1) in jobs:
                        continue
                    title = s.get("title") or ""
                    level = s.get("field_keyword_18") or ""
                    jobs[m.group(1)] = Job(
                        company=src["name"], company_id=src["id"], ats=self.name, job_id=m.group(1), title=title,
                        places=[Place(s.get("field_keyword_19") or "", s.get("field_keyword_05") or "")], url=url,
                        description=s.get("description") or "", description_source="summary",
                        employment_type=employment_type(title, "intern" if re.search(r"intern", level, re.I) else ""),
                        work_type=work_type(s.get("field_keyword_19") or "", s.get("field_keyword_17") or ""))
                total = (hits.get("total") or {}).get("value") or 0
                if not hits["hits"] or (page + 1) * self.page_size >= total:
                    break
            else:
                self.truncated = True
        return list(jobs.values())


NEXT_DATA = r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>'


class DEShaw(Adapter):
    """D. E. Shaw careers page: the page embeds every open role with its description (complete).
    Office names map to locations through the registry's `offices` setting."""

    name = "deshaw"
    complete_listing = True

    def list_jobs(self, src):
        text = self.http.get_text(src.get("url") or "https://www.deshaw.com/careers/choose-your-path")
        props = ((_embedded_json(text, NEXT_DATA, "deshaw").get("props") or {}).get("pageProps") or {})
        _require(isinstance(props.get("regularJobs"), list), "deshaw: missing regularJobs")
        offices = src.get("offices") or {}
        jobs: dict[str, Job] = {}
        for item in (props.get("regularJobs") or []) + (props.get("internships") or []):
            d = item.get("data") or {}
            jid = str(d.get("id") or item.get("id") or "")
            if not jid or jid in jobs or str(d.get("activeOnJobsListing", True)).lower() == "false":
                continue
            places = []
            for office in item.get("office") or []:
                name = office.get("name") or ""
                mapped = offices.get(name)
                places.append(Place(mapped, "US") if mapped else Place(name))
            title = d.get("displayName") or item.get("displayName") or ""
            status = ((d.get("jobMetadata") or {}).get("workStatus") or "")
            desc = d.get("jobDescription") or {}
            people = desc.get("peopleWeAreLookingFor") or []
            text = "\n".join([str(desc.get("websiteDescription") or ""),
                              "<h3>Responsibilities</h3>" + str(desc.get("responsibilitiesHtml") or desc.get("responsibilities") or ""),
                              "<h3>Qualifications</h3><ul>" + "".join(f"<li>{x}</li>" for x in people if x) + "</ul>"])
            jobs[jid] = Job(
                company=src["name"], company_id=src["id"], ats=self.name, job_id=jid, title=title, places=places,
                url=f"https://www.deshaw.com/careers/{d.get('jobUrl') or jid}", description=text,
                employment_type=employment_type(title, status), work_type=work_type(" ".join(p.text for p in places)))
        return list(jobs.values())


ADAPTERS: dict[str, Callable[[HttpClient], Adapter]] = {
    a.name: a for a in (Greenhouse, Ashby, Lever, Workday, Amazon, SmartRecruiters, Workable, Recruitee,
                        Eightfold, OracleCloud, GoldmanHigher, AppleJobs, IBMCareers, DEShaw)
}
SUPPORTED_ATS = frozenset(ADAPTERS)


def adapter_for(ats: str, http: HttpClient) -> Adapter:
    if ats not in ADAPTERS:
        raise FetchError(f"no adapter for ATS '{ats}'")
    return ADAPTERS[ats](http)
