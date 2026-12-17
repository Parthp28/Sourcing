# Job Pulse Sourcing (v2)

Job Pulse monitors public company career boards every hour and appends newly discovered,
relevant **US** software, AI/ML, data and quant roles (internship, new-grad and early-career)
to a Google Sheet. It runs on GitHub Actions at zero cost and stores no applicant profile,
resume, contact details or application history in Git.

## Pipeline

```text
config/companies.yaml (schema v2, ~340 approved employers)
  -> registry loader: only active + eligible + verified-source companies are scanned
  -> public career-source requests (per-host pacing and circuit breakers, bounded retries,
     no retry on HTTP 429, bot challenges reported and never bypassed)
  -> title gate (role family + seniority)
  -> descriptions fetched only for title-passing jobs, within a per-source budget
  -> mandatory gates: strict US-only location (fail closed) -> job-level restrictions
     (sponsorship denial, citizenship / clearance / export control) -> education ->
     experience (<= 3 years required) -> explicit graduation window
  -> application priority (HIGH / MEDIUM / REVIEW)
  -> de-duplication (job key, v1 keys, application URL, requisition number)
  -> Discovery label (Baseline / New), availability tracking, append to Google Sheets
  -> health report (coverage, completeness, rejections, failures)
```

## Eligibility gates

Every gate is mandatory; failing one rejects the job with a recorded stage and reason.

- **Location:** structured country fields first, then case-sensitive state codes, full state
  names, and known US hubs. Ambiguous, placeholder, generic-remote and foreign locations are
  rejected. This also applies to jobs whose description could not be loaded.
- **Restrictions:** explicit sponsorship denials, "without sponsorship now or in the future",
  citizenship, security clearance and export-control requirements. Silence is allowed.
- **Education** (`job_pulse/education.py`): rejects mandatory requirements that exclude the
  candidate's degree — a completed PhD with no alternative, current PhD enrollment, a title
  that targets PhD candidates, or current undergraduate enrollment for a graduate student.
  "Master's or PhD", "PhD or equivalent experience" and "PhD preferred" are accepted, and a
  bare mention of PhDs is not a requirement.
- **Experience:** more than 3 required years is rejected (preferred years do not reject).
- **Graduation window:** an explicit window that excludes the candidate's expected date.

### Candidate profile (kept out of the repository)

| Variable | Values |
|---|---|
| `SOURCING_DEGREE` | `bachelors`, `masters` or `phd` |
| `SOURCING_GRADUATION` | `YYYY-MM` |

Production runs (and dry runs given `--require-profile`) exit with code 2 before any network or
Sheets access when either value is missing or invalid, so the eligibility filters are never
silently off. A value that is set but invalid stops every run. Plain local dry runs without the
variables run with those two filters disabled, and the report says so.

In GitHub Actions these come from repository **secrets**, which are masked in logs (variables
are not masked, and workflow logs of a public repository are public). The run report states
which profile filters were enabled, never their values.

## Priority

Priority orders eligible jobs; it never admits an ineligible one (`job_pulse/priority.py`).

| Priority | Rule (first match wins) |
|---|---|
| REVIEW | description missing or partial; education requirement ambiguous |
| HIGH | internship, new-grad / university / entry-level title, Engineer I and equivalents |
| MEDIUM | Engineer II and equivalents |
| HIGH | explicitly requires 0-2 years |
| MEDIUM | explicitly requires more than 2 and up to 3 years |
| REVIEW | no level in the title and no experience requirement (uncertain seniority), or only high preferred years |

## Description completeness

Each evaluated job records where its description came from (`listing`, `detail`, `summary`,
`none`) and its status:
- **complete:** at least 300 characters of text.
- **partial:** a summary or short text.
- **missing:** not loaded.

A complete description that says nothing about sponsorship is complete. A job evaluated without
a complete description passes the same gates on the text available, but its priority is REVIEW.

When a description fetch is over the per-source budget, or a host starts refusing requests, the
job is deferred rather than rejected, so a later run picks it up. The fetch order rotates hourly.

## De-duplication

A job is only a duplicate on strong evidence:
- the same job key (`<registry id>:<ATS job id>`), including v1 keys already in the sheet;
- the same canonical application URL (tracking parameters removed);
- the same employer requisition number. One requisition posted separately per location gives one
  row, and the other locations are listed in its notes;
