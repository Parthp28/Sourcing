import tempfile
import textwrap
import unittest
from pathlib import Path

from job_pulse.dedup import SeenIndex, canonical_url, description_hash, fingerprint, requisition_key
from job_pulse.registry import ELIGIBLE_CLASSES, RegistryError, load_registry, scannable
from job_pulse.sheet import (ADDED_COLUMNS, HEADER, LEGACY_HEADER, SheetSchemaError, build_row, ensure_header,
                             state_from_rows, update_tracking)


def write_registry(body: str) -> Path:
    tmp = Path(tempfile.mkdtemp()) / "companies.yaml"
    tmp.write_text(textwrap.dedent(body))
    return tmp


BASE = """
schema_version: 2
companies:
  - id: acme
    name: Acme
    sector: Mid-size & Growth Tech
    source: {ats: greenhouse, token: acme}
    source_status: verified
    sponsorship: {class: HISTORICAL_SPONSOR, evidence: [{type: dol_lca, employer: Acme Inc, last_fy: 2026}]}
    active: true
  - id: beta
    name: Beta
    sector: Banking, Finance & Asset Mgmt
    source: {ats: workday, tenant: beta, site: Ext}
    source_status: rate_limited
    sponsorship: {class: HISTORICAL_SPONSOR, evidence: [{type: uscis_approvals, petitioner: BETA INC}]}
    active: false
  - id: gamma
    name: Gamma
    sector: Big Tech & Enterprise
    source: {ats: greenhouse, token: gamma}
    source_status: verified
    sponsorship: {class: SPONSOR_CONFIRMED, evidence: [{type: career_portal, url: "https://x", statement: "We sponsor visas"}]}
    active: false
"""


class RegistryTests(unittest.TestCase):
    def test_production_registry_is_valid_and_self_contained(self):
        companies = load_registry()
        self.assertGreaterEqual(len(companies), 250)
        active = scannable(companies)
        self.assertGreater(len(active), 150)
        for c in companies:
            self.assertIn(c.sponsorship_class, ELIGIBLE_CLASSES)
            self.assertTrue(c.evidence, c.name)
        for c in active:
            self.assertIn(c.source_status, ("verified", "verified_empty", "challenged"))
        ids = [c.id for c in companies]
        self.assertEqual(len(ids), len(set(ids)))

    def test_production_registry_fixes_dead_v1_tokens(self):
        by_name = {c.name: c for c in load_registry()}
        for name, token in {"ClickHouse": "clickhouse", "Amplitude": "amplitude", "Cribl": "cribl"}.items():
            if name in by_name and by_name[name].active:
                self.assertEqual(by_name[name].ats, "ashby", name)
        if "Aircall" in by_name:
            self.assertEqual(by_name["Aircall"].source.get("token"), "aircallioinc")
        sf = by_name["Salesforce"]
        self.assertEqual((sf.ats, sf.source["shard"]), ("workday", "wd12"))

    def test_inactive_and_unverified_are_not_scannable(self):
        companies = load_registry(write_registry(BASE))
        self.assertEqual([c.id for c in scannable(companies)], ["acme"])

    def test_active_without_verified_source_is_rejected(self):
        bad = BASE.replace("source_status: rate_limited\n    sponsorship: {class: HISTORICAL_SPONSOR, evidence: [{type: uscis_approvals, petitioner: BETA INC}]}\n    active: false",
                           "source_status: rate_limited\n    sponsorship: {class: HISTORICAL_SPONSOR, evidence: [{type: uscis_approvals, petitioner: BETA INC}]}\n    active: true")
        with self.assertRaises(RegistryError):
            load_registry(write_registry(bad))

    def test_ineligible_class_and_missing_evidence_rejected(self):
        with self.assertRaises(RegistryError):
            load_registry(write_registry(BASE.replace("class: HISTORICAL_SPONSOR, evidence: [{type: dol_lca, employer: Acme Inc, last_fy: 2026}]",
                                                      "class: UNKNOWN, evidence: []")))
        with self.assertRaises(RegistryError):
            load_registry(write_registry(BASE.replace("[{type: dol_lca, employer: Acme Inc, last_fy: 2026}]", "[]")))

    def test_duplicate_ids_and_boards_rejected(self):
        dup = BASE + BASE.split("companies:\n", 1)[1].split("  - id: beta")[0]
        with self.assertRaises(RegistryError):
            load_registry(write_registry(dup))

    def test_v1_file_refused(self):
        with self.assertRaises(RegistryError):
            load_registry(write_registry("companies:\n- {name: Stripe, ats: greenhouse, token: stripe}\n"))


