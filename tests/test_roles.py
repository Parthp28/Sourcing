import unittest

from job_pulse.roles import classify_role, graduation_check, parse_experience

KEEP = {
    "Software Engineer, New Grad": ("Software", "New Grad / Entry"),
    "Software Engineer, Staffing Platform": ("Software", "Unspecified level"),  # v1 'staff' substring defect
    "Software Engineer II": ("Software", "Early Career (II)"),
    "Software Developer": ("Software", None), "Backend Engineer": ("Software", None),
    "Full Stack Engineer": ("Software", None), "Platform Engineer": ("Software", None),
    "Infrastructure Engineer, New Grad 2027": ("Software", "New Grad / Entry"),
    "Distributed Systems Engineer": ("Software", None), "Trading Systems Engineer": ("Quant", None),
    "Machine Learning Engineer Intern": ("AI/ML", "Internship"), "AI Engineer": ("AI/ML", None),
    "Applied AI Engineer": ("AI/ML", None), "Research Engineer, Pretraining": ("AI/ML", None),
    "Applied Scientist": ("AI/ML", None), "ML Scientist": ("AI/ML", None),
    "ML Infrastructure Engineer": ("AI/ML", None), "MLOps Engineer": ("AI/ML", None),
    "NLP Engineer": ("AI/ML", None), "LLM Engineer": ("AI/ML", None),
    "Member of Technical Staff": ("AI/ML", None),
    "Data Engineer I": ("Data", "New Grad / Entry"), "Analytics Engineer": ("Data", None),
    "Data Scientist": ("Data", None), "Data Platform Engineer": ("Data", None),
    "Quantitative Developer": ("Quant", None), "Quant Developer": ("Quant", None),
    "Quantitative Researcher": ("Quant", None), "Quant Researcher": ("Quant", None),
    "Quantitative Engineer": ("Quant", None), "Quantitative Software Engineer": ("Quant", None),
    "Quantitative Analyst": ("Quant", None), "Quantitative Research Intern": ("Quant", "Internship"),
    "Software Engineering Intern - Summer 2027": ("Software", "Internship"),
    "Graduate Software Engineer": ("Software", "New Grad / Entry"),
    "Associate Software Engineer": ("Software", "New Grad / Entry"),
    "Software Engineer, Machine Learning": ("AI/ML", None),
}
DROP = [
    "Senior Software Engineer", "Sr. Data Engineer", "Staff ML Engineer", "Principal Data Scientist",
    "Lead Software Engineer", "Software Engineering Manager", "Director of Engineering", "Head of Data",
    "VP, Engineering", "Software Engineer III", "Software Engineer (L5)", "Distinguished Engineer",
    "Software Architect", "Sales Engineer", "Solutions Engineer", "Customer Success Engineer",
    "Product Designer", "UX Researcher", "Data Analyst", "Technical Program Manager", "Recruiter",
    "FPGA Engineer Intern", "Data Center Infrastructure Engineer Intern", "IT Systems Engineer",
    "Salesforce Developer", "Internal Tools Specialist",
]


class RoleTests(unittest.TestCase):
    def test_target_roles_kept(self):
        for title, (family, level) in KEEP.items():
            with self.subTest(title=title):
                r = classify_role(title)
                self.assertTrue(r.accepted, r.reason)
                self.assertEqual(r.family, family)
                if level:
                    self.assertEqual(r.level, level)

    def test_non_target_and_senior_dropped(self):
        for title in DROP:
            with self.subTest(title=title):
                self.assertFalse(classify_role(title).accepted)

    def test_senior_words_in_unrelated_context(self):
        self.assertTrue(classify_role("Software Engineer, Staffing Platform").accepted)
        self.assertTrue(classify_role("Member of Technical Staff, Inference").accepted)


class ExperienceTests(unittest.TestCase):
    CASES = {
        "Requires six (6) years of experience.": (6, None),
        "3-5 years of software engineering experience": (3, None),
        "(2) years of professional experience": (2, None),
        "18 months of experience in Python": (1.5, None),
        "At least two years of industry experience": (2, None),
        "0-2 years of experience": (0, None),
        "Minimum of three (3) years of experience": (3, None),
        "Experience: 4+ yrs building backend services": (4, None),
        "5+ years experience preferred; 2+ years required": (2, 5),
        "We have been around for 25 years. Our 401k vests over 4 years.": (None, None),
        "<h3>Minimum Qualifications</h3><ul><li>1+ years of experience with Python</li></ul>"
        "<h3>Preferred Qualifications</h3><ul><li>5+ years of experience building distributed systems</li></ul>": (1, 5),
        "Nice to have: 6+ years of experience with Kafka": (None, 6),
    }

    def test_required_vs_preferred(self):
        for text, (req, pref) in self.CASES.items():
            with self.subTest(text=text[:50]):
                e = parse_experience(text)
                self.assertEqual(e.min_required, req)
                self.assertEqual(e.min_preferred, pref)


class GraduationTests(unittest.TestCase):
    def test_disabled_without_configuration(self):
        from unittest import mock
        with mock.patch.dict("os.environ", {"SOURCING_GRADUATION": ""}):
            self.assertTrue(graduation_check("Must be graduating in 2028.")[0])

    def test_windows(self):
        ok = ["You will graduate between December 2029 and June 2030", "Must be graduating in 2029 or 2030.",
              "graduating by June 2031", "Graduation date: May 2030", "class of 2030",
              "Pursuing a BS/MS with graduation between fall 2029 and summer 2030", "No graduation info here."]
        bad = ["Expected graduation between Dec 2030 and Jun 2031", "Must be graduating in 2029", "Class of 2031 students only",
               "Students graduating between May 2028 and May 2029", "Must be graduating in 2031."]
        for t in ok:
            with self.subTest(text=t):
                self.assertTrue(graduation_check(t, (2030, 5))[0])
        for t in bad:
            with self.subTest(text=t):
                self.assertFalse(graduation_check(t, (2030, 5))[0])


if __name__ == "__main__":
    unittest.main()
