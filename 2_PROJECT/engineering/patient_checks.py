# Checks shared by the incremental load and the SCD build, so both flag patients the same way.
from pathlib import Path
import csv
import io
import re
import pandas as pd

import dates

# Missing or blank values are written as MISSING so they can't be mistaken for real data.
MISSING = 'MISSING'

# The only values coverage_type may take.
COVERAGE_TYPES = {'Medicare', 'Medicaid', 'Commercial'}

# Convert values to text so we can compare and save them consistently.
def as_text(v):
    return MISSING if v is None or pd.isna(v) or str(v).strip() == '' else str(v)

# Parse a date written any readable way (MM/DD/YYYY is the standard; see dates.py). Anything else becomes NaT.
def as_date(v):
    d = dates.parse(v)
    return pd.Timestamp(d) if d else pd.NaT

# The most common extract_date in a file is that day's batch date.
# A file without an extract_date column has no batch date.
def batch_date(df):
    if 'extract_date' not in df.columns:
        return MISSING
    dates = df['extract_date'].map(as_text)
    dates = dates[dates != MISSING]
    return as_text(dates.mode().iloc[0]) if len(dates) else MISSING

# For each patient_id that appears more than once in a file, describe how the copies differ,
# e.g. "yes - coverage_type differs (Commercial, Medicare)". run_date (when a row was entered) isn't compared.
def duplicate_status(raw):
    status = {}
    for k, rows in raw[raw['patient_id'].duplicated(keep=False)].groupby('patient_id'):
        differs = [
            f'{c} differs ({", ".join(rows[c].map(as_text).unique())})'
            for c in rows.columns
            if c not in ('patient_id', 'run_date') and rows[c].map(as_text).nunique() > 1
        ]
        status[k] = 'yes - ' + ('; '.join(differs) if differs else 'identical rows')
    return status

# Check every row's birth_date, sex and extract_date. A column the file
# doesn't have counts as MISSING for every row.
def check_rows(raw, path, date):
    flags = []
    for _, r in raw.iterrows():
        k = r['patient_id']
        birth, sex, extract = as_text(r.get('birth_date')), as_text(r.get('sex')), as_text(r.get('extract_date'))

        if birth == MISSING:
            flags.append([k, 'missing_birth_date', f'birth_date is MISSING in {path}'])
        elif pd.isna(as_date(birth)):
            flags.append([k, 'invalid_birth_date', f'{dates.problem("birth_date", birth)} in {path}'])
        elif extract != MISSING and as_date(birth) > as_date(extract):
            flags.append([k, 'invalid_birth_date', f'birth_date {dates.shown(birth)} is after extract_date {dates.shown(extract)} in {path}'])

        if sex == MISSING:
            flags.append([k, 'missing_sex', f'sex is MISSING in {path}'])
        elif sex not in ('M', 'F'):
            flags.append([k, 'invalid_sex', f'sex is {sex!r}, expected M or F, in {path}'])

        if extract == MISSING:
            flags.append([k, 'missing_extract_date', f'extract_date is MISSING in {path}'])
        elif pd.isna(as_date(extract)):
            flags.append([k, 'invalid_extract_date', f'{dates.problem("extract_date", extract)} in {path}'])
        elif extract != date:
            flags.append([k, 'invalid_extract_date', f'extract_date {extract} does not match the batch date {date} of {path}'])
    return [f + [date] for f in flags]

# Daily files are named dayN_patients.csv. Return them sorted by N as a number, so day10 comes after day9.
def day_files(folder):
    found = [(int(m.group(1)), f) for f in Path(folder).glob('day*_patients.csv')
             if (m := re.fullmatch(r'day(\d+)_patients\.csv', f.name))]
    return [f for _, f in sorted(found)]

# Read a daily file as text. A row with more or fewer fields than the header can't be
# lined up with the columns (its values would land under the wrong ones), so it is set aside.
def read_batch(path):
    with open(path, newline='') as f:
        return parse_text(f.read())

# The same for a day's CSV text (daily inputs are stored as text in DuckDB; see daily_inputs.py).
# A row someone added but left empty (only the date columns the app fills in itself) isn't a patient: it is ignored.
FILLED_BY_APP = ('extract_date', 'run_date')


def parse_text(text):
    lines = [r for r in csv.reader(io.StringIO(text, newline='')) if any(v.strip() for v in r)]
    header, rows = (lines[0], lines[1:]) if lines else ([], [])
    keep = [i for i, c in enumerate(header) if c.strip() not in FILLED_BY_APP]
    rows = [r for r in rows if len(r) != len(header) or any(r[i].strip() for i in keep)]
    good = [r for r in rows if len(r) == len(header)]
    malformed = [r for r in rows if len(r) != len(header)]
    return pd.DataFrame(good, columns=header, dtype=str), malformed
