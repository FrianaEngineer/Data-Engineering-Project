# Slice 7 — input validation + double-upload tests

Each bad-data day keeps day 46's three clean rows (P004, P001, P017) and adds rows that break exactly one rule.
Expected result: the bad rows are rejected; the clean rows still go through.

| File | Tests | Bad rows |
|---|---|---|
| day44_patients.csv | Re-upload of a day already loaded (slice6 day 44) with one new patient | P018 is new; the other 3 rows match the original day 44 exactly |
| day47_patients.csv | birth_date must be `YYYY-MM-DD` and before today | P019 future (2027-01-15), P020 today (2026-11-22), P021 `03/22/1985`, P022 `1985/03/22`, P023 `22-03-1985`, P024 impossible `1985-02-30` |
| day48_patients.csv | sex must be `M` or `F` | P025 `X`, P026 `Male`, P027 lowercase `m`, P028 `U`, P029 blank |
| day49_patients.csv | coverage_type must be Medicare / Medicaid / Commercial | P030 `Medicair`, P031 `Private`, P032 lowercase `medicare`, P033 `Uninsured`, P034 blank |
| day50_patients.csv | patient_id must start with `P` | `035`, `X036`, lowercase `p037`, `A038`, `F039` |
| day51_patients.csv | facility_id must start with `F` | P040 `003`, P041 `G002`, P042 lowercase `f001`, P043 `P001` |
| day52_patients.csv | admission_id is system-assigned; users can't supply it | Has an `admission_id` column: P004 `A999`, P001 `A123`, P044 `A001`, P045 `ADM-77` (P017 left blank) |

## Readmissions (days 53–57)

Patient **P046** is admitted three separate times. Days 53–57 contain only valid rows: the same 3 clean patients plus P046.
P046 keeps the same identity throughout. Each stay is at a different facility, so the three admissions are easy to tell apart.

| File | P046 | Expected |
|---|---|---|
| day53_patients.csv | present at F001 (Emergency) | admission #1 opens |
| day54_patients.csv | missing | discharge prompt for #1 → confirm (discharged 2026-11-22) |
| day55_patients.csv | present at F002 (Urgent) | admission #2 opens (a readmission, not a transfer) |
| day56_patients.csv | missing | discharge prompt for #2 → confirm (discharged 2026-11-24) |
| day57_patients.csv | present at F003 (Elective) | admission #3 opens and stays open |

Upload these in order and confirm each discharge before the next upload. If a discharge is declined, admission #1 or #2 stays open,
and P046's next row reads as a transfer to the new facility rather than a readmission.
Days 54–57 have extract dates after today (2026-11-22). The row checks don't reject future extract dates.

Extract dates follow the existing pattern: day N = 2026-09-30 + N days (day 47 = 2026-11-16 … day 52 = 2026-11-21).
