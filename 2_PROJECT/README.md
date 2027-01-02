# Patient Tracking Pipeline

A small data-engineering project that tracks hospital patients from **daily census files** (one file per day
listing every patient in hospital that day). It stores those days in a database (Postgres or DuckDB), checks each day against the day
before, builds patient and admission tables through a bronze → silver → gold (medallion) pipeline, and shows the
results in a Streamlit app.

What it does today:

- Stores every daily input in one database. The version before an edit is kept for good; an archived day is deleted
  after 7 days.
- Detects admissions, discharges, readmissions, transfers, and coverage / region changes from the daily files.
- Holds suspicious rows (identity changes, duplicates, invalid values, coverage flip-flops) out of bronze and lists
  them for a person to review and correct.
- Builds SCD1 / SCD2 coverage history, coverage per admission, leakage-safe features and a release-gated gold table.
- Gives a GREEN / YELLOW / RED release status and copies released gold into the database.

All data in this repository is synthetic.

---

## Contents

- [Architecture](#architecture)

1. [Main workflow and other tools](#main-workflow-and-other-tools)
2. [Prerequisites](#prerequisites)
3. [Installation](#installation)
4. [Launch the app](#launch-the-app)
5. [Project layout](#project-layout)
6. [User guide](#user-guide)
7. [Input format](#input-format)
8. [How data is stored](#how-data-is-stored)
9. [How patient events are detected](#how-patient-events-are-detected)
10. [What the dates mean](#what-the-dates-mean)
11. [Review and audit features](#review-and-audit-features)
12. [Checks and tests](#checks-and-tests)
13. [Running the pipeline from the command line](#running-the-pipeline-from-the-command-line)
14. [Troubleshooting](#troubleshooting)

---

## Architecture

![The app reads the last 7 days from Redis and older days from Postgres; saves go to Postgres and then through the pipeline](docs/architecture.svg)

The 27 tables and how they link:

![patient_master has one row per patient; daily rows, held rows, admissions, coverage cases and flags link to it](docs/data_model.svg)

---

## Main workflow and other tools

| | What | Where |
|---|---|---|
| **Main workflow** | Streamlit app: add days, run gates and the full pipeline, review, correct | `app/` |
| **Main pipeline** | The nine scripts the app runs in order (see [Run the pipeline](#4-run-the-full-pipeline)) | `run_patient_tracking.py`, `tests/`, `engineering/` |
| Model tests | Measures how well the models answer *Ask the data* questions; not used by the app | `evaluation/` |
| Maintenance | One-off scripts for moving or upgrading a database; not used by the app | `engineering/maintenance/` |
| Optional | Two SQL query files and a script that runs them on the pipeline's CSVs | `engineering/sql/` |

---

## Prerequisites

- **Python 3.11 or newer** (`requires-python = ">=3.11"` in `pyproject.toml`).
- **[uv](https://docs.astral.sh/uv/)** (recommended). The repository has a `uv.lock`.
- Python packages: listed in `pyproject.toml` and installed by `uv sync`.

Nothing else is needed: without any settings the app keeps its data in **DuckDB**, a single file. These are optional:

- **Postgres**, for several people using the app at once (see [Core schema](#core-schema-db)).
- **Redis**, for faster reads of the last 7 days (see [The last 7 days in Redis](#the-last-7-days-in-redis-engineeringrecent_cachepy)).
- **A Groq API key** (`GROQ_API_KEY` in `2_PROJECT/.env`) or **Ollama**, for *Ask the data*. Groq is used when there is a key;
  it gets the question and the table descriptions, never patient rows. Without either, built-in rules answer common questions.

---

## Installation

From the **repository root** (the folder that contains `pyproject.toml`):

```bash
uv sync
```

This creates `.venv/` and installs the locked dependencies. `pyproject.toml` sets `[tool.uv] package = false`, so
the project itself is not installed as a package; only its dependencies are.

Without uv (standard `venv` + `pip`):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install "pandas>=2.2" "duckdb>=1.1" "streamlit>=1.66.1" "plotly>=7.1.0" "pypdf>=7.0.0" "reportlab>=5.1.0" \
  "psycopg[binary]>=3.2" "openai>=3.65.0" "redis>=5" "pytest>=8" "fakeredis>=2.26"
```

On Windows, activate it with `.venv\Scripts\activate`. In the commands below, leave out `uv run`.

---

## Launch the app

From the **repository root**, make the sign-in accounts once, then start the app:

```bash
uv run python 2_PROJECT/app/demo_accounts.py
uv run streamlit run 2_PROJECT/app/streamlit_app.py
```

The first command asks for a password for each of the four accounts and writes `.streamlit/secrets.toml`, which is git-ignored
and holds only salted hashes. Use the demo password shown on the sign-in page: that page always shows the same one, so an
account with another password won't open with it. To change the accounts, run the command again and restart the app.

Streamlit prints the local URL (by default `http://localhost:8501`).

The app finds its files from its own location, not from the current directory. If you activated `.venv` yourself,
`streamlit run 2_PROJECT/app/streamlit_app.py` works too.

**Settings (optional).** Without a settings file the app uses DuckDB and no Redis. To use Postgres, Redis or Groq, copy
`2_PROJECT/.env.example` to `2_PROJECT/.env` and edit it.

> **First launch:** a fresh copy has no database, so the app makes an empty one and the pages have nothing to show until
> you add days (see [Add daily data](#1-add-daily-data)). Nothing is imported from `data/fixtures/` by itself. To try it with
> the two sample days, sign in as `admin`, switch on CSV upload, and upload `day24_patients.csv` and then
> `day25_patients.csv` from that folder.

---

## Project layout

Paths are relative to `2_PROJECT/`.

```
app/
  streamlit_app.py      Streamlit UI: a menu per role (Home, Summary, Daily patients, Insurance changes, Approvals,
                        Rows to review, Technical tools)
  ui.py                 Shared look: status pills, the task list, before/after diff table
 People and what they have to do
  welcome.py            The page before sign-in: totals from core and issues by type, never a patient ID
  auth.py               Sign-in, and what each role may do
  sessions.py           Who is signed in, and the rows they typed but haven't saved yet; signs out after 5 idle minutes
  demo_accounts.py      Writes the sign-in accounts to .streamlit/secrets.toml
  tasks.py              What each person has to do next (one line per issue on Home, menu counts) and one-click duplicate fixes
  approvals.py          Change requests: a second person approves a change to rows entered before today
 Saving days and running the pipeline
  store.py              App access to the database; pipeline_runs and gold_* tables
  entry_checks.py       Checks a day's rows before they are saved, and fills in a known patient's details
  gates.py              Pre-run gates (structure only)
  pipeline.py           Runs the nine pipeline steps, builds the run record, releases gold; rule explanations
  checks.py             The run that starts by itself after a save, and what it says when it is done
  runner.py             Runs it in the background, one at a time, and keeps its percentage
  core_sync.py          Rebuilds the core tables after a released run
 Insurance changes
  coverage_cases.py     Each insurance change from submitted to verified or sent back
  coverage_forms.py     The change forms (PDF) stored with each case
  fill_coverage_pdf.py  Fills in the blank form (templates/Coverage_Change_Review_Form.pdf)
 Ask the data
  ask_ai.py             Turns a question into SQL with a model (Groq or Ollama), checks the SQL and runs it read-only
  ask_rules.py          Answers the questions it knows with fixed rules, when the model is off or fails
  ollama/               Setup file for one of the local models
 Looking at the data
  search.py             The search bar: finds a patient, a facility or a day in the database, never with a model
  period.py             The dates picked at the top of every page
  snapshot.py           "Who is in hospital on date X"
  events.py             Admitted / discharged / readmitted / transferred / coverage & region changed
  changes.py            Change report: every change to a patient's details
  issues.py             Turns held rows / human-review flags into one card per issue
  flags.py              Persistent flag tracking (first flagged, open for, needs review, resolved)
engineering/
 Pipeline steps
  incremental/incremental_load.py   Compares each day with the day before; writes held rows and review flags
  scd/coverage_history.py           SCD1 current state and SCD2 coverage history
  scd/admission_coverage.py         Coverage at admit / discharge for each admission
  scd/coverage_summary.py           Patients per coverage type and who changed
  python/medallion_pipeline.py      Silver + gold, release gate, review queue, audit trail
  python/leakage_safe_features.py   Features known at admit time
  join/relational_engineering.py    Admissions × facilities join diagnostics
  cdc/cdc_pipeline.py               Day 1 vs day 2 change data capture
  contracts/data_contract.json      Required columns for bronze patients
 Checks and rules
  patient_checks.py     Shared row checks and CSV parsing
  core_rules.py         The hospital rules on the core tables
  duplicate_patients.py Scores pairs of patient IDs that may be one person, and keeps what a reviewer decided
  quick_check.py        Checks only patients with a new or edited row
  rows_to_check.py      Tells incremental_load.py and coverage_history.py which rows the quick check wants (--only)
 Storage
  db.py                 One set of calls for both databases
  db_init.py            Creates the core tables
  daily_inputs.py       Storage of daily inputs (shared by the app and every script)
  stored_rows.py        held_rows and the stored_rows view: each stored row is kept in one place
  patient_master.py     Works out the one row per patient
  recent_cache.py       The last 7 days with data, kept in Redis
  storage_merge.py      Brings a database from before the storage redesign up to date
  storage_limits.py     Deletes archived days after 7 days, shortens run reports after 30
 Other
  cities.py             The cities the app offers
  dates.py              Reads and shows dates (MM/DD/YYYY on screen, YYYY-MM-DD stored)
  sql/                  run_sql_file.py runs a query file on data/bronze: quality_and_gold.sql, temporal_labels.sql
  maintenance/          One-off scripts, not used by the app:
    migrate_to_postgres.py   Copies a DuckDB database to Postgres
    migrate_daily_inputs.py  Imports old daily CSVs
    add_city.py              Adds made-up cities to days saved before city was recorded
    drop_old_tables.py       Drops the tables the storage redesign replaced, once it has checked nothing is lost
db/                     The core tables' SQL: schemas, views, upload rules (see Core schema)
evaluation/             Tests of the Ask the data models: the questions, the scripts that make them, compare_models.py
run_patient_tracking.py Builds bronze patients/admissions from every stored day (pipeline step 1)
tests/
  check_date.py         Every calendar day has exactly one day of data
  check_columns.py      Bronze patients meets the data contract
  test_*.py             Pytest, on temporary databases (see Checks and tests)
data/
  warehouse.duckdb      The database (git-ignored; created on first use)
  bronze/ silver/ gold/ Pipeline outputs (CSV/JSON). bronze/facilities.csv is a static input.
  fixtures/             baseline_admissions.csv (used by medallion) and two sample day files
outputs/                Intake outputs (held rows, human review, change history, summaries)
docs/                   The two diagrams
```

The files a pipeline run makes in `data/bronze`, `data/silver`, `data/gold` and `outputs/` are git-ignored. A fresh copy has
none until the first run. The app's pages don't read them: they show the released gold and the run records in the database, so
they work after a hosted app restarts on an empty disk.

---

## User guide

Each role gets its own menu in the sidebar, with a count next to a page that has something waiting. The top right of
every page shows the latest run's status and notifications, and the bar under the title picks the dates every page
shows (see [The time period](#the-time-period)).

| Role | Menu | Starts on |
|---|---|---|
| Admin | Home · Summary · Daily patients · Insurance changes · Approvals · Rows to review; **Technical tools**: Gates & pipeline run · Run logs & file changes · Flags & history · Audit trail · Change report · Ingest log & day history · Query the database | Home |
| Receptionist | Home · Daily patients · Insurance changes · My requests · Rows to review · Gates & pipeline run | Home |
| Insurance Verifier | Insurance changes · Coverage change report | Insurance changes → 2 · Review |
| Audit Reviewer | Approvals · Audit trail · Flags & runs · Insurance changes (view only) | Approvals |

- **Home** opens with what the project is for, then lists your tasks, most urgent first (a duplicate holding gold back, a form sent back to you, today's roster
  to enter, a request to approve, a readmission to confirm, a flag to check). Each button opens the page where it is
  done, on the right item. An issue is one line that names the patients, for example *Sex changed: P042 (2026-12-30)*.
  Nothing is corrected on Home; that is done on **Rows to review**.
- The **search bar** on every page finds a patient (`P042`), a facility (`F001` or its name) or a day (`12/29/2026`), or two of
  them together. It reads the database directly and shows only what your role may see. An Admin can pass any other text on
  to *Ask the data*.
- **Staying signed in.** Refreshing the page keeps you signed in. After 5 minutes without moving the mouse, a click or a key press you are
  signed out, with a warning a minute before. Rows you typed but didn't save come back when you sign in again. Restarting the
  app signs everyone out and loses unsaved rows.
- **Insurance changes** has three steps: **1 · Submit a form** (Receptionist or Admin), **2 · Review** (the Insurance
  Verifier verifies, sends back or can't verify, after automatic checks re-run on the form; whoever sent it fixes
  what was sent back), **3 · Track status**. Only the Insurance Verifier records decisions. A form uploaded as a scan
  is marked *Scanned form: check by hand*.
- **Approvals** shows each request as the values it changes: an edited row once, its old value struck through next to
  the new one; a deleted or added row once.

### 1. Add daily data

Go to **Daily patients → Add a day**.

Saving starts the pipeline by itself. A bar shows the step it is on and the percentage, also on other pages, and then a
message says what was fixed, which rows are held and that every other row went through. One bad row never costs the day: only
that row waits on **Rows to review**.

**Upload CSVs** (a backup: an Admin switches on **Backup CSV upload** first)

1. Choose **Upload CSVs** and pick one or more CSV files (one file per day).
2. For each file the app shows a preview and its **batch date** (the most common `extract_date` in the file).
   A file with no valid `extract_date` cannot be placed and is skipped; two files with the same date are rejected.
3. The app shows the name it will save the day under (`dayN_patients.csv`). Confirm any prompts:
   - *"… already holds this date. Replace it"* — the existing day is replaced; its old version is kept in history.
   - *"This date is before day 1. Rename every day file by +N"* — all days are renumbered so the new date becomes day 1.
4. Click **Save N day(s)**.

**Enter rows on the page**

1. Choose **Enter rows on the page** and pick a date, or a start and end date (up to 7 days).
   The default is the day after the last stored day.
2. Choose **Copy patients from the day before** (prefilled, then edit: remove discharged patients, add new
   ones) or **Start empty**.
3. Edit the table. `sex`, `region`, `coverage_type`, `admission_type` and `facility_id` have drop-downs.
   `extract_date` is set to the chosen date for every row. Dates can be typed as `12/16/1981`, `12/16/81` or `1981-12-16`:
   the same day written another way is the same date, not a change.
4. Click **Save**. If a patient's coverage changed, add the insurance form now, or choose **Save now, add the form later**:
   then only that patient's row is held until the form is in and verified. **Back to my rows** keeps everything you typed.

**Historical ingest** (many past days at once) is on **Daily patients → Historical ingest**:

- *One day per file*, or *One file with many days* (split by `extract_date`; a row without a valid date goes with
  the day of the row above it, and is held there).
- A plan table shows each date, its row count and what will happen (new / replaces existing / renumber).
- Tick **Replace days that already exist** and/or **Allow renaming every day file…** if needed, then **Ingest**.
  Days that cannot be saved are reported; the rest are saved.

### 2. Check what was saved

**Daily patients → Days** shows who is in hospital on the last stored day of the chosen period: patients present, first-time admissions,
readmissions, held / not-checked rows, and a table per patient (admitted on, age on that date, coverage, region,
facility, admission type, previous admissions, run date, status). **Download daily snapshot (CSV)** downloads
that table.

Row status:

- ✅ **Checked** — the latest pipeline run released this row.
- ⛔ **Held** — the row failed a check; the patient's last checked values are shown instead.
- ⏳ **Not checked yet** — the day was added or edited after the latest pipeline run (detected by content hash).

**Daily patients → View / edit a day** lets you open any stored day, change a value straight in its cell (the row is
changed in place, never copied), tick **delete** to remove a row, and save; before saving, **Changes to save** lists each
changed value (old → new) and each deleted or added row once. You can also archive the day. Archived days are listed under
**Archived days** and can be restored for 7 days, then they are deleted for good. Below the table is what changed on that day.

### 3. Run the gates

Go to **Gates & pipeline run** (under **Technical tools** for an Admin). The gates check **structure only**, and only for days already in the database:

| Gate | Blocking | Checks | Fix offered on the page |
|---|---|---|---|
| At least one day | yes | The database has ≥ 1 day | — (add a day) |
| Every calendar day has exactly one day of data | yes | Runs `tests/check_date.py`: each day has a valid `extract_date`, no two days share a date, no date between the first and last is missing | Enter the missing day; pick which duplicate to keep (others are archived); set `extract_date` on every row |
| Every day has the required columns | yes | Each day has all 8 [required columns](#input-format) | Editor with the missing columns added |
| Bronze patients meets the data contract | no (warning) | Runs `tests/check_columns.py` on the current `data/bronze/patients.csv` | — (re-checked during the run) |

Blank or invalid **values** are not gated, and neither is a row dated another day: the pipeline holds those rows and lets
the rest of the day through. The same goes for saving a day: a row with a possible patient ID mix-up, a date that isn't real
or an error in an uploaded CSV is pointed out, but only that row is held. What can't be saved at all is a file with a missing
column or no valid date, and a day that hasn't happened yet.
A patient whose row is held is still on that day's list: their stay stays open, and nobody is asked whether they were discharged.

### 4. Run the full pipeline

On **Gates & pipeline run**, click **▶ Run full pipeline** (disabled while a blocking gate fails). Steps, in order:

| # | Step | Script | Needs | Builds gold |
|---|---|---|---|---|
| 1 | Build bronze | `run_patient_tracking.py` | — | yes |
| 2 | Contract gate | `tests/check_columns.py` | 1 | yes |
| 3 | SCD1 / SCD2 | `engineering/scd/coverage_history.py` | — | no |
| 4 | Admission coverage | `engineering/scd/admission_coverage.py` | 1, 3 | no |
| 5 | Coverage summary | `engineering/scd/coverage_summary.py` | 3 | no |
| 6 | Medallion | `engineering/python/medallion_pipeline.py` | 1, 2 | yes |
| 7 | Leakage-safe features | `engineering/python/leakage_safe_features.py` | 6 | no |
| 8 | Join diagnostics | `engineering/join/relational_engineering.py` | 1 | no |
| 9 | CDC | `engineering/cdc/cdc_pipeline.py` | — | no |

- A step is skipped only if a step it needs failed or was skipped; everything else still runs.
- CDC is skipped until both `day1_patients.csv` and `day2_patients.csv` exist.
- When the run finishes, the app opens **Rows to review**.

**Full run or quick check.** Steps 1 and 3 read every row of every day. The quick check
(`engineering/quick_check.py`) does the same two steps for only the patients who need it, with the same rules, and keeps
everyone else's results from the run before:

- anyone with a new, edited or removed row, checked against all of their own rows (their later days can depend on it)
- when a day is added or taken out: everyone on it and on the days next to it. Who was there the day before is read from
  Redis, or from the database while Redis is down
- anyone with a decision made since: a coverage change, a confirmed readmission or an accepted row

The full run is the default. An Admin chooses what automatic runs use under **How automatic runs check the data** on
this page, and can switch back at any time; the app never switches by itself. **▶ Run full pipeline** always checks
everything. During a full run the quick check runs next to it on a copy of the last results, and the page lists what only
one of them found. If the quick check can't build on the last run (it failed, days were renumbered, the output files or
the rules changed, ...), a full run is done instead and the run says why. The gates and the core's own update still read
every day.

**Run status** (the *Last run* pill at the top right of every page, and on Rows to review and Summary):

| Status | Meaning | Gold |
|---|---|---|
| ✅ GREEN | Every row passed: nothing held, no issue at the medallion release gate, every step ran | Written and released to the database |
| ⚠️ YELLOW | Some rows were held (gold is released without them), **or** MEDIUM issues only, **or** a non-gold step failed | Written and released to the database |
| ⛔ RED | Medallion found at least one HIGH issue, **or** every row was held | No gold rows written; `data/gold/decision_ready_admissions.csv` keeps the last GREEN/YELLOW release; nothing released |
| ⛔ FAILED | A gold-building step (1, 2 or 6) did not succeed | Not rebuilt, not released |

Whether gold is released is decided by the **medallion release gate** alone (`data/gold/release_summary.json`), shown
separately. Rows held at intake (step 1) are already left out of bronze, so they make the run YELLOW but don't block gold.

### 5. Review held rows

Go to **Rows to review**. Each card is one daily row for one patient and shows:

- the rule (for example `sex_changed`, `duplicate_patient_id`, `invalid_region`, `re-added`),
- whether the row was **held** or only **released — check only**,
- a plain-language explanation and **To correct** instructions,
- the values in the held row,
- 🕒 when the issue was **first flagged** and how long it has been open (see [Flag tracking](#flag-tracking)).

Rules raised at intake (`incremental_load.py`):

| Rule | Severity | Effect |
|---|---|---|
| `missing_*` / `invalid_*` (birth_date, sex, region, coverage_type, extract_date, patient_id) | HIGH | Row held |
| `batch_date_mismatch` (row's `extract_date` is a real date but not the file's batch date) | HIGH | Row held |
| `duplicate_patient_id` | HIGH | Every copy held |
| `sex_changed`, `birth_date_changed` | HIGH | Row held |
| `possible_patient_id_mixup` (sex **and** birth date both differ) | HIGH | Row held |
| `coverage_reverted` (coverage changed one day and changed back the next) | HIGH | Row held |
| `malformed_row` (wrong number of fields) | HIGH | Row held |
| `missing_required_column` / `batch_rejected` | HIGH | Whole day held |
| `re-added` (back after missing exactly one day) | MEDIUM | Nothing held |
| `previous_row_quarantined` | MEDIUM | Nothing held |

A held row still counts as a day in hospital (it does not split a stay), but its values are never used. A stay in
which every row is held is listed under **Stays held whole** and is not in bronze or gold.

The tab also shows the medallion **review queue** (`data/gold/review_queue.csv`) and, under *Underlying records*,
the raw contents of `outputs/quarantine.csv`, `outputs/human_review.csv`, `data/silver/quarantine.csv` and
`data/gold/scd2_coverage_history_quarantine.csv`.

#### Possible duplicate patients

The rules above catch one patient ID used for two people. This check looks for the opposite: one person registered under
two IDs (`engineering/duplicate_patients.py`). Each patient in `core.patient_master` is compared with every patient
registered before them, and each matching detail adds points. A blank never matches.

| Detail | Points |
|---|---|
| Birth date | 50 |
| Sex | 20 |
| Region, city, insurance | 10 each |

| Score | Result |
|---|---|
| 85 or higher | High-priority potential duplicate |
| 60 to 84 | Possible duplicate |
| Below 60 | Unlikely duplicate |

- A pair can only reach 60 when the birth dates match: everything else adds up to 50. So a mistyped birth date hides
  a duplicate. Change `POINTS`, `HIGH` and `POSSIBLE` in that file after testing.
- **A score of 100 is not proof.** Two people can share all of these details, so nothing is merged, held or blocked.
- High-priority and possible pairs are listed at the bottom of **Rows to review**; *Show unlikely duplicates* there gives
  every other patient's closest match. The Receptionist or Admin records *Same person* or *Different
  people* and what they checked. *Different people* comes back only if the pair's score rises. *Same person* stays
  listed until the day files use one ID.
- While a new patient is being entered, the page shows which of the three levels they fall in.

### 6. Make corrections

1. On an issue card, turn on **Edit dayN_patients.csv**. The day opens in an editor; the affected patient's rows
   are marked in a read-only `⚠ needs fixing` column.
2. Fix the values and click **Save**. The previous version is kept in the day's history. A row with the wrong number of values
   is in the table too, with its missing values blank; one you leave alone is kept as it is and stays held.
3. The pipeline runs by itself. A corrected row goes through and leaves the list.

Putting back the coverage a patient has on record needs no insurance form. Undoing a *verified* change does.

For a `re-added` card, tick **✅ This is a real readmission … confirm and run the full pipeline again**. This
records the confirmation in the database (`confirmed_readmissions`) and reruns the pipeline (if the gates pass). That
patient/date is no longer flagged as `re-added`.

When the next run that re-checks every day no longer raises the issue, its flag is marked **resolved**, with the time
the correction (or confirmation) was saved and the time the run verified it. If an issue goes away without a
correction to that patient's rows, its flag stays unresolved as **needs review** until a person resolves it on
**Admin → Flags** (see [Flag tracking](#flag-tracking)).

You can also correct a day from **Daily patients → View / edit a day**, or replace it by uploading a new file for
the same date.

### 7. View results

- **Summary** — cards for the selected date: release status, gold admissions, patients, in hospital, average
  length of stay (and by admission type), coverage, admissions per admission type and patients per sex (as counts), admissions per
  facility, patients per region. Then the day's changes (see below).
  Choose **Latest pipeline run** (files on disk) or **Last released gold (DuckDB)** (`gold_*` tables).
- **Daily patients → View / edit a day** — under the day's table, what changed that day: patients with a change that day (admitted,
  readmitted, transferred, coverage / region changed, discharged, held row), then all of that day's rows.
- **Audit trail** — validation issues from the medallion and SCD audit trails, with the raw
  records underneath.

### 8. Technical tools

The Admin's **Technical tools** menu has: **Gates & pipeline run**, **Run logs & file changes** (result and duration of each step, with full logs; rows added /
removed / changed in tracked bronze, silver and gold files, plus changed summary values), **Flags & history** (open,
needs-review and resolved issues, see [Flag tracking](#flag-tracking), and run history), **Audit trail**, **Change report**,
**Ingest log & day history** (earlier versions of each day) and **Query the database** (see [limitations](#limitations)).

---

## Input format

Each daily file is a CSV with a header row and one row per patient in hospital that day.

**Required columns** (`DAY_COLUMNS` in `engineering/daily_inputs.py`):

| Column | Format / allowed values | Checked by the pipeline |
|---|---|---|
| `patient_id` | Text, e.g. `P001`. One row per patient per day | Blank → held; duplicate → all copies held |
| `birth_date` | `YYYY-MM-DD`, not after `extract_date` | Yes |
| `sex` | `M` or `F` | Yes |
| `region` | `Northeast`, `South`, `Midwest`, `West` | Yes |
| `coverage_type` | `Medicare`, `Medicaid`, `Commercial` | Yes |
| `facility_id` | An ID from `data/bronze/facilities.csv` (`F001`, `F002`, `F003`) | Not validated per row; used to build stays. Blank values can raise `MISSINGNESS_DRIFT` |
| `admission_type` | `Elective`, `Emergency`, `Urgent` | Not validated per row; used to build stays |
| `extract_date` | `YYYY-MM-DD`; the same date on every row of the file | Yes (`batch_date_mismatch` if it differs) |

**Optional column:** `run_date` (`YYYY-MM-DD`, when the row was entered). If left out, the app fills it in on save.
The pipeline does not read it.

**Optional column:** `city`, after `region`. The app offers a list of real cities (`engineering/cities.py`), but any text
is accepted, and blank never holds a row. It goes to `core.patient_master.city` (the last city entered) and is used to
find [possible duplicate patients](#possible-duplicate-patients). The cities in the sample data are made up. To add
them to files saved before this column existed (a city already there is kept):

```bash
uv run python 2_PROJECT/engineering/maintenance/add_city.py FILE.csv        # CSVs on disk, changed in place
uv run python 2_PROJECT/engineering/maintenance/add_city.py --database      # every stored day; then run the pipeline
```

Other notes:

- Files are read as UTF-8 (a byte-order mark is accepted).
- Blank lines are ignored. A row with a different number of fields from the header is a `malformed_row`.
- Extra columns are kept in the stored file text but not used.
- The drop-downs in the app's editors restrict values, but uploaded files are not restricted; invalid values are
  caught by the pipeline.

Synthetic example:

```csv
patient_id,birth_date,sex,region,city,coverage_type,facility_id,admission_type,extract_date
P004,1949-03-22,M,Midwest,Minneapolis,Medicare,F003,Emergency,2026-10-24
P006,1940-11-05,M,Midwest,Columbus,Medicare,F003,Elective,2026-10-24
```

Sample day files: `data/fixtures/day24_patients.csv` and `data/fixtures/day25_patients.csv`. The patients are made up.

---

## How data is stored

### The database: Postgres or DuckDB (`engineering/db.py`)

The database is the **only** source of daily inputs. The app, the gates and every pipeline script read days from it,
through `engineering/db.py`, on whichever backend `DB_BACKEND` names:

- **Postgres** (`DATABASE_URL`, default `postgresql://localhost:5432/de_project`): the app's tables below are in
  schema `app`, the core schema in `core`. The app and the pipeline steps can use it at the same time.
- **DuckDB** (`DUCKDB_PATH`, default `data/warehouse.duckdb`): the same tables in one file. After a migration the
  file is left as it was, so switching back gives the database as it was then.

`engineering/maintenance/migrate_to_postgres.py` copies every table from DuckDB to Postgres in one transaction, checks row
counts and checksums (each day's text, each form's PDF) before committing, and builds the core schema from the
copied days.

| Table | Contents |
|---|---|
| `day_files` | One row per current day: `file_name` (`dayN_patients.csv`), `day_number`, `batch_date`, `row_count`, `sha256`, `raw_csv` (exact text), `source`, `ingested_at` |
| `stored_rows` (view) | Every row of every current day, parsed (the 8 columns + `run_date`), for queries and the app: `core.daily_rows` and `held_rows` together |
| `held_rows` | The rows no released run has accepted, exactly as entered, with `status` (`unchecked`: saved since the last released run; `held`: waiting for a person; `copy`: the same as, or replaced by, an accepted row), `reason` and `held_since`. An accepted row moves to `core.daily_rows` |
| `archived_days` | Full old copies of a day, by `kind`: `archived` (taken out of the pipeline; can be restored for 7 days, then deleted) and `edited` (the version before a day was replaced or edited; kept for good) |
| `ingest_log` | Every add, replace, edit, renumber, archive, restore, migration, readmission confirmation and gold release |
| `confirmed_readmissions` | Patient/date pairs a person confirmed as real readmissions |
| `pipeline_runs` | One row per app pipeline run, with the full run record (steps, logs, status, review rows, changes; after 30 days only a summary), the number of days checked, and how many flags it found, opened, resolved and sent to review |
| `flags` | One row per patient issue ever flagged: patient, data date, rule, check (intake / scd), state (open / needs_review / resolved), first flagged, last seen, correction saved at, verified at, sent to review at, resolved at, how and by whom it was resolved, times reopened, review note. A step that happens again replaces its earlier time |
| `coverage_cases` | One row per coverage change sent for verification: `old_value`, `new_value`, `submitted_by`, `verified_by`, the newest time of each step, `times_sent_back` with the last reason, and `latest_pdf` (only the newest form is kept) |
| `app_settings` | Switches an admin sets, and `highest_patient_id`, so a patient ID is never given out twice |
| `gold_*` | Last released gold: `gold_decision_ready_admissions`, `gold_patients`, `gold_facilities`, `gold_admission_coverage`, `gold_scd2_coverage_history` (each with a `run_id` column). Written only for GREEN/YELLOW runs |

A database made before these tables were merged is brought up to date the first time the app opens it
(`engineering/storage_merge.py`). The old tables (`day_file_versions`, `flag_events`, `flag_syncs`,
`coverage_case_events`, `coverage_forms`) stay in it, unused, until they are dropped on purpose. The same goes for
`daily_patients` (replaced by `stored_rows`) and, on Postgres, `core.patients` and `core.daily_staging`, replaced by
`core.patient_master` and `held_rows`
(`db_init.prepare`: the rows are moved and the core is built again in one transaction, which undoes itself if any row
would be lost or altered). Back up the database before opening it with a newer version of the app.

To drop the old tables, back up, restore the backup once to see that it works, then:

```bash
uv run python 2_PROJECT/engineering/maintenance/drop_old_tables.py          # check only
uv run python 2_PROJECT/engineering/maintenance/drop_old_tables.py --drop   # check again, then drop them in one transaction
```

It drops nothing unless the new tables hold everything the old ones do. Versions of the app from before the redesign can't
use the database afterwards; going back to one means restoring the backup.

**How long things are kept** (`engineering/storage_limits.py`; done once a day, when a page is opened, and written to
`ingest_log`): an archived day is deleted 7 days after it was archived, unless a pending request asks to restore it. A run
report older than 30 days is shortened to when it ran, its result, each step's result, and the days it checked with their
fingerprints. The latest run and the latest released one are never shortened.

Each day is stored as its exact CSV text and parsed the same way a file would be, so scripts see a day exactly as
they would see the CSV. Day names follow the date: `dayN` is day 1's date + (N − 1) days.

In outputs such as `outputs/quarantine.csv`, a day is labelled `data/fixtures/dayN_patients.csv`. This is a label
only; the data comes from the database, not from a file at that path.

### The last 7 days in Redis (`engineering/recent_cache.py`)

The 7 most recent stored days are also kept in Redis, so the app reads them without a database query. The database
keeps every day, those 7 included, and stays the only authoritative copy.

- **Which days:** the last 7 calendar days when all of them have data. A date with no data is skipped and an older one
  takes its place, so there are always 7 (fewer only while fewer are stored). A saved day in which no row names a
  patient counts as no data. A day dated after today waits for its date.
- **Daily reset:** the first read on a new date replaces the whole set. To do it at a set time instead, run
  `uv run python 2_PROJECT/engineering/recent_cache.py` from cron.
- **Changes:** adding, editing, archiving or restoring a day clears the set first and rebuilds it afterwards. Changing
  rows directly in SQL doesn't: run the command above after that.
- **Who reads it:** the app's day views, when every date asked for is in Redis. A longer range comes from the database,
  and so does everything the pipeline, gates, approvals and core read. The one exception is the quick check, which reads
  here who was in hospital the day before a new day.
- **Redis off or down:** the app reads the database instead, and tries Redis again after 30 seconds.

Set `REDIS_URL` in `2_PROJECT/.env` (a hosted app sets it as a root-level secret). To run Redis locally,
[install it](https://redis.io/docs/latest/operate/oss_and_stack/install/) and start it.

### Uploaded inputs, fixture files and database records

- **Uploads and manual entries** go straight into the database. No CSV copy is written to disk.
- **CSV files in `data/fixtures/` are never read by the pipeline** and never block it. They only enter the
  database if you import them on purpose with `engineering/maintenance/migrate_daily_inputs.py`, or upload them in the app.
- `data/fixtures/baseline_admissions.csv` is different: it is a reference file read by `medallion_pipeline.py`
  for the facility-missingness drift check.
- `data/bronze/facilities.csv` is a static input. The pipeline reads it but never rewrites it.

### Importing old daily CSVs (optional)

From `2_PROJECT/`:

```bash
uv run python engineering/maintenance/migrate_daily_inputs.py --dry-run
uv run python engineering/maintenance/migrate_daily_inputs.py
uv run python engineering/maintenance/migrate_daily_inputs.py --keep day24_patients.csv=database
```

- It imports `data/fixtures/dayN_patients.csv` as current days and `data/app_archive/*_dayN_patients.csv` as
  archived days, keeping the file name as the day name.
- Each import is read back and compared byte for byte. Imported files are **moved** to
  `data/migration_backup_<timestamp>/`.
- A CSV that differs from the day already in the database is a **conflict** and is left in place until you pass
  `--keep NAME=file` (use the CSV; the database version goes to history) or `--keep NAME=database` (keep the
  database; the CSV goes to history).

### Files on disk

Each run rewrites `data/bronze/patients.csv`, `data/bronze/admissions.csv`, `data/silver/*`, `data/gold/*` and
`outputs/*`. These are working files. Released gold is also copied into the `gold_*` tables.

`data/gold/audit_trail.csv` is written by both `coverage_history.py` and `medallion_pipeline.py`; the last one wins. The app
keeps a copy of the SCD audit trail in the run record before medallion overwrites the file.

### Core schema (`db/`)

A relational schema for `facilities`, `patient_master`, `admissions` and the daily rows, in the same database as the
app's tables. The hospital rules are enforced in the database and in `engineering/core_rules.py`.

**The order data goes through:**

1. **Saved as submitted.** An upload, rows entered on the page, or an approved change is saved as the raw day.
   Nothing reaches the core yet.
2. **The pipeline checks it first.** It runs straight after the save. Rows it holds (invalid or blank values,
   duplicates, sex or birth-date changes, possible ID mix-ups, unverified coverage, wrong-day rows) go to
   **Rows to review**.
3. **A person reviews.** They either fix the day (the pipeline reruns and no longer holds the row), or, for a value
   that is valid but suspicious (`sex_changed`, `birth_date_changed`, `possible_patient_id_mixup`,
   `coverage_reverted`), an Admin accepts the row as it is with a note (`accepted_rows`). The pipeline then
   releases it, and its flag resolves as *accepted*.
4. **The core takes what a GREEN or YELLOW run let through** (`core_sync.after_run`, called by `pipeline.run()`).
   That means the days that run checked, without the rows it held. A RED or FAILED run leaves the core as it was.
5. **The core's own checks are the second gate.** Facilities, allowed values, admissions, transfers and patient
   details are checked again, and anything held there is listed on Rows to review under *Caught by the core
   database*. Accepted rows never hold bad data: *Technical tools → Ingest → Core integrity* checks the core tables.

The core is rebuilt from the released rows after each released run. Review decisions, discharge answers and the
facilities list are kept and re-applied. The rows it has accepted go back to `held_rows` first, and afterwards the stored
rows are compared with the ones from before: if any is missing or different, the rebuild is undone. Before Save, **Checks before saving** shows what the checks would hold
in the file. It keeps nothing.

On **Daily patients → Add a day**, the *Core database* panel shows:

- Patients now per facility.
- **Download prefilled CSV** for the next day, with `admission_id` filled in. Upload it back as it is: the app's
  day file leaves `admission_id` out (its columns are fixed), and the core database uses it.
- The **Were these patients discharged?** pop-up for patients still admitted but missing from the latest day.
- Rows to review, with Accept / Reject. For a duplicate in one file, you pick which copy to use.
- **Build the core database** (Admin, first time). It loads the facilities from `data/bronze/facilities.csv`,
  then replays every stored day in order through the same rules as an upload. Patients who stop appearing are
  discharged on the last day they were seen; only the latest day's missing patients are left for the pop-up.
  Coverage changes already verified in the app are then accepted. **Rebuild from the stored days** does the
  same from scratch (use it after days were edited, archived or restored); review decisions are lost.

On DuckDB the core tables are in the app's own `data/warehouse.duckdb`.

| File | Contents |
|---|---|
| `db/postgres_schema.sql` | Tables and constraints, plus the Postgres-only ones: one open admission per patient, no overlapping stays (`EXCLUDE`), and roles `app_admin` / `app_staff` (only the admin changes facilities) |
| `db/duckdb_schema.sql` | The same tables and columns for DuckDB |
| `db/views.sql` | `facility_census`, `facility_daily_census`, `pending_discharges`, `daily_prefill`, `open_reviews` |
| `db/staging.sql` | The temporary table and views an upload is compared in; nothing in it is kept |
| `db/ingest_day.sql` | The upload rules, step by step (see the header of the file) |
| `db/invariants.sql` | Checks run before every upload commits. On DuckDB they stand in for the Postgres-only constraints |

**The master patient table** (`core.patient_master`, `engineering/patient_master.py`) has one row per patient: the trusted
details (birth date, sex, region, city, current coverage), and what follows from the other tables: coverage periods, where the
patient is now, first, last and total admissions, days in hospital, last day seen, open flags and the state of the latest
coverage case. It is worked out again whenever one of those changes. `updated_at` is when the patient last changed.
*Ask the data* uses only the trusted details, since the totals cover all dates and not the period chosen on the page.

**Switching backend.** Copy `.env.example` to `.env` and set `DB_BACKEND=duckdb` or `DB_BACKEND=postgres`. An
environment variable of the same name overrides the file. `engineering/db.py` gives both backends the same calls.

**Local Postgres setup** (once). [Install Postgres](https://www.postgresql.org/download/) 17 or newer and start it. If
`createdb` isn't found, add the `bin` folder of your Postgres installation to your `PATH`. If your server needs a user name and
password, put them in `DATABASE_URL` in `2_PROJECT/.env`.

```bash
createdb de_project          # the app's database
createdb de_project_test     # one the tests may wipe
uv run python 2_PROJECT/engineering/db_init.py --backend postgres --seed   # tables + views, then replay every stored day
```

If you already have days in DuckDB, copy them instead:

```bash
uv run python 2_PROJECT/engineering/maintenance/migrate_to_postgres.py --dry-run   # what would be copied
uv run python 2_PROJECT/engineering/maintenance/migrate_to_postgres.py             # copy, check, build the core
```

**Rules for a daily upload** (`core_rules.ingest_day`, one transaction):

- **Unknown facility.** A `facility_id` that isn't in `facilities` is an error in the daily csv. The row is held
  for review and the rest of the file loads.
- **New patient.** Added to `patient_master`, and an admission is opened.
- **Transfer.** P004 in F001 on day 1 and in F002 on day 2: the F001 admission closes on day 1 and a new F002
  admission opens on day 2, so F001's count drops by 1 and F002's rises by 1.
- **Duplicates.** The same patient twice in a file, or a day uploaded again with different values. Identical
  copies change nothing. When 1 field differs, it's treated as a likely entry error (`entry_error`). When 2 or
  more differ, a person decides (`human_review`). Either way the stored row is kept.
- **Same day uploaded again.** The same file changes nothing. A re-upload with an extra patient (for example,
  the admin's day 1 after the receptionist's) is checked against `admissions`, and only patients not already
  admitted on that day are added.
- **Changed patient details.** If a known patient's details differ from `patient_master` on a later day, the row still
  loads, but `patient_master` is only updated when a reviewer accepts the change.
- **Missing patient.** Nobody is discharged automatically. A patient missing from the latest day appears in
  `pending_discharges` for the app to ask about. `confirm_discharge` closes the admission on the last day seen.
  `decline_discharge` keeps it open and logs a `missing_from_day` review.
- **Coded values.** `sex` must be M/F, `region` one of Northeast, South, Midwest, West, `coverage_type` one of
  Medicare, Medicaid, Commercial, and `admission_type` one of Elective, Emergency, Urgent. These are the same
  lists the pipeline and the app use. A row with any other value is an `invalid_row` review, and the tables
  refuse such values too.
- **Accepting a review applies it.** The held row becomes that day's row. If its facility changed, the
  admission is corrected (on its first day) or split into a transfer (later in the stay). For a
  patient-details review, the reviewed fields take the patient's latest day's values. An accept that later
  days contradict is refused and nothing changes. A row that couldn't be read can only be rejected and
  re-uploaded fixed. Verifying a coverage change on Insurance changes accepts the matching review.
- **Admission numbers.** An admission gets the number the released run's files gave that patient's stay, whatever order
  the day's rows are in, so `A012` is the same patient in the files and in `core.admissions`. A stay the files don't have
  gets a number neither side has used.
- **Prefill.** `daily_prefill` is the next day's file: one row per open admission with its `admission_id` filled
  in. Anyone discharged has no open admission, so they drop out.

Tests: `uv run pytest 2_PROJECT/tests/test_core_schema.py` runs every rule on both backends. The Postgres tests
are skipped if `de_project_test` can't be reached.

---

## How patient events are detected

### Stays (admissions) — `run_patient_tracking.py`

- A **stay** is a run of consecutive days on which the patient appears.
- Within a run, a **new stay** starts on a day where a released row shows a different `facility_id` or
  `admission_type`.
- `admit_date` = first day of the stay. `discharge_date` = **last day the patient was present**.
  `length_of_stay` = `discharge_date − admit_date` in days.
- A patient still in the latest day has a blank `discharge_date` and `length_of_stay`.
- `admission_id`s follow admit order (`A001`, `A002`, …), so adding a later day does not renumber earlier admissions. The exception is a stay
  whose rows were all held until then: once released it is listed from its real start, and the admissions after it move up.
  After `A999` comes `A1000`. Lists and checks go by the number: sorted as text, `A1000` would come before `A101`.

Synthetic example: present on Oct 3, 4, 5 and 6, absent on Oct 7 → `admit_date 2026-10-03`,
`discharge_date 2026-10-06`, `length_of_stay 3`.

### Events shown in the app — `app/events.py`, `app/snapshot.py`

| Event | Rule |
|---|---|
| Admitted | The patient's first stay |
| Readmitted | A new stay with at least one day out of hospital since the previous stay's last day |
| Transferred | A new stay that starts the day after the previous one ends (new facility or admission type, no gap) |
| Discharged | A stay with a `discharge_date`. Dated the last day in hospital, but shown under *What changed* on the **next** stored day (the first day the patient is missing) |
| Coverage changed / Region changed | The value differs from the patient's previous **released** daily row |

On **Daily patients → Days**, "First-time admissions" and "Readmissions" count stays that **start on the selected
date**, using only days up to that date.

### Readmission flag at intake

`incremental_load.py` flags `re-added` (MEDIUM, nothing held) when a patient is missing from exactly one day and
then returns, because that can mean either a real readmission or a missing row. A person can confirm it as real in
the app (see [Make corrections](#6-make-corrections)).

### Coverage

- `coverage_reverted`: coverage A → B on one day and back to A on the next day. The row is held.
- `coverage_history.py` builds SCD2 history (`data/gold/scd2_coverage_history.csv`): a new version starts on the day
  coverage changes. A patient whose coverage changed **more than once** is quarantined
  (`coverage_changed_multiple_times`) and has no SCD history.
- `admission_coverage.py` adds coverage at admit / discharge, `changed_during_stay`, current coverage and full
  history to each admission (`data/gold/admission_coverage.csv`). Patients without SCD history show `MISSING`.
- `coverage_summary.py` writes patients per current coverage type and who changed (`outputs/coverage_summary.json`).
  The Summary page's Coverage card uses its `patients_who_changed_coverage` value.

---

## What the dates mean

| Date | Meaning |
|---|---|
| `extract_date` (data / snapshot date) | The day the row **describes**: the patient was in hospital on that day. The day's **batch date** is the most common valid `extract_date` in the file. |
| `run_date` (entry date) | When the row was **entered**. Set automatically on save: a row already in that day (same `patient_id` and `extract_date`) keeps its `run_date`; a new row gets today's date (or its `extract_date` if that is later than today). Imported or restored days without `run_date` use the `extract_date`. Not used by the pipeline. |
| `admit_date` | First day of a stay. |
| `discharge_date` | **Last day in hospital** (not the first day absent). |
| `ingested_at` | When a day was saved in the database (in `day_files`). |
| Run `started_at` / `finished_at` | When an app pipeline run started / finished (`pipeline_runs`). |

### Late entries

A **late entry** is a row whose `run_date` is after its `extract_date`, for example a row for 2026-10-24 typed in on
2026-10-25 (synthetic example). It is always shown on its own `extract_date`. Its `run_date` (when it was entered)
is shown in the Days table and the day's data table.

### The time period

- One bar at the top of every page picks the dates for the whole app: **Today**, **Last 7 days**, **This month**,
  **All dates** (the default) or **Pick dates** (a calendar: click a start date, then an end date).
- The choice stays on every page until you change it. Signing out or reloading the browser page resets it.
- Today and This month are calendar dates ending today, even when today's roster isn't stored yet.
- Last 7 days is the last 7 days that **have patients**, the same ones Redis holds. It starts further back when some dates
  have none, and ends today, so runs and requests made since are included.
- Summary and Home count admissions that **started** in the period; average stay uses stays that **ended** in it.
  "In hospital", coverage and region are as of the period's last stored day, where a stay counts as discharged only if
  its `discharge_date` is **before** that day.
- Ask the data counts admissions that started in the period, and patients who had one.
- Other pages filter by the date in the line under the bar (the date of the change, the date asked, when a run started).
- Never hidden: Home tasks, requests and forms waiting for a decision, and flags without a date. Rows to review says how
  many issues are outside the period.
- Not filtered: Gates & pipeline run (always every stored day), core integrity checks, your own SQL on Query the
  database, and the release status (always the latest run's).

---

## Review and audit features

What exists today:

- **Rows to review**: one card per patient issue, with explanation, correction steps and an inline editor.
- **Readmission confirmation** for `re-added` flags (stored in `confirmed_readmissions`).
- **Version history** of every day (`archived_days`, kind `edited`, shown under Admin → Day history).
- **Archive / restore** of days (nothing is deleted).
- **Ingest log** of every data change and release.
- **Run history** with each run's full record, step logs and file-level changes.
- **Medallion and SCD audit trails**, shown on the Audit trail page.
- **Flag tracking**: when each issue was flagged, how long it has been open, and how and when it was resolved (below).

### Flag tracking

Every patient issue a pipeline run raises is saved in the database (`flags`, and the counts of each run in `pipeline_runs`). These are the
same issues shown as cards on **Rows to review**. Flags survive app restarts and pipeline reruns. Code:
`app/flags.py`, called at the end of every app pipeline run.

**What is tracked**

| Check | Issues | Data date of the flag |
|---|---|---|
| Intake (`incremental_load.py`) | Every held row and human-review flag (see the [rules](#5-review-held-rows)) | The row's `extract_date` |
| Coverage history (`coverage_history.py`) | `coverage_changed_multiple_times`: a patient's coverage changed more than once across the days | `all days` |

Intake only catches a coverage flip that is reversed the next day (`coverage_reverted`). A patient whose coverage
changes more than once over a longer span, e.g. Medicare → Medicaid on 10-19 and → Commercial on 10-21, is caught
only by `coverage_history.py`. It keeps all of that patient's rows out of the coverage history (their admission coverage
shows `MISSING`). Before this version, that issue appeared only in the raw *SCD quarantine* table, with no card and
no flag. It now has its own card (*⛔ Kept out of coverage history*) and is tracked like any other flag. The other
SCD quarantine reasons are the same per-day checks intake runs, so they are already tracked through intake.

**One flag per issue.** A flag is identified by **patient + data date + rule**, for example
`P1 | 2026-10-19 | sex_changed`. When a later run detects the same issue again, the existing flag's *last seen*
time is updated. No second flag is created, and *first flagged* is not reset. A sex value that stays wrong on
several days raises one flag per day, because each day's row is held separately.

**States**

| State | Meaning |
|---|---|
| Open | Still raised by the latest run that re-checked it |
| Needs review | No longer raised, but nothing shows it was fixed. Still unresolved: it stays visible and keeps counting *open for* until a person resolves it |
| Resolved | Fixed with evidence (verified by a run), or resolved by a person after review |

**When a flag is checked.** A run can only change a flag's state if it re-ran that flag's check over every stored
day:

- **Intake** flags need **Build bronze** to succeed.
- **Coverage-history** flags need **SCD1 / SCD2** to succeed.

A failed or incomplete run can add new flags or refresh *last seen*, but never resolves a flag or moves it to
*needs review*. Its empty review lists are not taken as "fixed". Rows to review then lists those flags under
*"open flag(s) from earlier runs were not re-checked by this run"*, and `pipeline_runs.checks_rerun` records which checks
the run re-ran.

**When an issue is resolved automatically.** A run that re-checked the flag no longer raises it, **and** there is
evidence of a human action:

| Evidence | Resolution |
|---|---|
| The `re-added` patient/date was confirmed as a real readmission on its card | Readmission confirmed |
| This patient's rows changed in a saved version of the flagged day, or of an earlier day it is compared with (any day for a coverage-history flag). Adding a missing earlier day that contains the patient counts too. For a whole-day issue (`batch_rejected`), the day's content changed | Correction verified, listing each changed day and when it was saved |

Edits to other patients' rows, and days added after the flagged date, are **not** evidence.

**When it needs review instead.** Without that evidence the flag is **not** resolved. It moves to *needs review*,
with a note explaining why:

- The flagged day was archived or re-dated, so the issue could not be re-checked.
- The issue simply stopped being raised, with no saved change to that patient's rows and no confirmation.

A later edit does not auto-resolve a *needs review* flag, because the issue had already gone before it. If the
issue is raised again, the flag goes back to *open*.

**Resolving by review.** On **Admin → Flags → Needs review**, pick the flag, write what you checked (required), and
click **Mark resolved**. The flag becomes *Resolved by review* with the time you resolved it, your
name and the note, and an entry in the ingest log. Only *needs review* flags can be resolved by hand; an open flag is
still raised by the data, so it has to be corrected (or, for `re-added`, confirmed).

**Timestamps.** All come from the database. None are typed in or estimated:

| Field | Value |
|---|---|
| First flagged | Start time of the first run that raised the issue |
| Last seen | Start time of the latest run that raised it |
| Correction saved at | When the saved version holding the correction was saved: for each changed day, the **first** save after the flag was last seen in which this patient's rows already had their corrected values; the latest of those if several days changed. For a confirmed readmission, the confirmation time. Later saves that didn't touch the patient don't move it. This is when the correction was saved, not necessarily when someone started working on it |
| Resolution verified at | Start time of the run that re-checked every day and found the issue gone. Blank for a flag resolved by review |
| Resolved at | The verifying run, or the time a person marked the flag resolved |

**Open for X hours** counts hours from when the flag was opened to now, or to *resolved at* once it is resolved,
rounded to the nearest hour with half an hour rounding up: under 30 minutes shows *0 hours*, 30 minutes to 1 h 29 min
*1 hour*, 1 h 30 min *2 hours*. Example: flagged 2026-10-19 23:00, verified gone 2026-10-25 01:00 → *122 hours*. No
deadline or "overdue" state is defined.

**Reopened flags.** If a resolved issue is raised again, the same flag is reopened. *First flagged* stays as it
was, *open for* restarts from the reopening, `times_reopened` goes up by one, and the earlier resolution is replaced.

**Where to see it:**

- **Rows to review**: each card shows *🕒 First flagged … · open for X hours*. Flags waiting for
  review, and flags a failed run didn't re-check, are listed below the cards.
- **Admin → Flags**:
  - counts for open, needs review and resolved, with a patient filter;
  - **Open issues** (patient, data date, issue, what it means, row held, first flagged, open for, last seen);
  - **Needs review** (… open for, why), with the *Mark resolved* form;
  - **Resolved issues** (… how, correction saved at, resolution verified at, resolved at, open for, details);
  - the full flag history.

**Starting point and earlier flags.** Tracking starts with the first pipeline run after flag tracking was added.
Flags are **not** rebuilt from earlier runs in `pipeline_runs`. Those runs include data from before the dates were
moved and can't reliably say why an issue went away; they are left unchanged. A database with flags from the first
version of this feature is upgraded once when the app opens it, and no rows or events are deleted:

- `fixed_at` becomes *correction saved at*;
- flags that version resolved from a correction or a confirmation keep their resolution, with *verified at* set to
  their resolve time;
- flags it resolved without evidence (day archived or re-dated, "other days changed", or no change found) go back to
  *needs review*, with an event saying why.

The database in this repository had no flags yet when this was added.

### Limitations

- **Shared demo accounts.** Each role has one account, so records of who did something name the role, not a person.
- **No approve / dismiss for open flags.** An issue the data still raises can only be resolved by correcting the
  data or, for `re-added`, confirming the readmission. A person can mark a flag resolved only once it is in *needs
  review*. In particular, a patient whose coverage really did change more than once stays flagged
  (`coverage_changed_multiple_times`): there is no way to accept it as correct. The medallion review queue's
  `human_decision` column is always `PENDING`; nothing in the app sets it.
- **Not tracked as flags:** batch-level medallion issues (review queue, e.g. `MISSINGNESS_DRIFT`), and the SCD
  `patient_not_in_every_day` note (normal between stays).
- **Flags only change when the app runs the pipeline.** Running scripts from the command line doesn't update them. A
  correction shows as resolved only after the next run that re-checks every day.
- **"Correction saved at" is the save of the corrected values, not the moment of fixing.** If the patient's rows
  were edited several times, it is the first save that already had the final values. A correction made by
  deleting the patient's rows from an earlier day is not counted as evidence, so that flag goes to *needs review*.
- **Evidence shows the patient's data changed, not that the change was right.** A run then verifies the issue is gone.
- **A wrong or duplicate day must be fixed before a flag can be re-checked.** While the date gate fails, Build bronze
  fails and intake flags stay as they are.
- **A readmission confirmation cannot be undone in the app.** `daily_inputs.confirm_readmission(..., confirmed=False)`
  exists in code but no page calls it.
- **Day history shows metadata only** (file, date, hash, source, times). The earlier text is stored in
  `archived_days.raw_csv` (kind `edited`) and can be read through Admin → Query DuckDB.
- **Query DuckDB** runs your SQL inside a transaction that is always rolled back, so changes are not kept. It is
  intended for `SELECT` queries.
- **Rows to review reflects the latest app run only.** Running scripts from the command line updates the files on
  disk, but does not add a row to `pipeline_runs`.
- Held rows and review flags come from the **latest** run. Days added or edited afterwards show as ⏳ Not checked yet
  until you run the pipeline again.

---

## Checks and tests

**Pytest**, from the repo root:

```bash
uv run pytest 2_PROJECT/tests
```

Most tests run twice, on a temporary DuckDB and on the Postgres test database (`de_project_test`, which they wipe). They
never open the app's own database, and need no Groq key and no internet: `test_qroq.py` and `test_ask_groq.py` answer in Groq's
place. Run them in one process at a time, since the Postgres ones share that database.

15 are skipped on purpose, because they check something only one of the two databases has:

| Skipped | Where | Why |
|---|---|---|
| 12 on DuckDB | `test_read_only.py` (10 + 1), `test_period.py` (1) | They try Postgres-only SQL, or errors only Postgres gives |
| 1 on DuckDB | `test_stored_rows.py` | Saving a day is one transaction on Postgres only |
| 2 on Postgres | `test_flags.py`, `test_ui_redesign.py` | They open database files from old versions, which were always DuckDB |

If `de_project_test` can't be reached, every Postgres test is skipped too, so more than 15 skipped means Postgres was not
tested.

The checks below are plain scripts that exit with status `1` on failure. Run them from `2_PROJECT/`:

```bash
cd 2_PROJECT
uv run python tests/check_date.py      # every calendar day has exactly one day of data
uv run python tests/check_columns.py   # data/bronze/patients.csv has the contract's required columns
```

`run_patient_tracking.py` also checks its own output after every build and prints `CHECK FAILED: …` for any failure
(then exits with 1):

- day files are in date order;
- bronze patients meets the data contract;
- one bronze patient row per patient with a released row, using their latest released values (no held row used);
- every released day belongs to exactly one admission, and admissions cover no absent days;
- only patients in the latest day have no `discharge_date`;
- `length_of_stay = discharge_date − admit_date`;
- `admission_id` is unique and follows admit order (by number, so `A1000` comes after `A999`);
- rebuilding from only the first 2 / 14 / N−1 days gives the same finished admissions (numbers may move up only for a stay that was still held whole then).

The app's **Gates & pipeline run** page runs `check_date.py` and `check_columns.py` for you.

---

## Running the pipeline from the command line

Every script finds its files from its own location. The documented convention is to run them from `2_PROJECT/`:

```bash
cd 2_PROJECT
uv run python run_patient_tracking.py                       # step 1: build bronze
uv run python tests/check_columns.py                        # step 2
uv run python engineering/scd/coverage_history.py           # step 3
uv run python engineering/scd/admission_coverage.py         # step 4
uv run python engineering/scd/coverage_summary.py           # step 5
uv run python engineering/python/medallion_pipeline.py      # step 6
uv run python engineering/python/leakage_safe_features.py   # step 7
uv run python engineering/join/relational_engineering.py    # step 8
uv run python engineering/cdc/cdc_pipeline.py               # step 9 (needs day1 and day2)
```

Run them in this order; later steps read earlier steps' files. Command-line runs do **not** record a pipeline run
or release gold to the database; only the app's **Run full pipeline** does that.

`run_patient_tracking.py` refuses to build if `tests/check_date.py` fails. It runs `incremental_load.py` first, writes
`data/bronze/patients.csv`, `data/bronze/admissions.csv` and `outputs/patient_tracking_summary.json`, and prints the
days that were not GREEN plus a summary (held rows, held stays, human review items, bronze counts).

### Optional scripts

These are not part of the app workflow.

| Command (from `2_PROJECT/`) | What it does |
|---|---|
| `uv run python engineering/incremental/incremental_load.py --folder data/fixtures` | Incremental load over a folder of `dayN_patients.csv` files instead of the stored days |
| `uv run python engineering/incremental/incremental_load.py --previous <file> --incoming <file>` | Compare one pair of days |
| `uv run python engineering/sql/run_sql_file.py [file.sql]` | Runs a `.sql` file against `data/bronze/*.csv` in an in-memory DuckDB (default: `engineering/sql/temporal_labels.sql`). Needs a pipeline run first |

> `incremental_load.py --folder` rewrites `outputs/quarantine.csv`, `outputs/human_review.csv`,
> `outputs/patient_change_history.csv` and the other intake outputs. Run the full pipeline again afterwards to
> restore them from the database.

---

## Troubleshooting

**"Run full pipeline" is disabled.**
A blocking gate failed. Open the failed gate on **Gates & pipeline run**; it explains why and has a fix form (enter the
missing day, keep one of two duplicates, set `extract_date`, add missing columns).

**An upload says "No valid extract_date in this file".**
The file has no `extract_date` column or no `YYYY-MM-DD` value in it. Add the column and upload again.

**Saving says "the rows are dated X, not Y; nothing was saved".**
The rows' most common `extract_date` differs from the date being saved. Fix the dates in the file.

**Saving says "DATE hasn't happened yet".**
Pick the right date. A day after today would stop every day's release, because its new patients are admitted in the future.

**Saving says "dayN_patients.csv already exists but does not hold DATE".**
A stored day has the wrong `extract_date`, so its name and date no longer match. Fix that day's `extract_date`
(Gates & pipeline run → dates gate, or View / edit a day).

**A day is completely missing from bronze, or every row of it is held.**
It is missing a required column, or no row has the same number of fields as the header (`batch_rejected`). Check
*Rows to review* and the *Every day has the required columns* gate.

**The status is RED.**
Medallion found a HIGH issue (see the review queue and Audit trail). No gold rows were written; the Summary shows
the last GREEN/YELLOW release. Fix the source day and run again.

**The status is FAILED.**
A gold-building step failed. See **Admin → Pipeline steps → Detailed logs**; lines containing `CHECK FAILED` or
`MISSING` are highlighted.

**`migrate_daily_inputs.py` reports `conflict`.**
The CSV in `data/fixtures/` differs from the day already in the database. For example, a day saved through the app
gains a `run_date` column, so the original CSV no longer matches it byte for byte. Nothing is chosen for you:
pass `--keep NAME=database` or `--keep NAME=file`. You can also leave the CSV where it is: CSVs in
`data/fixtures/` never block the gates or the pipeline.

**The page shows old data or misses a new day.**
Check the **Date** in the sidebar. If you picked a date earlier, it stays fixed; click **Go to the latest day**.
On Summary, check whether **Latest pipeline run** or **Last released gold (DuckDB)** is selected.

**Rows show "⏳ Not checked yet".**
The day was added or edited after the latest run. Click **Run the checks** in the note at the top of the page.

**A script says `data/warehouse.duckdb not found: no daily inputs yet`.**
There is no database yet (for example, a fresh clone). Add days in the app, or import CSVs with
`engineering/maintenance/migrate_daily_inputs.py`.

**A command-line script fails with a DuckDB lock error while the app is open.**
Scripts open the database read-only and retry for about five seconds while another process writes. If it still
fails, wait for the app to finish saving or running, then try again. (Whether this happens in practice depends on
timing; it was not reproduced while writing this guide.)