class DedupTests(unittest.TestCase):
    def test_canonical_url_strips_tracking_keeps_ids(self):
        self.assertEqual(canonical_url("https://Boards.Greenhouse.io/acme/jobs/1?gh_src=abc&utm_source=li"),
                         "https://boards.greenhouse.io/acme/jobs/1")
        self.assertEqual(canonical_url("https://acme.com/careers?gh_jid=123&utm_medium=x"),
                         "https://acme.com/careers?gh_jid=123")
        self.assertEqual(canonical_url("https://jobs.lever.co/acme/abc?lever-source=LinkedIn&lever-origin=applied"),
                         "https://jobs.lever.co/acme/abc")

    def test_fingerprint_ignores_noise(self):
        a = fingerprint("acme", "Software Engineer, New Grad (Remote - US)", "New York, NY; United States")
        b = fingerprint("acme", "Software Engineer - New Grad", "New York, NY")
        self.assertEqual(a, b)
        self.assertNotEqual(a, fingerprint("acme", "Software Engineer, New Grad", "Austin, TX"))

    def test_same_job_on_repeated_scans_and_v1_keys(self):
        idx = SeenIndex({"Acme:123"})
        self.assertEqual(idx.duplicate_reason("acme:123", "Acme:123"), "already tracked (v1 job key)")
        self.assertFalse(idx.duplicate_reason("acme:999", "Acme:999"))
        idx.add("acme:999")
        self.assertEqual(idx.duplicate_reason("acme:999", "Acme:999"), "already tracked (job key)")

    def test_same_title_and_location_with_different_requisitions_are_distinct(self):
        idx = SeenIndex()
        fp = fingerprint("acme", "Software Engineer", "Austin, TX")
        idx.add("acme:1", "https://x.com/j/1", requisition_key("acme", "R-1"), fp, "greenhouse:acme", "h-team-a")
        self.assertEqual(idx.duplicate_reason("acme:2", "Acme:2", "https://x.com/j/2", requisition_key("acme", "R-2"),
                                              fp, "greenhouse:acme", "h-team-b"), "")
        # even an identical description on the same board is kept (annotated, not suppressed)
        self.assertEqual(idx.duplicate_reason("acme:3", "Acme:3", "https://x.com/j/3", "", fp, "greenhouse:acme",
                                              "h-team-a"), "")
        self.assertEqual(idx.possible_repost_of(fp, "greenhouse:acme", "h-team-a"), "acme:1")

    def test_tracking_url_variant_is_a_duplicate(self):
        idx = SeenIndex()
        idx.add("acme:1", "https://x.com/j/1?utm_source=li")
        self.assertEqual(idx.duplicate_reason("acme:1b", "", "https://x.com/j/1?gh_src=abc"), "same application URL")

    def test_repost_with_matching_requisition(self):
        idx = SeenIndex()
        idx.add("acme:1", requisition=requisition_key("acme", "JR-1001"))
        self.assertEqual(idx.duplicate_reason("acme:77", "", "", requisition_key("acme", "jr-1001")),
                         "same requisition (repost)")

    def test_duplicate_across_career_boards(self):
        idx = SeenIndex()
        fp = fingerprint("acme", "Data Engineer", "Austin, TX")
        idx.add("acme:1", "https://boards.greenhouse.io/acme/jobs/1", "", fp, "greenhouse:acme", "same-text")
        self.assertEqual(idx.duplicate_reason("acme-labs:9", "", "https://acme.wd1.myworkdayjobs.com/x/9", "", fp,
                                              "workday:acme-labs", "same-text"), "same posting on another career board")
        self.assertEqual(idx.duplicate_reason("acme-labs:9", "", "https://acme.wd1.myworkdayjobs.com/x/9", "", fp,
                                              "workday:acme-labs", "other-text"), "")

    def test_changed_description_keeps_identity(self):
        idx = SeenIndex()
        idx.add("acme:1", "https://x.com/j/1", "", "fp", "greenhouse:acme", description_hash("<p>old text " * 10))
        self.assertTrue(idx.duplicate_reason("acme:1", "Acme:1", "https://x.com/j/1", "", "fp", "greenhouse:acme",
                                             description_hash("<p>new text " * 10)))

    def test_state_round_trip(self):
        idx = SeenIndex()
        idx.add("acme:1", "https://x.com/j/1", "acme|r-1")
        again = SeenIndex.from_state(idx.to_state())
        self.assertEqual((again.keys, again.urls, again.requisitions), (idx.keys, idx.urls, idx.requisitions))


