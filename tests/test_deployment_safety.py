"""Phase 4C deployment safety: profile gate, challenged-source recheck cadence, artifact privacy.

Profile values here are synthetic; the real ones live only in repository secrets.
"""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import main
from job_pulse.profile import problems
from job_pulse.registry import load_registry, scannable

GOOD = {"SOURCING_DEGREE": "bachelors", "SOURCING_GRADUATION": "2030-05"}


class ProfileGateTests(unittest.TestCase):
    def test_valid_profile_passes_everywhere(self):
        self.assertEqual(problems(GOOD), [])
        self.assertEqual(main.profile_gate(dry_run=False, require_profile=False, env=GOOD), [])

    def test_production_refuses_missing_values(self):
        for missing in ("SOURCING_DEGREE", "SOURCING_GRADUATION"):
            env = {k: v for k, v in GOOD.items() if k != missing}
            found = main.profile_gate(dry_run=False, require_profile=False, env=env)
            self.assertEqual(found, [f"{missing} is not set"])
        self.assertEqual(len(main.profile_gate(dry_run=False, require_profile=False, env={})), 2)

    def test_invalid_values_stop_every_run_and_are_not_echoed(self):
        env = {"SOURCING_DEGREE": "masterz", "SOURCING_GRADUATION": "May 2030"}
        for dry_run in (True, False):
            found = main.profile_gate(dry_run=dry_run, require_profile=False, env=env)
            self.assertEqual(found, ["SOURCING_DEGREE is set but invalid", "SOURCING_GRADUATION is set but invalid"])
            self.assertNotIn("masterz", " ".join(found))
            self.assertNotIn("2030", " ".join(found))

    def test_dry_run_without_profile_is_allowed_unless_required(self):
        self.assertEqual(main.profile_gate(dry_run=True, require_profile=False, env={}), [])
        self.assertEqual(len(main.profile_gate(dry_run=True, require_profile=True, env={})), 2)

    def test_main_exits_before_any_network_or_sheet_access(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"SOURCING_DEGREE": "", "SOURCING_GRADUATION": ""}), \
                mock.patch.object(main, "open_sheet", side_effect=AssertionError("sheet opened")), \
                mock.patch.object(main, "run_scan", side_effect=AssertionError("scan started")):
            self.assertEqual(main.main(["--out", "/nonexistent-never-created"]), 2)


class ChallengedSourceTests(unittest.TestCase):
    def test_challenged_sources_stay_active_but_are_held_outside_the_recheck_hour(self):
        active = scannable(load_registry())
        challenged = [c for c in active if c.recheck_only]
        self.assertGreaterEqual(len(challenged), 1)
        self.assertTrue(all(c.ats == "workday" for c in challenged))
        now, held = main.select_targets(active, include_challenged=False)
        self.assertEqual({c.id for c in held}, {c.id for c in challenged})
        self.assertFalse(any(c.recheck_only for c in now))
        now, held = main.select_targets(active, include_challenged=True)
        self.assertEqual((len(now), held), (len(active), []))

    def test_recheck_runs_once_a_day(self):
        pt = ZoneInfo("America/Los_Angeles")
        due = [h for h in range(24) if main.recheck_due(datetime(2030, 1, 15, h, 17, tzinfo=pt))]
        self.assertEqual(due, [main.RECHECK_HOUR_PT])
        utc = datetime(2030, 7, 15, 13, 17, tzinfo=ZoneInfo("UTC"))   # 06:17 PDT
        self.assertTrue(main.recheck_due(utc))


if __name__ == "__main__":
    unittest.main()
