# 2_PROJECT — Slices 1, 2 and 3 merged

One project with everything from slice 1, slice 2 and slice 3.
Run every script from inside `2_PROJECT/`.

**Start here:** the daily files in `data/fixtures/` (`day1_patients.csv`, `day2_patients.csv`, …) are the source.
Each lists the patients in hospital that day. Add the next day's file, then run

    python run_patient_tracking.py

It rebuilds `data/bronze/patients.csv` and `data/bronze/admissions.csv` from every day file present
(day 1 and 2 → data up to day 2; days 1–14 → up to day 14). It first runs `incremental_load.py`, and any row
that script holds (sex / birth_date changed, duplicates, bad values, coverage flips …) is kept out of bronze.
Run the other pipelines below yourself afterwards.

## Pipelines

| Script | From | Reads | Writes |
|---|---|---|---|
| `engineering/python/medallion_pipeline.py` (or `run_business_de_demo.py`) | slice 3 / 1 | `data/bronze/*.csv`, `data/fixtures/baseline_admissions.csv` | `data/silver/*`, `data/gold/*`, `outputs/demo_result.json` |
| `engineering/python/leakage_safe_features.py` | slice 3 | `data/silver/admissions.csv` (run medallion first) | `data/gold/leakage_safe_features.csv` |
| `engineering/cdc/cdc_pipeline.py` | slice 3 | `data/fixtures/day1_patients.csv`, `day2_patients.csv` | `data/silver/cdc_changes.csv`, `outputs/cdc_summary.json` |
| `engineering/incremental/incremental_load.py` | slice 2 | `data/fixtures/dayN_patients.csv` | `outputs/` (change history, quarantine, human review, result) |
| `engineering/scd/scd_demo.py` | slice 2 | `data/fixtures/dayN_patients.csv` | `data/gold/scd1_*`, `scd2_*`, **`data/gold/audit_trail.csv`** |
| `engineering/scd/admission_coverage.py` | new | `data/bronze/admissions.csv`, `data/gold/scd2_coverage_history.csv` (run `run_patient_tracking.py` and `scd_demo.py` first) | `data/gold/admission_coverage.csv` — coverage at admit / discharge, changed during stay, current coverage, whether the patient ever changed coverage, full history |
| `engineering/scd/coverage_summary.py` | new | `data/gold/scd2_coverage_history.csv` (run `scd_demo.py` first) | `outputs/coverage_summary.json` — patients per current coverage type, number who changed coverage and from/to |
| `engineering/join/relational_engineering.py` | slice 2 | `data/bronze/*.csv` | `outputs/relational_engineering.json` |
| `engineering/sql/sql.py [file.sql]` | slice 3 | `data/bronze/*.csv` | prints query results |
| `load_csv_to_mysql.py` | slice 1 | `data/bronze/*.csv` | MySQL `de_practice` database |
| `run_patient_tracking.py` | new | `data/fixtures/dayN_patients.csv` | `data/bronze/patients.csv`, `admissions.csv`, `outputs/patient_tracking_summary.json`, plus everything `incremental_load.py` writes to `outputs/` |

`scd_demo.py` and `medallion_pipeline.py` both write `data/gold/audit_trail.csv`; whichever runs last wins.
Run the medallion pipeline after `scd_demo.py` if you need its audit trail.

## Building the bronze files

`python run_patient_tracking.py`

1. Runs `engineering/incremental/incremental_load.py` (unchanged) on every `dayN_patients.csv` in `data/fixtures/`.
   It writes its usual files: `outputs/quarantine.csv` (held rows), `human_review.csv`, `patient_change_history.csv`,
   `decision_ready_admissions.csv`, `incremental_result.json`.
2. Writes the bronze files from the rows incremental did **not** hold:
   - `patients.csv` — one row per patient, with the values from the latest day their row was released
     (`source_run_id` = `RUN_D<that day>`).
   - `admissions.csv` — one row per stay: consecutive days a patient appears at the same facility with the
     same admission type. A held row still counts as a day in hospital (the stay isn't split) but its values
     are never used; a stay with no released row is held whole. A patient still in the latest file has no
     `discharge_date` / `length_of_stay` yet. IDs follow admit order, so adding a day never renumbers earlier admissions.
   `data/bronze/facilities.csv` is not touched.
3. Prints incremental's JSON for every day that isn't GREEN, a `MISSING DAYS` line if a dayN file or a date is
   skipped (this makes the release at least YELLOW), then a summary: overall release status, missing days, held rows
   (file, patient, reason), held stays, human review items, decision-ready row count and bronze counts.
   The same JSON is saved to `outputs/patient_tracking_summary.json`.
4. Checks the bronze files against the day files: day files in date order, no held row used, every released
   day in exactly one admission, length_of_stay, and that rebuilding from only the first 2 / 14 / N-1 days
   gives the same finished admissions. Checks print nothing unless one fails; then the script exits with 1.

## Test files

`test_files/slice1`, `slice2`, `slice3` keep each slice's test files under their original names.
Copy one over the matching file in `data/bronze/` or `data/fixtures/` to try it, then copy the original back
(`run_patient_tracking.py` rebuilds bronze patients/admissions from the day files on every run).
The date-order check in `run_patient_tracking.py` catches `slice3/day15_patients_WRONG_DATE.csv`.
`data/fixtures` holds the January day 1–31 files; `slice3/january_daily_files` is a full copy to reset from,.
`slice2/fixtures/` has slice 2's day 1–4 files; `slice3/cdc_day1_patients.csv` / `cdc_day2_patients.csv` are
slice 3's original CDC fixtures.

Mentor / student cards from slices 2 and 3 are in `docs/`.