- within one run, identical title, location and description on a different career board.

Different requisitions with the same title and location are separate jobs and are kept. If their
descriptions are also identical, the row is annotated "possible repost".

There are limits across runs:
- Repost detection relies on URLs and requisition numbers. Lever, Ashby, Eightfold and Amazon do
  not expose a requisition number, so a repost under a new id and URL counts as a new job.
- Descriptions of earlier jobs are not stored.

## Baseline, discovery and availability

The first successful v2 scan is the baseline: every eligible open job is recorded with
`Discovery = Baseline`. Baseline jobs are real opportunities, but they are not newly posted and
no notifications are sent for them; v2 sends no notifications at all.

Later jobs are `New`. When an employer yields rows for the first time (for example, a source
that started working later), its jobs are `Baseline` unless the ATS gives a reliable posting date
after tracking began. `Posted` is the ATS's own date (blank when unreliable); `Discovered` is when
the tracker first saw the job, and it is never overwritten.

Closed-job tracking writes only the `Availability` and `Last Seen` cells:
- Only sources that list a whole board (Greenhouse, Ashby, Lever, Workable, Recruitee,
  SmartRecruiters, Goldman Sachs, D. E. Shaw), and only when fully scanned in the current run,
  count as evidence.
- A job missing from such a listing becomes `Not seen since <date>`. It becomes
  `Possibly closed` after a second complete scan at least 2 days later, and `Open` again if it
  reappears.
- Failed, empty, partial and query-based scans never change availability.
- Rows are never deleted, and the Status column is never written.

## Employer registry

`config/companies.yaml` is self-contained: nothing outside `config/` is needed at runtime. Each
employer records:
- sector and size;
- careers URL and ATS source;
- `source_status`;
- sponsorship class and evidence;
- `active`.

| Class | Meaning |
|---|---|
| `SPONSOR_CONFIRMED` | official career portal (posting or careers policy) states US visa sponsorship |
| `SPONSOR_CONDITIONAL` | official source states case-by-case / conditional sponsorship |
| `HISTORICAL_SPONSOR` | traceable recent H-1B filing evidence, no known company-wide denial |

Evidence types stay distinct:
- `career_portal`;
- `uscis_approvals` (approved petitions);
- `dol_lca` (certified Labor Condition Applications, a prerequisite filing, not an approval).

DOL figures: h1b.report open data (CC BY 4.0) derived from DOL OFLC disclosure files.

`source_status` is one of `verified`, `verified_empty`, `challenged`, `rate_limited` (the host
refused this client before the source could be verified), `needs_adapter`, `blocked` or `unresolved`.

`challenged` sources (19 Workday tenants that answer every request with a Cloudflare bot
challenge) stay active in the registry but are attempted only by the daily recheck: the run that
starts in the 06:00 Pacific hour (`--recheck-challenged auto`, the default). Hourly runs list them
under `challenged.held_until_recheck` in `health.json`; a recheck that succeeds lists the source
under `challenged.recovered`, which is the signal to set it back to `verified`.

Supported sources:
- Greenhouse, Lever (US + EU), Ashby, Workable, Recruitee
- Workday (tenant/site/shard, with a server-side US country facet when the tenant offers one)
- Amazon Jobs, SmartRecruiters
- Eightfold (v2 and PCSX), Oracle Cloud Recruiting
- Goldman Sachs (public role-search API)
- Apple (public search and job pages)
- IBM (public search API; summaries only)
- D. E. Shaw (careers page)

```bash
python scripts/registry_health.py --only <id>      # non-destructive source check
python scripts/registry_health.py --pending        # also probe unverified Workday tenants
```

## Coverage reporting

Each run's `health.md` / `health.json` reports configured active employers separately from the
outcome of the run:

| Outcome | Meaning |
|---|---|
| successfully scanned | listing loaded and every candidate evaluated |
| partially scanned | listing loaded but some descriptions were deferred or refused |
| empty | valid board with no postings |
| failed | rate limited, bot challenge, forbidden, timeout, HTTP or parse error |

Query-scoped sources that reached their page cap are listed separately. The report also gives
coverage by sector, description completeness by ATS, rejections by stage, priority counts and
runtime.

## Google Sheet

