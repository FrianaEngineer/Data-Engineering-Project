# Checks on a day's rows before they are saved, for the Add a day form and the backup CSV upload.
#   patient_records(date)   each known patient's details from their last visit before date (a row the latest run
#                           held is skipped, so a held mix-up never becomes the record); used to prefill a row as
#                           soon as its patient ID is typed, and as the record the identity check compares with
#   identity_conflicts      rows whose birth date or sex don't match their patient ID's record: possibly a
#                           different patient entered under the wrong ID. Said while the row is entered, when it is
#                           easiest to put right; saved as it is, the pipeline holds that row and no other.
#   row_errors              every row problem in an uploaded CSV: those rows are held, the others go through
#   record_years            a birth date typed with a two-digit year, in the century of the patient's record
from datetime import date
import csv, io, re
import sys

import pandas as pd

import store, snapshot
from store import ROOT

sys.path.insert(0, str(ROOT / 'engineering'))
import core_rules, dates

DETAIL_COLUMNS = ['birth_date', 'sex', 'region', 'city', 'coverage_type', 'facility_id', 'admission_type']
IDENTITY = ('birth_date', 'sex')
LABEL = {'birth_date': 'birth date', 'sex': 'sex'}


def _text(v):
    return '' if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def patient_records(before):
    before = pd.Timestamp(before).date().isoformat()
    rows = store.query("SELECT * FROM stored_rows WHERE batch_date <> 'MISSING' AND batch_date < ? "
                       'ORDER BY batch_date, row_num', [before])
    _, held, _ = snapshot.checked_state(store.latest_run())
    out = {}
    for r in rows.to_dict('records'):
        pid = _text(r.get('patient_id'))
        if pid and (r['batch_date'], pid) not in held:
            out[pid] = {c: _text(r.get(c)) for c in DETAIL_COLUMNS} | {'seen_on': r['batch_date']}
    return out


def _same(col, a, b):
    return dates.stored(a) == dates.stored(b) if col == 'birth_date' else a == b


# 03/04/26 is read as 2026. When the patient's record says 03/04/1926 it is the same date, so the record's year is used.
# For rows as they were typed, before their dates are converted.
def record_years(df, records):
    if not {'patient_id', 'birth_date'} <= set(df.columns):
        return df
    df = df.copy()
    for i, pid, typed in zip(df.index, df['patient_id'].map(_text), df['birth_date'].map(_text)):
        d, rec = dates.parse(typed), dates.parse((records.get(pid) or {}).get('birth_date'))
        if d and rec and d != rec and re.search(r'(?<!\d)\d{2}$', typed) and not re.match(r'\d{4}', typed) \
                and f'{d:%m%d%y}' == f'{rec:%m%d%y}':
            df.loc[i, 'birth_date'] = rec.isoformat()
    return df


# An uploaded file's text, with every readable date as YYYY-MM-DD.
def read_upload(raw):
    text = store.normalize_dates(raw)
    day = store.batch_date(store.parse_csv(text)[0])
    if day == store.MISSING:
        return text
    df, malformed = store.parse_csv(raw)
    fixed = record_years(df, patient_records(day))
    if fixed.equals(df):
        return text
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows([list(fixed.columns)] + fixed.values.tolist() + malformed)
    return store.normalize_dates(out.getvalue())


# [{'pos': row position in df, 'patient_id', 'fields': [...], 'record': {...}, 'entered': {...}}]
def identity_conflicts(df, records):
    out = []
    for pos, (_, r) in enumerate(df.iterrows()):
        pid = _text(r.get('patient_id'))
        rec = records.get(pid)
        if not rec:
            continue
        fields = [c for c in IDENTITY if _text(r.get(c)) and rec[c] and not _same(c, _text(r.get(c)), rec[c])]
        if fields:
            out.append({'pos': pos, 'patient_id': pid, 'fields': fields, 'record': rec,
                        'entered': {c: _text(r.get(c)) for c in IDENTITY}})
    return out


