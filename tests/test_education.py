import unittest
from unittest import mock

from job_pulse.education import classify_education
from job_pulse.profile import Profile, from_env, parse_degree, parse_graduation

MS = Profile("masters", (2030, 5))   # synthetic profile; real values come from the environment
PHD = Profile("phd", None)


def ok(title, text, profile=MS):
    return classify_education(title, text, profile)


class EducationRejectTests(unittest.TestCase):
    REJECT = {
        ("PhD Intern, Data Science 2027", "Join our data science team for the summer."): "phd_title",
        ("Research Scientist, PhD", "Work on large-scale models."): "phd_title",
        ("Machine Learning Intern", "Requirements: Currently enrolled in a PhD program in CS or a related field."):
            "phd_enrollment",
        ("Software Engineer Intern", "You must be currently pursuing a PhD in Computer Science."): "phd_enrollment",
        ("Research Engineer", "Minimum Qualifications\nPhD in Computer Science, Statistics or a related field.\n"
                              "3 years of experience."): "phd_required",
        ("Applied Scientist", "A PhD is required for this role."): "phd_required",
        ("Quantitative Researcher", "You must hold a Ph.D. in mathematics, physics or a related field."): "phd_required",
        ("Data Scientist", "Basic qualifications\nDoctorate in a quantitative field."): "phd_required",
        ("Software Engineering Intern", "Requirements\nCurrently pursuing a Bachelor's degree in Computer Science."):
            "undergrad_only",
        ("Software Engineering Intern", "This program is open to rising juniors and seniors."): "undergrad_only",
    }

    def test_rejections(self):
        for (title, text), requirement in self.REJECT.items():
            with self.subTest(title=title, text=text[:50]):
                r = ok(title, text)
                self.assertFalse(r.allowed, r)
                self.assertEqual(r.requirement, requirement)


class EducationAcceptTests(unittest.TestCase):
    ACCEPT = [
        ("Software Engineer", "Bachelor's or Master's degree in Computer Science."),
        ("Machine Learning Engineer", "MS or PhD in Computer Science or a related field."),
        ("Research Engineer", "Master's degree or PhD in machine learning."),
        ("Research Scientist", "PhD in CS or equivalent practical experience."),
        ("ML Engineer", "Preferred Qualifications\nPhD in machine learning.\n"),
        ("ML Engineer", "A PhD is a plus but not required."),
        ("ML Engineer", "PhD preferred."),
        ("Data Scientist", "Our team includes PhDs from top universities and industry veterans."),
        ("Software Engineer", "No degree requirements."),
        ("Software Engineer", ""),
        ("Research Intern (MS/PhD)", "Currently pursuing a Master's or PhD degree."),
        ("Software Engineering Intern", "Currently pursuing a Bachelor's, Master's or PhD in CS."),
        ("Software Engineering Intern", "Requirements\nCurrently pursuing a Bachelor's or Master's degree."),
        ("Postdoctoral Software Engineer", "Build tools."),  # postdoc is not a PhD-title match
        ("Data Engineer", "We partner with doctoral researchers at universities."),
        ("ML Research Scientist", "You have a Ph.D. (preferable) or M.Sc. with 2-3 years of experience."),
    ]

    def test_accepts(self):
        for title, text in self.ACCEPT:
            with self.subTest(title=title, text=text[:50]):
                r = ok(title, text)
                self.assertTrue(r.allowed, r)

    def test_phd_title_with_masters_option_is_ambiguous(self):
        r = ok("PhD Software Engineer Intern", "Candidates pursuing a Master's degree are also encouraged to apply.")
        self.assertTrue(r.allowed)
        self.assertTrue(r.ambiguous)

    def test_preferred_is_recorded(self):
        self.assertEqual(ok("ML Engineer", "PhD preferred.").requirement, "phd_preferred")

    def test_phd_candidate_is_not_rejected_for_phd_requirements(self):
        self.assertTrue(classify_education("Research Scientist, PhD", "A PhD is required.", PHD).allowed)

    def test_disabled_without_profile(self):
        r = classify_education("PhD Intern", "A PhD is required.", Profile(None, None))
        self.assertTrue(r.allowed)
        self.assertEqual(r.requirement, "disabled")


class ProfileTests(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(parse_degree("MS"), "masters")
        self.assertEqual(parse_degree("Masters"), "masters")
        self.assertIsNone(parse_degree("unknown"))
        self.assertEqual(parse_graduation("2030-05"), (2030, 5))
        self.assertIsNone(parse_graduation("May 2030"))

    def test_from_env(self):
        with mock.patch.dict("os.environ", {"SOURCING_DEGREE": "bachelors", "SOURCING_GRADUATION": "2031-12"}):
            self.assertEqual(from_env(), Profile("bachelors", (2031, 12)))
        with mock.patch.dict("os.environ", {"SOURCING_DEGREE": "", "SOURCING_GRADUATION": ""}):
            self.assertEqual(from_env(), Profile(None, None))


if __name__ == "__main__":
    unittest.main()