Rows are inserted at row 2 and mapped by header name.
- Manual columns (Status, Applied Date, Notes, Resume) are never written.
- `Classification` holds the priority, and `Classification Reason` says why.
- Six columns are appended to the v1 header by `--migrate-sheet-header`, which is additive and
  needed once: Role Category, Level / Experience, Employment Type, Discovery, Availability and
  Last Seen.
- Row 1 is never rewritten.

Secrets (GitHub Actions only): `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`, `SOURCING_DEGREE` and
`SOURCING_GRADUATION` (the last two are required in production).

## Workflows

| Workflow | Trigger | Sheets access |
|---|---|---|
| `validate-v2` | push to `sourcing-v2` | none: tests, registry validation, source health and a live dry run; only aggregate reports are uploaded |
| `registry-health` | manual | none |
| `scan` | hourly at minute 17, and manual | production; manual runs only when `dry_run` is false |

## Operations

Production runs entirely on GitHub Actions; no local machine needs to be on.

- **Concurrency:** `scan` uses the `hourly-scan` concurrency group without cancellation, so a run
  never overlaps another; a run that would start while one is active waits.
- **Workday retry:** sources marked `challenged` are attempted only by the run that starts in the
  06:00 Pacific hour; every run's `health.md` lists them as held or recovered.
- **Source health:** each run uploads `scan-health` (aggregate counts only, kept 7 days). The
  manual `registry-health` workflow probes every configured source.
- **Inactivity pause:** GitHub disables scheduled workflows in a public repository after 60 days
  without repository activity. Signs: no new `scan` runs in the Actions tab, the workflow shows
  "This scheduled workflow is disabled because there hasn't been activity in this repository for
  at least 60 days", `gh workflow list --all` shows `scan  disabled_inactivity`, and job alert
  emails stop. Recovery: Actions -> scan -> "Enable workflow" (or `gh workflow enable scan`), then
  optionally "Run workflow" with `dry_run` unchecked to catch up; jobs still listed are picked up
  as New. Any commit to the repository resets the 60-day window.
- **Failures:** a run fails (and GitHub emails the owner) when more than 25% of attempted sources
  fail with errors; bot challenges and rate limits are reported but do not fail the run.

## Job alert emails

`apps_script/Code.js` is a Google Apps Script bound to the tracker sheet. It runs on Google's
servers under the sheet owner's account (no service-account key, password or paid service) and
emails that account:

- hourly, one combined email listing rows with Discovery = New and Classification HIGH or MEDIUM
  that were not emailed before, HIGH first: company, title, US location, internship / full-time,
  priority, discovery time (Pacific), the real application URL and a link to the sheet;
- nothing for REVIEW, Baseline or historical rows, availability changes, or when nothing qualifies.

Each emailed Job Key is recorded in the script's properties only after the email is accepted, so a
failed send is retried the next hour and a job is never emailed twice. Only rows discovered in the
last 14 days are candidates; keys are remembered for 45 days. A script lock prevents overlapping
runs. The script only reads the sheet. Apps Script emails the owner if a run fails.

Tests (mocked Google services): `node --test apps_script/notifier.test.js`.

Deployment (once, no extra tooling): in the sheet open Extensions -> Apps Script, replace the
editor's `Code.gs` with `apps_script/Code.js`, save, select `setup` and click Run, then approve the
permissions (`@OnlyCurrentDoc` limits them to: view this spreadsheet, send email as you, manage the
script's triggers, see your email address). `setup()` installs the hourly trigger and sends a
`[TEST]` email.

## Running locally

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -t .
.venv/bin/python main.py --dry-run --out out --state out/state.json   # live, read-only, no Sheets
```

Dry runs write:
- `out/feed.csv` and `out/accepted.json`;
- `out/rejected.csv`;
- `out/health.{json,md}`.

With `--state`, repeated dry runs exercise de-duplication, baseline and availability.

GitHub Actions uploads only `health.{json,md}` (and `registry_health.json`). The job-level files stay
on the runner: the public repository's artifacts are downloadable, and the list of jobs that passed
or failed the education and graduation gates would let a reader infer the candidate profile.

## Privacy boundary

This public repository must never contain:
- personal contact information, resumes or work authorization documents;
- application answers or history;
- the candidate profile values;
- service-account JSON or API keys.

Research datasets and HTTP caches stay in the gitignored `research/` folder.