def conflict_text(c):
    differs = ' and '.join(f'{LABEL[f]} {dates.shown(c["entered"][f])} (record: {dates.shown(c["record"][f])})'
                           for f in c['fields'])
    return (f'**{c["patient_id"]}** — {differs}. The record is from their visit on {dates.shown(c["record"]["seen_on"])}. '
            'This may be a different patient entered under the wrong patient ID.')


PATIENT_ID = core_rules.PATIENT_ID


# count new patient IDs not used anywhere yet, nor in taken (the IDs on the rows being entered).
def new_patient_ids(count, taken=()):
    taken, out = {_text(v) for v in taken}, []
    n = int(store.next_patient_id()[1:])
    while len(out) < count:
        if f'P{n:03d}' not in taken:
            out.append(f'P{n:03d}')
        n += 1
    return out


def new_patient_id(df):
    return new_patient_ids(1, df.get('patient_id', []))[0]


def facility_ids():
    try:
        df = pd.read_csv(ROOT / 'data/bronze/facilities.csv', dtype=str)
        return set(df['facility_id'])
    except Exception:
        return set()


# Columns a file has to have: without one none of its rows can be checked, so the file can't be saved.
def missing_columns(df):
    return [c for c in core_rules.REQUIRED if c not in df.columns]


# Every row problem in an uploaded day, as ['Row N (P001): ...']. today: rows can't be born after it.
def row_errors(df, malformed=(), records=None, today=None):
    today = today or date.today()
    out = [f'Malformed row (wrong number of fields): {",".join(f)}' for f in malformed]
    missing = missing_columns(df)
    if missing:
        return out + [f'Missing column(s): {", ".join(missing)}']
    known = facility_ids()
    ids, day = df['patient_id'].map(_text), dates.parse(store.batch_date(df))
    for pos, (_, r) in enumerate(df.iterrows(), start=1):
        row = {c: _text(r.get(c)) for c in df.columns}
        problems = core_rules.check_row(row, today)
        birth, extract = dates.parse(row['birth_date']), dates.parse(row['extract_date'])
        if birth and extract and birth > extract and birth <= today:
            problems.append(f'birth_date {dates.shown(birth)} is after extract_date {dates.shown(extract)}')
        if extract and day and extract != day:
            problems.append(f'extract_date {dates.shown(extract)} is not this day ({dates.shown(day)})')
        if known and row['facility_id'] and row['facility_id'] not in known:
            problems.append(f'facility_id {row["facility_id"]!r} is not a known facility')
        if row['patient_id'] and (ids == row['patient_id']).sum() > 1:
            problems.append(f'{row["patient_id"]} appears more than once in this file')
        if problems:
            out.append(f'Row {pos} ({row["patient_id"] or "no ID"}): ' + '; '.join(problems))
    return out


# One file holding many days, split by extract_date: ({date: (CSV text, rows)}, rows moved). Every row is kept. One whose date
# can't be read, or with the wrong number of columns, goes with the row above it (the first day when there is none), and the
# pipeline holds it there.
def split_days(text):
    lines = [r for r in csv.reader(io.StringIO(text, newline='')) if any(v.strip() for v in r)]
    if not lines or 'extract_date' not in [c.strip() for c in lines[0]]:
        return {}, 0
    head, at = lines[0], [c.strip() for c in lines[0]].index('extract_date')
    own = [dates.parse(r[at]) if len(r) == len(head) else None for r in lines[1:]]
    first = next((d for d in own if d), None)
    if first is None:
        return {}, 0
    days, moved, current = {}, 0, first
    for r, d in zip(lines[1:], own):
        moved += d is None
        current = d or current
        days.setdefault(current.isoformat(), []).append(r)
    out = {}
    for d in sorted(days):
        f = io.StringIO()
        csv.writer(f, lineterminator='\n').writerows([head, *days[d]])
        out[d] = (f.getvalue(), len(days[d]))
    return out, moved