class FakeWorksheet:
    def __init__(self, header, rows=()):
        self.rows = [list(header)] + [list(r) for r in rows]
        self.updates = []
        self.inserted = []
        self.batches = []

    def row_values(self, n):
        return self.rows[n - 1]

    def col_values(self, n):
        return [r[n - 1] if n - 1 < len(r) else "" for r in self.rows]

    def update(self, values, range_name):
        self.updates.append((range_name, values))
        self.rows[0] = self.rows[0] + values[0]

    def batch_update(self, data, value_input_option):
        self.batches.append(data)

    def insert_rows(self, rows, row, value_input_option):
        self.inserted.append(rows)


RECORD = {"company": "Acme", "title": "Software Engineer", "location": "Austin, TX", "work_type": "Onsite",
          "posted": "2026-12-01", "discovered": "2026-12-14 10:00:00 PST", "url": "https://x.com/j/1",
          "key": "acme:1", "role_category": "Software", "level": "New Grad / Entry", "employment_type": "Full-time",
          "priority": "HIGH", "priority_reason": "new grad / entry-level title", "notes": "", "discovery": "Baseline"}


class SheetTests(unittest.TestCase):
    def test_legacy_header_untouched_without_migration_flag(self):
        ws = FakeWorksheet(LEGACY_HEADER)
        self.assertEqual(ensure_header(ws, migrate=False), LEGACY_HEADER)
        self.assertEqual(ws.updates, [])

    def test_migration_only_appends_columns(self):
        ws = FakeWorksheet(LEGACY_HEADER)
        self.assertEqual(ensure_header(ws, migrate=True), HEADER)
        self.assertEqual(ws.updates, [("O1:T1", [ADDED_COLUMNS])])
        self.assertEqual(ws.rows[0][: len(LEGACY_HEADER)], LEGACY_HEADER)

    def test_partially_migrated_header_is_completed(self):
        ws = FakeWorksheet(LEGACY_HEADER + ADDED_COLUMNS[:3])
        self.assertEqual(ensure_header(ws, migrate=True), HEADER)
        self.assertEqual(ws.updates, [("R1:T1", [ADDED_COLUMNS[3:]])])

    def test_unknown_header_is_never_overwritten(self):
        ws = FakeWorksheet(["Company", "Role", "Something Else"])
        with self.assertRaises(SheetSchemaError):
            ensure_header(ws, migrate=True)
        self.assertEqual(ws.updates, [])

    def test_row_maps_by_name_and_leaves_manual_columns_blank(self):
        row = build_row(RECORD, HEADER)
        self.assertEqual(len(row), len(HEADER))
        for col in ("Status", "Applied Date", "Notes", "Resume"):
            self.assertEqual(row[HEADER.index(col)], "")
        self.assertEqual(row[HEADER.index("Job Key")], "acme:1")
        self.assertEqual(row[HEADER.index("Classification")], "HIGH")
        self.assertEqual(row[HEADER.index("Discovery")], "Baseline")
        self.assertEqual(row[HEADER.index("Last Seen")], "2026-12-14")
        self.assertTrue(row[HEADER.index("Apply Link")].startswith('=HYPERLINK("https://x.com/j/1"'))
        self.assertEqual(len(build_row(RECORD, LEGACY_HEADER)), len(LEGACY_HEADER))

    def test_state_from_rows(self):
        rows = [HEADER, build_row(RECORD, HEADER)]
        seen, tracking = state_from_rows(rows, HEADER, {"Acme": "acme"})
        self.assertIn("acme:1", seen.keys)
        self.assertIn("https://x.com/j/1", seen.urls)
        self.assertEqual(tracking.jobs["acme:1"].company_id, "acme")
        self.assertEqual(tracking.jobs["acme:1"].discovery, "Baseline")

    def test_tracking_update_touches_only_availability_cells_of_matching_rows(self):
        mine = build_row(RECORD, HEADER)
        mine[HEADER.index("Status")] = "Applied"
        other = build_row(dict(RECORD, key="acme:2"), HEADER)
        ws = FakeWorksheet(HEADER, [other, mine])   # row order differs from when state was read
        written = update_tracking(ws, HEADER, {"acme:1": ("Possibly closed", "2026-12-10"), "gone:9": ("Open", "x")})
        self.assertEqual(written, 1)
        ranges = sorted(c["range"] for c in ws.batches[0])
        self.assertEqual(ranges, ["S3", "T3"])  # Availability / Last Seen of row 3 only
        self.assertNotIn("I3", ranges)          # Status column never written


if __name__ == "__main__":
    unittest.main()
