"""Existing sheet rows must expose their destination URLs to de-duplication.

Google Sheets returns =HYPERLINK("url", "Apply") as plain "Apply" in formatted reads, so production
previously indexed no URLs from existing rows. Reproduces the baseline duplicate: a historical row
whose Job Key was corrupted (not matchable by key) but whose link points at the same posting.
"""

import unittest

from job_pulse.sheet import HEADER, LEGACY_HEADER, build_row, read_rows, state_from_rows

KI, LI = HEADER.index("Job Key"), HEADER.index("Apply Link")


def formula(url):
    return f'=HYPERLINK("{url}", "Apply")'


class FormulaSheet:
    """Holds formulas; get_all_values() shows what Sheets displays (the link label)."""

    def __init__(self, header, rows, inserted_before_formula_read=None):
        self.header = list(header)
        self.rows = [list(r) for r in rows]
        self.late = inserted_before_formula_read
        self.batch_calls = []

    def get_all_values(self):
        shown = [list(self.header)]
        for r in self.rows:
            shown.append([("Apply" if str(v).startswith("=HYPERLINK") else v) for v in r])
        return shown

    def batch_get(self, ranges, value_render_option=None, date_time_render_option=None):
        self.batch_calls.append((tuple(ranges), value_render_option))
        rows = [self.header] + ([self.late] if self.late else []) + self.rows   # a row inserted meanwhile
        cols = [self.header.index(n) for n in ("Job Key", "Apply Link", "Discovered") if n in self.header]
        return [[[r[c]] if c < len(r) else [] for r in rows] for c in cols]


def row(key, url, company="Twitch", status=""):
    r = [""] * len(HEADER)
    r[0], r[KI], r[LI], r[HEADER.index("Status")] = company, key, formula(url), status
    return r


class ReadRowsTests(unittest.TestCase):
    URL = "https://job-boards.greenhouse.io/twitch/jobs/8700578002"

    def test_formatted_read_alone_hides_urls(self):
        ws = FormulaSheet(HEADER, [row(" witch:8700578002", self.URL, " witch", "Applied")])
        seen, _ = state_from_rows(ws.get_all_values(), HEADER, {"Twitch": "twitch"})
        self.assertEqual(seen.urls, set())          # the defect

    def test_corrupted_key_row_is_still_found_by_url(self):
        ws = FormulaSheet(HEADER, [row(" witch:8700578002", self.URL, " witch", "Applied")])
        rows = read_rows(ws, HEADER)
        self.assertEqual(ws.batch_calls, [(("H:H", "G:G", "F:F"), "FORMULA")])
        self.assertEqual(rows[1][LI], formula(self.URL))
        self.assertEqual(rows[1][HEADER.index("Status")], "Applied")    # other cells as displayed
        seen, _ = state_from_rows(rows, HEADER, {"Twitch": "twitch"})
        self.assertEqual(seen.duplicate_reason("twitch:8700578002", "Twitch:8700578002", self.URL + "?gh_src=x"),
                         "same application URL")

    def test_links_are_joined_by_job_key_not_position(self):
        late = row("acme:9", "https://acme.example/9", "Acme")
        ws = FormulaSheet(HEADER, [row("twitch:1", "https://t.example/1"), row("twitch:2", "https://t.example/2")],
                          inserted_before_formula_read=late)
        rows = read_rows(ws, HEADER)
        self.assertEqual([r[LI] for r in rows[1:]], [formula("https://t.example/1"), formula("https://t.example/2")])

    def test_v2_rows_round_trip(self):
        record = {"company": "Acme", "title": "SWE", "location": "Austin, TX", "work_type": "Onsite",
                  "posted": "2026-12-01", "discovered": "2026-12-14 10:00:00 PST", "url": "https://x.com/j/1",
                  "key": "acme:1", "priority": "HIGH", "role_category": "Software", "level": "Entry",
                  "employment_type": "Full-time", "discovery": "Baseline"}
        ws = FormulaSheet(HEADER, [build_row(record, HEADER)])
        seen, tracking = state_from_rows(read_rows(ws, HEADER), HEADER, {"Acme": "acme"})
        self.assertIn("https://x.com/j/1", seen.urls)
        self.assertEqual(tracking.jobs["acme:1"].discovery, "Baseline")

    def test_rows_without_a_formula_keep_their_displayed_value(self):
        plain = row("acme:2", "x")
        plain[LI] = "https://plain.example/2"
        ws = FormulaSheet(LEGACY_HEADER, [plain[:len(LEGACY_HEADER)]])
        rows = read_rows(ws, LEGACY_HEADER)
        self.assertEqual(rows[1][LI], "https://plain.example/2")


if __name__ == "__main__":
    unittest.main()
