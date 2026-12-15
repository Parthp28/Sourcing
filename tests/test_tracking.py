"""Baseline / new-job discovery and closed-job availability."""

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import main as entry
from job_pulse.tracking import (BASELINE, NEW, OPEN, POSSIBLY_CLOSED, TrackedJob, TrackingState,
                                availability_updates, label_discovery, record_new)
from tests.test_pipeline import GH, company, gh_job
from tests.helpers import FakeResponse, client

D1, D2, D3, D5 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 5)


def rec(key, company_id="acme", posted=""):
    return {"key": key, "company_id": company_id, "posted": posted}


class DiscoveryTests(unittest.TestCase):
    def test_first_scan_is_baseline_and_later_jobs_are_new(self):
        state = TrackingState()
        first = [rec("acme:1"), rec("acme:2")]
        label_discovery(first, state, D1)
        self.assertEqual({r["discovery"] for r in first}, {BASELINE})
        record_new(first, state, D1)
        later = [rec("acme:3")]
        label_discovery(later, state, D2)
        self.assertEqual(later[0]["discovery"], NEW)

    def test_first_rows_from_a_newly_working_source_are_baseline_unless_posted_after_start(self):
        state = TrackingState()
        record_new([dict(rec("acme:1"), discovery=BASELINE)], state, D1)
        late = [rec("bank:1", "bank"), rec("bank:2", "bank", posted="2026-12-02"), rec("bank:3", "bank", posted="2026-11-20")]
        label_discovery(late, state, D3)
        self.assertEqual([r["discovery"] for r in late], [BASELINE, NEW, BASELINE])

    def test_v1_rows_without_discovery_do_not_end_the_baseline(self):
        state = TrackingState({"Acme:old": TrackedJob("Acme:old", "acme")})   # row written by Sourcing v1
        batch = [rec("acme:5")]
        label_discovery(batch, state, D1)
        self.assertEqual(batch[0]["discovery"], BASELINE)


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.state = TrackingState()
        record_new([dict(rec("acme:1"), discovery=BASELINE), dict(rec("acme:2"), discovery=BASELINE),
                    dict(rec("bank:1", "bank"), discovery=BASELINE)], self.state, D1)

    def test_closure_needs_two_complete_scans_days_apart(self):
        listing = {"acme": {"acme:1"}}
        self.assertEqual(availability_updates(self.state, listing, D2), {"acme:1": (OPEN, "2026-12-02"),
                                                                         "acme:2": ("Not seen since 2026-12-02", "2026-12-01")})
        self.assertEqual(availability_updates(self.state, listing, D3), {"acme:1": (OPEN, "2026-12-03")})  # only 1 day
        self.assertEqual(availability_updates(self.state, listing, D5)["acme:2"], (POSSIBLY_CLOSED, "2026-12-01"))

    def test_failed_partial_or_query_based_sources_never_close_jobs(self):
        # 'bank' is absent from complete_listings (failed, partial, empty or query-based scan)
        for _ in range(3):
            self.assertNotIn("bank:1", availability_updates(self.state, {"acme": set()}, D5))
        self.assertEqual(self.state.jobs["bank:1"].availability, OPEN)

    def test_reappearing_job_reopens(self):
        availability_updates(self.state, {"acme": set()}, D1)
        availability_updates(self.state, {"acme": set()}, D5)
        self.assertEqual(self.state.jobs["acme:1"].availability, POSSIBLY_CLOSED)
        self.assertEqual(availability_updates(self.state, {"acme": {"acme:1"}}, D5)["acme:1"], (OPEN, "2026-12-05"))

    def test_v1_key_matches(self):
        state = TrackingState({"Acme:7": TrackedJob("Acme:7", "acme", availability="", last_seen="")})
        self.assertEqual(availability_updates(state, {"acme": {"acme:7", "Acme:7"}}, D2)["Acme:7"], (OPEN, "2026-12-02"))


class DryRunRestartTests(unittest.TestCase):
    """main.py dry runs with a state file: baseline, then new jobs, then recovery after a crash."""

    def run_main(self, jobs, state, out, now):
        http, _ = client(routes={GH.format("acme"): FakeResponse(200, {"jobs": jobs})})
        with mock.patch.object(entry, "load_registry", return_value=[company("acme")]), \
                mock.patch.object(entry, "HttpClient", return_value=http), \
                mock.patch.object(entry, "today_pacific", return_value=now.date()), \
                mock.patch.dict("os.environ", {"SOURCING_DEGREE": "", "SOURCING_GRADUATION": "", "GITHUB_STEP_SUMMARY": ""}):
            code = entry.main(["--dry-run", "--state", str(state), "--out", str(out), "--workers", "1"])
        return code, json.loads((out / "accepted.json").read_text())

    def test_baseline_then_new_then_restart(self):
        tmp = Path(tempfile.mkdtemp())
        state = tmp / "state.json"
        jobs = [gh_job(1, "Software Engineer, New Grad", "Austin, TX"), gh_job(2, "Data Engineer I", "Austin, TX")]
        code, first = self.run_main(jobs, state, tmp / "a", datetime(2026, 12, 1, 18, tzinfo=timezone.utc))
        self.assertEqual(code, 0)
        self.assertEqual({r["discovery"] for r in first}, {BASELINE})
        jobs.append(gh_job(3, "Software Engineer II", "Austin, TX"))
        # a crash before the state is written: the next run must not lose or duplicate anything
        with mock.patch.object(entry, "record_new", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.run_main(jobs, state, tmp / "b", datetime(2026, 12, 2, 18, tzinfo=timezone.utc))
        code, second = self.run_main(jobs, state, tmp / "c", datetime(2026, 12, 2, 19, tzinfo=timezone.utc))
        self.assertEqual([(r["key"], r["discovery"]) for r in second], [("acme:3", NEW)])
        code, third = self.run_main(jobs, state, tmp / "d", datetime(2026, 12, 2, 20, tzinfo=timezone.utc))
        self.assertEqual(third, [])
        saved = json.loads(state.read_text())["tracking"]
        self.assertEqual(saved["acme:1"]["discovered"], "2026-12-01")   # first-discovered date preserved


if __name__ == "__main__":
    unittest.main()
