"""HTTP client policy and adapter parsing against recorded fixtures (no network)."""

import unittest

from job_pulse.fetchers import adapter_for
from job_pulse.http import FetchError, Forbidden, HttpClient, ParseError, RateLimited, Timeout
from job_pulse.locations import classify_location
from tests.helpers import FakeResponse, FakeSession, client, fixture

import requests


class HttpClientTests(unittest.TestCase):
    def _client(self, routes):
        return HttpClient(session=FakeSession(routes), sleep=lambda s: None)

    def test_429_not_retried_and_host_blocked(self):
        url = "https://acme.wd1.myworkdayjobs.com/x"
        http = self._client({url: [FakeResponse(429, text="<html>")], url + "2": FakeResponse(200, {"ok": 1})})
        with self.assertRaises(RateLimited):
            http.get_json(url)
        self.assertEqual(len(http.session.calls), 1)
        with self.assertRaises(RateLimited):  # circuit breaker: same host fails fast without a request
            http.get_json(url + "2")
        self.assertEqual(len(http.session.calls), 1)

    def test_5xx_retried_then_succeeds(self):
        url = "https://api.example.com/jobs"
        http = self._client({url: [FakeResponse(503, {}), FakeResponse(502, {}), FakeResponse(200, {"jobs": []})]})
        self.assertEqual(http.get_json(url), {"jobs": []})
        self.assertEqual(len(http.session.calls), 3)

    def test_5xx_bounded(self):
        url = "https://api.example.com/jobs"
        http = self._client({url: [FakeResponse(500, {})]})
        with self.assertRaises(FetchError):
            http.get_json(url)
        self.assertEqual(len(http.session.calls), 3)  # 1 + 2 retries

    def test_403_and_404_and_bad_json(self):
        http = self._client({"https://a.com/x": FakeResponse(403, {}), "https://b.com/y": FakeResponse(200, None, text="<html>")})
        with self.assertRaises(Forbidden):
            http.get_json("https://a.com/x")
        with self.assertRaises(FetchError):
            http.get_json("https://c.com/missing")
        with self.assertRaises(ParseError):
            http.get_json("https://b.com/y")

    def test_timeout_retried_then_typed(self):
        class TimeoutSession(FakeSession):
            def request(self, method, url, timeout=None, **kw):
                self.calls.append((method, url))
                raise requests.Timeout("slow")
        http = HttpClient(session=TimeoutSession(), sleep=lambda s: None)
        with self.assertRaises(Timeout):
            http.get_json("https://slow.example.com/")
        self.assertEqual(len(http.session.calls), 3)


SRC = {"id": "acme", "name": "Acme"}


