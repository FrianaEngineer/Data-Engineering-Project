# Checks on a day's rows before they are saved, for the Add a day form and the backup CSV upload.
#   patient_records(date)   each known patient's details from their last visit before date (a row the latest run
#                           held is skipped, so a held mix-up never becomes the record); used to prefill a row as
#                           soon as its patient ID is typed, and as the record the identity check compares with
#   identity_conflicts      rows whose birth date or sex don't match their patient ID's record: possibly a
#                           different patient entered under the wrong ID. They block Save until the row is
#                           reassigned to a new patient ID or given the record's details.
#   row_errors              every problem in an uploaded CSV; any one blocks Save (and so the run)
from datetime import date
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


# Every problem in an uploaded day, as ['Row N (P001): ...']. today: rows can't be born after it.
def row_errors(df, malformed=(), records=None, today=None):
    today = today or date.today()
    out = [f'Malformed row (wrong number of fields): {",".join(f)}' for f in malformed]
    missing = [c for c in core_rules.REQUIRED if c not in df.columns]
    if missing:
        return out + [f'Missing column(s): {", ".join(missing)}']
    known = facility_ids()
    ids = df['patient_id'].map(_text)
    for pos, (_, r) in enumerate(df.iterrows(), start=1):
        row = {c: _text(r.get(c)) for c in df.columns}
        problems = core_rules.check_row(row, today)
        birth, extract = dates.parse(row['birth_date']), dates.parse(row['extract_date'])
        if birth and extract and birth > extract and birth <= today:
            problems.append(f'birth_date {dates.shown(birth)} is after extract_date {dates.shown(extract)}')
        if known and row['facility_id'] and row['facility_id'] not in known:
            problems.append(f'facility_id {row["facility_id"]!r} is not a known facility')
        if row['patient_id'] and (ids == row['patient_id']).sum() > 1:
            problems.append(f'{row["patient_id"]} appears more than once in this file')
        if problems:
            out.append(f'Row {pos} ({row["patient_id"] or "no ID"}): ' + '; '.join(problems))
    return out
