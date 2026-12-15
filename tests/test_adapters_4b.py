"""Phase 4B adapters against trimmed recorded responses."""

import unittest

from job_pulse.fetchers import AppleJobs, DEShaw, GoldmanHigher, IBMCareers
from job_pulse.locations import classify_location
from job_pulse.priority import description_status
from tests.helpers import client, fixture


class GoldmanTests(unittest.TestCase):
    def test_lists_roles_with_descriptions_and_structured_countries(self):
        http, _ = client("goldman_roles")
        a = GoldmanHigher(http)
        jobs = a.list_jobs({"id": "goldman-sachs", "name": "Goldman Sachs"})
        self.assertEqual(len(jobs), 3)
        self.assertTrue(a.complete_listing and not a.truncated)
        us = [j for j in jobs if classify_location(j.places).accepted]
        self.assertEqual(len(us), 2)
        for j in jobs:
            self.assertTrue(j.url.startswith("https://higher.gs.com/roles/"))
            self.assertEqual(description_status(j.description_source, j.description), "complete")
            self.assertTrue(j.requisition_id)


class IBMTests(unittest.TestCase):
    def test_summary_only_descriptions_are_partial(self):
        http, _ = client("ibm_search")
        jobs = IBMCareers(http).list_jobs({"id": "ibm", "name": "IBM", "queries": ["software engineer"]})
        self.assertEqual(len(jobs), 2)
        for j in jobs:
            self.assertEqual(j.description_source, "summary")
            self.assertEqual(description_status(j.description_source, j.description), "partial")
            self.assertTrue(classify_location(j.places).accepted)   # structured United States


class AppleTests(unittest.TestCase):
    def test_search_then_detail(self):
        http, _ = client("apple_search", "apple_detail")
        a = AppleJobs(http)
        jobs = a.list_jobs({"id": "apple", "name": "Apple", "queries": ["internship"]})
        self.assertEqual(len(jobs), 2)
        first = next(j for j in jobs if j.url == fixture("apple_detail")["url"])
        self.assertTrue(first.needs_detail)
        self.assertEqual(description_status(first.description_source, first.description), "partial")
        a.hydrate(first)
        self.assertEqual(description_status(first.description_source, first.description), "complete")
        self.assertIn("Minimum Qualifications", first.description)


class DEShawTests(unittest.TestCase):
    def test_complete_listing_and_office_mapping(self):
        http, _ = client("deshaw_page")
        a = DEShaw(http)
        jobs = a.list_jobs({"id": "d-e-shaw", "name": "D. E. Shaw", "offices": {"New York": "New York, NY"}})
        self.assertEqual(len(jobs), 3)
        self.assertTrue(a.complete_listing)
        accepted = {j.location for j in jobs if classify_location(j.places).accepted}
        self.assertEqual(accepted, {"New York, NY"})
        self.assertTrue(all(description_status(j.description_source, j.description) == "complete" for j in jobs))


if __name__ == "__main__":
    unittest.main()
