import unittest

from job_pulse.education import EducationResult
from job_pulse.filters import evaluate
from job_pulse.http import BotChallenge, RateLimited
from job_pulse.priority import HIGH, MEDIUM, REVIEW, assign_priority, description_status
from job_pulse.profile import Profile
from job_pulse.roles import Experience, parse_experience
from tests.helpers import FakeResponse, client

NONE = Experience(None, None, "")
BODY = "We build data infrastructure used across the company and care about simple, well-tested systems. " * 4


def exp(req=None, pref=None):
    return Experience(req, pref, "")


class PriorityRuleTests(unittest.TestCase):
    CASES = [
        (("Internship", NONE, "complete"), HIGH),
        (("New Grad / Entry", exp(1), "complete"), HIGH),
        (("Unspecified level", exp(0), "complete"), HIGH),
        (("Unspecified level", exp(2), "complete"), HIGH),
        (("Early Career (II)", exp(1), "complete"), MEDIUM),
        (("Early Career (II)", NONE, "complete"), MEDIUM),
        (("Unspecified level", exp(3), "complete"), MEDIUM),
        (("Unspecified level", exp(2.5), "complete"), MEDIUM),
        (("Unspecified level", NONE, "complete"), REVIEW),          # uncertain seniority
        (("Unspecified level", exp(None, 5), "complete"), REVIEW),  # only preferred years, high
        (("Internship", NONE, "partial"), REVIEW),                  # incomplete description
        (("New Grad / Entry", NONE, "missing"), REVIEW),
    ]

    def test_rules(self):
        for (level, experience, completeness), expected in self.CASES:
            with self.subTest(level=level, experience=experience, completeness=completeness):
                self.assertEqual(assign_priority(level, experience, completeness)[0], expected)

    def test_ambiguous_education_is_review(self):
        edu = EducationResult(True, "phd_title", "", ambiguous=True)
        self.assertEqual(assign_priority("Internship", NONE, "complete", edu)[0], REVIEW)

    def test_priority_never_admits_an_ineligible_job(self):
        ev = evaluate("Software Engineer, New Grad", "Austin, TX", BODY + " Requires 5+ years of experience.",
                      profile=Profile(None, None))
        self.assertFalse(ev.accepted)
        self.assertEqual(ev.priority, "")
        ev = evaluate("Software Engineer Intern", "London, UK", BODY, profile=Profile(None, None))
        self.assertFalse(ev.accepted)

    def test_end_to_end_priority(self):
        ev = evaluate("Software Engineer", "Austin, TX", BODY + " 0-2 years of experience in software development.",
                      profile=Profile(None, None))
        self.assertEqual((ev.accepted, ev.priority), (True, HIGH))
        self.assertEqual(parse_experience("0-2 years of experience in software development.").min_required, 0)


class CompletenessTests(unittest.TestCase):
    def test_status(self):
        self.assertEqual(description_status("listing", BODY), "complete")
        self.assertEqual(description_status("detail", BODY), "complete")
        self.assertEqual(description_status("summary", BODY), "partial")
        self.assertEqual(description_status("listing", "<p>Short teaser about the role and team.</p> " * 2), "partial")
        self.assertEqual(description_status("listing", ""), "missing")
        self.assertEqual(description_status("none", BODY), "missing")

    def test_silence_on_sponsorship_is_not_incompleteness(self):
        self.assertEqual(description_status("listing", BODY), "complete")   # BODY never mentions sponsorship


class RefusalTests(unittest.TestCase):
    def test_retry_after_recorded_and_host_circuit_broken(self):
        http, session = client(routes={"https://a.example/x": FakeResponse(429, text="", headers={"Retry-After": "120"})})
        with self.assertRaises(RateLimited) as ctx:
            http.get_json("https://a.example/x")
        self.assertIn("Retry-After: 120", str(ctx.exception))
        with self.assertRaises(RateLimited):
            http.get_json("https://a.example/y")
        self.assertEqual(len(session.calls), 1)   # second call failed fast, never sent

    def test_bot_challenge_blocks_only_that_host(self):
        http, session = client(routes={
            "https://t1.wd1.myworkdayjobs.com/a": FakeResponse(403, text="", headers={"CF-Mitigated": "challenge"}),
            "https://t2.wd1.myworkdayjobs.com/a": FakeResponse(200, {"ok": True})})
        with self.assertRaises(BotChallenge):
            http.get_json("https://t1.wd1.myworkdayjobs.com/a")
        with self.assertRaises(BotChallenge):
            http.get_json("https://t1.wd1.myworkdayjobs.com/b")
        self.assertEqual(http.get_json("https://t2.wd1.myworkdayjobs.com/a"), {"ok": True})
        self.assertEqual(len(session.calls), 2)


if __name__ == "__main__":
    unittest.main()
