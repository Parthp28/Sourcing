"""End-to-end pipeline invariants with fake HTTP (no network, no Sheets)."""

import unittest

from job_pulse.dedup import SeenIndex
from job_pulse.profile import Profile
from job_pulse.locations import classify_location
from job_pulse.pipeline import run_scan
from job_pulse.registry import Company
from tests.helpers import FakeResponse, client

GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true"


LONG = "<p>" + "You will design, build and operate reliable services with a small team. " * 6 + "</p>"
MS = Profile("masters", None)


def gh_job(i, title, location, content=LONG):
    return {"id": i, "title": title, "location": {"name": location}, "absolute_url": f"https://acme.com/jobs/{i}?gh_src=x",
            "content": content, "first_published": "2026-12-01T00:00:00Z"}


def company(cid, active=True, status="verified", token=None):
    return Company(id=cid, name=cid.title(), sector="Mid-size & Growth Tech", size="mid", careers_url="",
                   source={"ats": "greenhouse", "token": token or cid}, source_status=status,
                   sponsorship_class="HISTORICAL_SPONSOR", evidence=({"type": "dol_lca"},), active=active)


JOBS = [
    gh_job(1, "Software Engineer, New Grad", "San Francisco, CA"),
    gh_job(2, "Software Engineer", "London, UK"),
    gh_job(3, "Software Engineer", "Remote"),
    gh_job(4, "Machine Learning Engineer", "2 Locations"),
    gh_job(5, "Senior Software Engineer", "New York, NY"),
    gh_job(6, "Data Engineer", "Austin, TX", "<p>This position is not eligible for visa sponsorship.</p>"),
    gh_job(7, "Data Scientist", "Seattle, WA", "<p>Requires 6+ years of experience.</p>"),
    gh_job(13, "PhD Intern, Data Science", "New York, NY"),
    gh_job(8, "Quant Researcher", "Toronto, Ontario, Canada"),
    gh_job(9, "Backend Engineer", "Tbilisi, Georgia"),
    gh_job(10, "Software Engineer, New Grad", "San Francisco, CA"),   # repost of job 1 under a new id
    gh_job(11, "Software Engineer II", "Remote - US"),
    gh_job(12, "Platform Engineer", ""),
]


class PipelineTests(unittest.TestCase):
    def setUp(self):
        routes = {GH.format("acme"): FakeResponse(200, {"jobs": JOBS}),
                  GH.format("ghost"): FakeResponse(200, {"jobs": [gh_job(99, "Software Engineer", "Austin, TX")]})}
        self.http, self.session = client(routes=routes)

    def test_only_us_eligible_jobs_reach_output(self):
        result = run_scan([company("acme")], SeenIndex(), self.http, workers=1, profile=MS)
        got = sorted((r["key"], r["title"], r["location"], r["priority"]) for r in result.accepted)
        self.assertEqual(got, [("acme:1", "Software Engineer, New Grad", "San Francisco, CA", "HIGH"),
                               ("acme:10", "Software Engineer, New Grad", "San Francisco, CA", "HIGH"),
                               ("acme:11", "Software Engineer II", "Remote (US)", "MEDIUM")])
        for r in result.accepted:
            self.assertTrue(classify_location(r["location"]).accepted)
            self.assertNotIn("gh_src", r["url"])
            self.assertEqual(r["description_status"], "complete")
        # job 10 shares title, location and description with job 1 but is a separate posting: kept, annotated
        self.assertEqual(sum(result.duplicates.values()), 1)
        self.assertIn("possible repost", next(r for r in result.accepted if r["key"] in ("acme:1", "acme:10") and r["notes"])["notes"])
        stages = result.reports[0].rejected
        self.assertEqual(stages["location"], 6)
        self.assertEqual((stages["role"], stages["restriction"], stages["experience"], stages["education"]), (1, 1, 1, 1))
        self.assertEqual(result.reports[0].coverage, "scanned")

    def test_inactive_or_unverified_companies_are_never_requested(self):
        with self.assertRaises(ValueError):
            run_scan([company("ghost", active=False)], SeenIndex(), self.http)
        with self.assertRaises(ValueError):
            run_scan([company("ghost", status="rate_limited")], SeenIndex(), self.http)
        self.assertEqual(self.session.calls, [])

    def test_repeated_scan_adds_nothing_new(self):
        seen = SeenIndex()
        first = run_scan([company("acme")], seen, self.http, workers=1, profile=MS)
        second = run_scan([company("acme")], seen, self.http, workers=1, profile=MS)
        self.assertEqual(len(first.accepted), 3)
        self.assertEqual(second.accepted, [])

    def test_failed_board_is_reported_not_fatal(self):
        http, _ = client(routes={GH.format("acme"): FakeResponse(429, text="<html>")})
        result = run_scan([company("acme")], SeenIndex(), http, workers=1)
        self.assertEqual(result.reports[0].outcome, "rate_limited")
        self.assertEqual(result.reports[0].coverage, "failed")
        self.assertEqual(result.accepted, [])

    def test_one_requisition_posted_per_location_is_one_row_with_locations_noted(self):
        a = dict(gh_job(21, "Software Engineer, New Grad", "Austin, TX"), requisition_id="R-9")
        b = dict(gh_job(22, "Software Engineer, New Grad", "Denver, CO"), requisition_id="R-9")
        c = dict(gh_job(23, "Software Engineer, New Grad", "Austin, TX"), requisition_id="R-10")
        http, _ = client(routes={GH.format("acme"): FakeResponse(200, {"jobs": [a, b, c]})})
        result = run_scan([company("acme")], SeenIndex(), http, workers=1, profile=MS)
        self.assertEqual(len(result.accepted), 2)            # R-9 once, R-10 separately
        self.assertEqual(result.duplicates["same requisition (repost)"], 1)
        r9 = next(r for r in result.accepted if r["requisition_id"] == "R-9")
        self.assertIn("also listed:", r9["notes"])

    def test_cloudflare_challenge_is_reported_as_bot_challenge(self):
        http, _ = client(routes={GH.format("acme"): FakeResponse(429, text="<html>", headers={"cf-mitigated": "challenge"})})
        result = run_scan([company("acme")], SeenIndex(), http, workers=1)
        self.assertEqual(result.reports[0].outcome, "bot_challenge")

    def test_empty_board_is_successful_and_distinct(self):
        http, _ = client(routes={GH.format("acme"): FakeResponse(200, {"jobs": []})})
        result = run_scan([company("acme")], SeenIndex(), http, workers=1)
        self.assertEqual(result.reports[0].coverage, "empty")


