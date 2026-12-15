"""Strict US-only location classifier: regression table (fail closed; no Review outcome)."""

import unittest

from job_pulse.locations import Place, classify_location

ACCEPT = [
    # explicit / state / code
    "San Francisco, CA", "New York, New York, United States", "Remote - US Only", "Remote, USA", "US-Remote",
    "United States", "USA", "U.S.", "Austin, Texas, United States", "Chicago, IL", "Springfield, IL",
    "Hybrid - New York, NY", "Santa Clara, CA, US", "US, CA, Santa Clara", "Cambridge, MA", "Washington, DC",
    "Seattle, Washington", "Washington", "New York", "Remote - California", "Atlanta, Georgia", "Atlanta, GA",
    "Bala Cynwyd (Greater Philadelphia), Pennsylvania", "Los Angeles,California,United States of America",
    "Pittsburgh, PA, Palo Alto, CA", "Remote (United States)",
    # Phase 1 defects (were wrongly rejected)
    "Indianapolis, Indiana", "Albuquerque, New Mexico", "Dublin, CA", "Newark, New Jersey",
    # same city name, US state context
    "Vancouver, WA", "Paris, TX", "London, KY",
    # unambiguous US hubs without state
    "Seattle", "San Francisco", "SF Bay Area", "NYC",
    # multi-location with an explicit US option
    "Remote (Canada or US)", "Remote (US or Canada)", "London, UK; New York, NY", "Toronto | New York City, NY",
]
REJECT = [
    # foreign
    "Budapest, Hungary", "Stockholm, Sweden", "Bengaluru, India", "Berlin, DE", "Toronto, CA",
    "Toronto, Ontario, Canada", "Vancouver, BC", "Paris, France", "London", "London, UK", "Pune, IN",
    "Tel Aviv, IL", "Mexico City, Mexico", "Remote - India", "Hanoi, Hanoi, VN", "Lisbon", "EMEA",
    "Remote - Mexico", "Bengaluru, Karnataka, IN", "Remote; Toronto",
    # Phase 1 defects (were wrongly accepted)
    "Tbilisi, Georgia", "Remote - Anywhere in the world",
    # missing / generic / ambiguous / placeholders
    "", "   ", "Remote", "Worldwide", "Anywhere", "Global", "Remote - Global", "Cambridge", "Georgia",
    "2 Locations", "Multiple Locations", "Various", "TBD", "N/A",
]


class StrictLocationTests(unittest.TestCase):
    def test_accepted_us_locations(self):
        for loc in ACCEPT:
            with self.subTest(location=loc):
                self.assertTrue(classify_location(loc).accepted, classify_location(loc).reason)

    def test_rejected_locations_fail_closed(self):
        for loc in REJECT:
            with self.subTest(location=loc):
                self.assertFalse(classify_location(loc).accepted, classify_location(loc).reason)

    def test_none_and_empty_list_rejected(self):
        self.assertFalse(classify_location(None).accepted)
        self.assertFalse(classify_location([]).accepted)

    def test_only_two_outcomes(self):
        for loc in ACCEPT + REJECT:
            self.assertIsInstance(classify_location(loc).accepted, bool)

    def test_lowercase_state_code_words_do_not_count(self):
        # case-insensitive codes caused "in the world" -> Indiana in v1
        for loc in ("Remote - anywhere in the world", "Remote, or onsite", "Hybrid in office"):
            with self.subTest(location=loc):
                self.assertFalse(classify_location(loc).accepted)

    def test_structured_country_wins(self):
        self.assertTrue(classify_location([Place("Somewhere", "US")]).accepted)
        self.assertTrue(classify_location([Place("Remote", "United States")]).accepted)
        self.assertFalse(classify_location([Place("Springfield, IL", "CA")]).accepted)  # structured Canada
        self.assertFalse(classify_location([Place("Paris", "FR")]).accepted)

    def test_multi_place_with_one_us_place(self):
        places = [Place("London", "GB"), Place("New York, NY")]
        result = classify_location(places)
        self.assertTrue(result.accepted)
        self.assertEqual(result.us_location, "New York, NY")

    def test_reasons(self):
        self.assertEqual(classify_location("Remote").reason, "remote without explicit US eligibility")
        self.assertEqual(classify_location("2 Locations").reason, "unresolved location placeholder")
        self.assertEqual(classify_location("Bengaluru, India").reason, "non-US location")
        self.assertEqual(classify_location("").reason, "missing location")


if __name__ == "__main__":
    unittest.main()