class AdapterFixtureTests(unittest.TestCase):
    def check_jobs(self, jobs, expect_desc=True):
        self.assertTrue(jobs)
        for j in jobs:
            self.assertTrue(j.job_id, j)
            self.assertTrue(j.url.startswith("https://"), j.url)
            self.assertTrue(j.title)
            self.assertTrue(j.key.startswith("acme:"))
            if expect_desc:
                self.assertTrue(j.description, j.title)

    def test_greenhouse(self):
        http, _ = client("greenhouse_anthropic")
        jobs = adapter_for("greenhouse", http).list_jobs(SRC | {"token": "anthropic"})
        self.assertEqual(len(jobs), 4)
        self.check_jobs(jobs)
        self.assertTrue(all(len(j.posted) == 10 for j in jobs))

    def test_ashby_structured_country(self):
        http, _ = client("ashby_openai")
        jobs = adapter_for("ashby", http).list_jobs(SRC | {"token": "openai"})
        self.check_jobs(jobs)
        self.assertTrue(any(p.country for j in jobs for p in j.places))

    def test_lever(self):
        http, _ = client("lever_palantir")
        jobs = adapter_for("lever", http).list_jobs(SRC | {"token": "palantir"})
        self.check_jobs(jobs)

    def test_lever_eu_region_url(self):
        http, session = client(routes={"https://api.eu.lever.co/v0/postings/acme?mode=json": FakeResponse(200, [])})
        self.assertEqual(adapter_for("lever", http).list_jobs(SRC | {"token": "acme", "region": "eu"}), [])
        self.assertIn("api.eu.lever.co", session.calls[0][1])

    def test_workday_list_and_detail_with_shard(self):
        lst, det = fixture("workday_salesforce_list"), fixture("workday_salesforce_detail")
        http, session = client("workday_salesforce_detail")
        session.routes[lst["url"]] = FakeResponse(200, lst["body"])
        src = SRC | {"tenant": "salesforce", "site": "External_Career_Site", "shard": "wd12", "queries": ["software engineer"]}
        ad = adapter_for("workday", http)
        jobs = ad.list_jobs(src)
        self.assertEqual(len(jobs), 3)
        self.assertTrue(all(j.needs_detail and "wd12" in j.url for j in jobs))
        first = next(j for j in jobs if j.detail_ref["url"] == det["url"])
        ad.hydrate(first)
        self.assertFalse(first.needs_detail)
        self.assertTrue(first.description)
        self.assertNotRegex(first.location, r"^\d+ Locations$")

    def test_amazon(self):
        http, _ = client("amazon_search")
        jobs = adapter_for("amazon", http).list_jobs(SRC | {"queries": ["software development engineer"]})
        self.check_jobs(jobs)
        self.assertTrue(all(classify_location(j.places).accepted for j in jobs))

    def test_smartrecruiters_paginates_and_hydrates(self):
        lst, det = fixture("smartrecruiters_list"), fixture("smartrecruiters_detail")
        token = lst["url"].split("/companies/")[1].split("/")[0]
        http, _ = client("smartrecruiters_list", "smartrecruiters_detail")
        ad = adapter_for("smartrecruiters", http)
        jobs = ad.list_jobs(SRC | {"token": token})
        self.assertEqual(len(jobs), 2)
        job = next(j for j in jobs if j.detail_ref["url"] == det["url"])
        ad.hydrate(job)
        self.assertTrue(job.description)

    def test_workable(self):
        http, _ = client("workable_huggingface")
        jobs = adapter_for("workable", http).list_jobs(SRC | {"token": "huggingface"})
        self.check_jobs(jobs)

    def test_recruitee_synthetic(self):
        http, _ = client("recruitee_synthetic")
        jobs = adapter_for("recruitee", http).list_jobs(SRC | {"token": "examplecorp"})
        self.assertEqual([classify_location(j.places).accepted for j in jobs], [True, False])

    def test_eightfold_pcsx(self):
        lst = fixture("eightfold_pcsx_nvidia_list")
        http, _ = client("eightfold_pcsx_nvidia_list", "eightfold_pcsx_nvidia_detail")
        ad = adapter_for("eightfold", http)
        src = SRC | {"host": "jobs.nvidia.com", "domain": "nvidia.com", "api": "pcsx", "queries": ["software engineer"]}
        jobs = ad.list_jobs(src)
        self.assertEqual(len(jobs), len(lst["body"]["data"]["positions"]))
        ad.hydrate(jobs[0])
        self.assertTrue(jobs[0].description)

    def test_eightfold_v2_synthetic(self):
        http, _ = client("eightfold_v2_synthetic", "eightfold_v2_synthetic_detail")
        ad = adapter_for("eightfold", http)
        jobs = ad.list_jobs(SRC | {"host": "careers.example.com", "domain": "example.com", "api": "v2",
                                   "queries": ["software engineer"]})
        self.assertEqual(len(jobs), 2)
        ad.hydrate(jobs[0])
        self.assertIn("Train models", jobs[0].description)

    def test_oracle_cloud(self):
        http, _ = client("oracle_jpmc_list", "oracle_jpmc_detail")
        ad = adapter_for("oracle_cloud", http)
        jobs = ad.list_jobs(SRC | {"host": "jpmc.fa.oraclecloud.com", "site": "CX_1001", "queries": ["software engineer"]})
        self.assertEqual(len(jobs), 3)
        ad.hydrate(jobs[0])
        self.assertTrue(jobs[0].description)

    def test_empty_board_is_success_and_bad_shape_is_error(self):
        url = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
        http, _ = client(routes={url: FakeResponse(200, {"jobs": []})})
        self.assertEqual(adapter_for("greenhouse", http).list_jobs(SRC | {"token": "acme"}), [])
        http, _ = client(routes={url: FakeResponse(200, {"error": "gone"})})
        with self.assertRaises(ParseError):
            adapter_for("greenhouse", http).list_jobs(SRC | {"token": "acme"})


if __name__ == "__main__":
    unittest.main()