WD = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Ext"


def wd_company():
    return Company(id="acme", name="Acme", sector="Banking", size="large", careers_url="",
                   source={"ats": "workday", "tenant": "acme", "site": "Ext", "shard": "wd1", "queries": ["software"]},
                   source_status="verified", sponsorship_class="HISTORICAL_SPONSOR", evidence=({"type": "dol_lca"},),
                   active=True)


def wd_posting(i, title, loc="Austin, TX"):
    return {"title": title, "externalPath": f"/job/x/{title.replace(' ', '-')}_R{i}", "locationsText": loc,
            "bulletFields": [f"R{i}"]}


def wd_detail(i, title, description=LONG, loc="Austin, TX"):
    return {"jobPostingInfo": {"title": title, "location": loc, "country": {"descriptor": "United States of America"},
                               "jobDescription": description, "jobReqId": f"R{i}", "startDate": "2026-12-01"}}


class DescriptionCompletenessTests(unittest.TestCase):
    def routes(self, postings, details):
        listing = {"total": len(postings), "jobPostings": postings,
                   "facets": [{"facetParameter": "locationCountry", "descriptor": "Country",
                               "values": [{"descriptor": "United States of America", "id": "us-id"}]}]}
        routes = {f"{WD}/jobs": FakeResponse(200, listing)}
        for p in postings:
            routes[f"{WD}{p['externalPath']}"] = details.get(p["externalPath"], FakeResponse(404, {}))
        return routes

    def test_detail_budget_defers_jobs_and_marks_source_partial(self):
        postings = [wd_posting(i, f"Software Engineer {n}") for i, n in enumerate(["Alpha", "Beta", "Gamma", "Delta"], 1)]
        details = {p["externalPath"]: FakeResponse(200, wd_detail(i, p["title"])) for i, p in enumerate(postings, 1)}
        http, session = client(routes=self.routes(postings, details))
        result = run_scan([wd_company()], SeenIndex(), http, workers=1, max_details=2, profile=MS)
        rep = result.reports[0]
        self.assertEqual((rep.details, rep.deferred, rep.coverage), (2, 2, "partial"))
        self.assertEqual(len(result.accepted), 2)
        self.assertTrue(all(r["description_status"] == "complete" and r["description_source"] == "detail"
                            for r in result.accepted))
        # the US facet found in the first response is applied server-side
        self.assertEqual(session.calls[0], ("POST", f"{WD}/jobs"))

    def test_failed_description_is_review_not_fully_evaluated(self):
        postings = [wd_posting(1, "Software Engineer, New Grad")]
        http, _ = client(routes=self.routes(postings, {}))   # detail returns 404
        result = run_scan([wd_company()], SeenIndex(), http, workers=1, profile=MS)
        self.assertEqual(len(result.accepted), 1)
        r = result.accepted[0]
        self.assertEqual((r["description_status"], r["priority"]), ("missing", "REVIEW"))

    def test_failed_description_still_needs_explicit_us_location(self):
        postings = [wd_posting(1, "Software Engineer, New Grad", loc="2 Locations")]
        http, _ = client(routes=self.routes(postings, {}))
        result = run_scan([wd_company()], SeenIndex(), http, workers=1, profile=MS)
        self.assertEqual(result.accepted, [])
        self.assertEqual(result.reports[0].rejected["location"], 1)

    def test_refusal_during_details_defers_the_rest(self):
        postings = [wd_posting(i, f"Software Engineer {n}") for i, n in enumerate(["Alpha", "Beta", "Gamma"], 1)]
        challenge = FakeResponse(403, text="<html>", headers={"cf-mitigated": "challenge"})
        details = {p["externalPath"]: challenge for p in postings}
        http, _ = client(routes=self.routes(postings, details))
        result = run_scan([wd_company()], SeenIndex(), http, workers=1, profile=MS)
        rep = result.reports[0]
        self.assertEqual((rep.outcome, rep.coverage, rep.deferred, len(result.accepted)), ("ok", "partial", 3, 0))


if __name__ == "__main__":
    unittest.main()
