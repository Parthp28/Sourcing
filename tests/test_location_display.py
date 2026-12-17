"""Displayed locations: verified US places only, canonical and de-duplicated (eligibility unchanged)."""

import unittest
from datetime import datetime, timezone

from job_pulse.locations import Place, classify_location, display_us_locations as show
from job_pulse.sheet import serial_to_text


class DisplayTests(unittest.TestCase):
    def test_reported_examples(self):
        self.assertEqual(show("London, New York, Singapore, Boston, Paris, Zug, Geneva, Hong Kong, Bangalore; "
                              "Bengaluru, Karnataka, India; Boston, Massachusetts, United States; Geneva, Switzerland; "
                              "Hong Kong; London, United Kingdom; New York, NY, United States; Paris, France; Singapore"),
                         "New York, NY; Boston, MA")
        self.assertEqual(show("Mountain View, CA, U.S.A ; San Francisco, CA, U.S.A ; Mountain View, California, United "
                              "States; San Francisco, California, United States"), "Mountain View, CA; San Francisco, CA")
        self.assertEqual(show("Mountain View, California (HQ); Nuro HQ - Mountain View, CA"), "Mountain View, CA")

    def test_foreign_alternatives_removed_and_us_equivalents_merged(self):
        self.assertEqual(show("Menlo Park, CA; New York, NY; Menlo Park, CA; Toronto, Canada"), "Menlo Park, CA; New York, NY")
        self.assertEqual(show("New York City, NY, U.S.A; New York, New York, United States"), "New York, NY")
        self.assertEqual(show("Houston; Houston, Texas, United States"), "Houston, TX")
        self.assertEqual(show("Remote - Calgary; Remote - Canada; Remote - SF Bay Area"), "Remote (San Francisco Bay Area, CA)")

    def test_common_us_formats(self):
        cases = {"Bellevue, Washington, USA": "Bellevue, WA", "US-CA-Menlo Park; US-WA-Bellevue": "Menlo Park, CA; Bellevue, WA",
                 "New York City Office": "New York, NY", "California - Pleasanton": "Pleasanton, CA",
                 "POUGHKEEPSIE, US": "Poughkeepsie, US", "San Francisco; US - Remote": "San Francisco, CA; Remote (US)",
                 "United States; Remote - California": "Remote (California)", "Washington, D.C.": "Washington, DC",
                 "United States and Canada": "United States", "Europe or US": "United States"}
        for raw, want in cases.items():
            self.assertEqual(show(raw), want, raw)

    def test_structured_us_country_without_city(self):
        self.assertEqual(show([Place("Multiple Cities", "United States")]), "United States")
        self.assertEqual(show([Place("Toronto", "CA"), Place("Austin", "US")]), "Austin, TX")

    def test_every_displayed_part_is_itself_us(self):
        for raw in ("Paris, France; Austin, TX", "London; Remote - US", "Bangalore, India; Seattle, Washington, United States"):
            for part in show(raw).split("; "):
                self.assertTrue(classify_location(part).accepted, part)

    def test_foreign_only_and_ambiguous_show_nothing_and_stay_rejected(self):
        for raw in ("Paris, France", "London, United Kingdom; Toronto, Canada", "Remote", "Remote - Canada", "EMEA"):
            self.assertEqual(show(raw), "", raw)
            self.assertFalse(classify_location(raw).accepted, raw)

    def test_eligibility_still_uses_all_original_places(self):
        raw = "London, United Kingdom; New York, NY, United States"
        self.assertTrue(classify_location(raw).accepted)
        self.assertEqual(show(raw), "New York, NY")


class DiscoveredFormatTests(unittest.TestCase):
    def test_scanner_writes_a_sheets_date_time(self):
        from job_pulse import pipeline
        from job_pulse.dedup import SeenIndex
        from job_pulse.http import HttpClient
        result = pipeline.run_scan([], SeenIndex(), http=HttpClient(),
                                   now=datetime(2030, 1, 15, 17, 5, 9, tzinfo=timezone.utc))
        self.assertEqual(result.started, "2030-01-15 09:05:09")   # Pacific wall time, no zone suffix

    def test_serial_round_trip(self):
        self.assertEqual(serial_to_text(46373 + 32709 / 86400), "2026-12-17 09:05:09")
        self.assertEqual(serial_to_text(46303), "2026-10-08 00:00:00")


if __name__ == "__main__":
    unittest.main()
