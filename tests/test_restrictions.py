import unittest

from job_pulse.restrictions import classify_restrictions

REJECT = {
    "This position is not eligible for visa sponsorship.": "denial",
    "We are unable to sponsor or take over sponsorship of an employment visa at this time.": "denial",
    "Candidates must be authorized to work in the U.S. without the need for employer sponsorship now or in the future.": "restriction",
    "At this time, Capital One will not sponsor a new applicant for employment authorization for this position.": "denial",
    "Visa sponsorship is not available for this role.": "denial",
    "Sponsorship: No": "denial",
    "This role is not eligible for visa sponsorship, including H-1B transfers.": "denial",
    "We only support H-1B transfers.": "transfer_only",
    "Must be a U.S. citizen.": "restriction",
    "U.S. citizenship is required.": "restriction",
    "Open only to US citizens and permanent residents only.": "restriction",
    "Must have an active TS/SCI clearance.": "restriction",
    "The candidate selected must obtain and maintain a security clearance at the TS/SCI with polygraph level.": "restriction",
    "This role requires access to export-controlled information; applicants must be U.S. persons.": "restriction",
    "US Person Required": "restriction",
    "Requires unrestricted work authorization in the US.": "restriction",
    "We cannot support OPT or CPT for this internship.": "restriction",
    "Due to applicable export control laws and regulations, candidates must be a U.S. citizen or national, "
    "U.S. permanent resident (i.e., current Green Card holder), or lawfully admitted refugee.": "restriction",
}
ALLOW = {
    "Visa sponsorship: We do sponsor visas! However, we aren't able to successfully sponsor visas for every role "
    "and every candidate.": "positive",
    "Visa sponsorship is available for this position.": "positive",
    "Optiver is supportive of US immigration sponsorship for this role.": "positive",
    "We will consider H-1B sponsorship on a case-by-case basis.": "conditional",
    "Sponsorship: Yes": "positive",
    # false-positive guards
    "Will you now or in the future require visa sponsorship?": "silent",
    "Applicants will be asked whether they require sponsorship.": "silent",
    "We are an equal opportunity employer and do not discriminate on the basis of race, national origin, "
    "citizenship or immigration status.": "silent",
    "We participate in E-Verify. Please see the Right to Work poster.": "silent",
    "Build trusted relationships with executive sponsors.": "silent",
    "Our sponsor banks rely on our ledger.": "silent",
    "OpenAI will sponsor the clearance process for this role.": "silent",
    "Visa sponsorship is available for UK roles.": "silent",
    "We comply with U.S. export control laws.": "silent",
    "Experience with ITAR compliance programs is a plus.": "silent",
    "Applicants must be authorized to work in the United States.": "silent",
    "Active US Security clearance, or eligibility and willingness to obtain a US Security clearance is beneficial "
    "but not necessary.": "silent",
    "Company-sponsored 401(k) retirement plan.": "silent",
    "Visa sponsorship policy was not provided.": "silent",
    "Equity and visa sponsorship details were not provided.": "silent",
    "Must be a US citizen or have US work authorization.": "silent",
    "": "silent",
}


class RestrictionTests(unittest.TestCase):
    def test_rejections(self):
        for text, signal in REJECT.items():
            with self.subTest(text=text[:60]):
                r = classify_restrictions(text)
                self.assertFalse(r.allowed, r)
                self.assertEqual(r.signal, signal)

    def test_allowed(self):
        for text, signal in ALLOW.items():
            with self.subTest(text=text[:60]):
                r = classify_restrictions(text)
                self.assertTrue(r.allowed, r)
                self.assertEqual(r.signal, signal)

    def test_html_description(self):
        html = "<p>About us</p><ul><li>Great team</li><li>We are unable to sponsor visas for this role.</li></ul>"
        self.assertFalse(classify_restrictions(html).allowed)


if __name__ == "__main__":
    unittest.main()
