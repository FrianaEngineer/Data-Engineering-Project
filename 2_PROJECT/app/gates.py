# Gates that must pass before the app lets the full pipeline run. Each returns a Gate with what was
# checked, why a failure matters, how to fix it, and the data the fix form on the page needs.
# The date and contract gates run the project's own tests/check_date.py and tests/check_columns.py.
from dataclasses import dataclass, field
from pathlib import Path
import importlib.util, subprocess, sys
import pandas as pd

import store
from store import ROOT, DAY_COLUMNS, MISSING, as_text, parse_csv
from daily_inputs import parse_text

CHECK_DATE = ROOT / 'tests/check_date.py'
CHECK_COLUMNS = ROOT / 'tests/check_columns.py'


@dataclass
class Gate:
    key: str
    title: str
    passed: bool
    checks: str
    why: str = ''
    fix: str = ''
    problems: list = field(default_factory=list)
    output: str = ''
    data: dict = field(default_factory=dict)
    blocking: bool = True


def _run(script):
    r = subprocess.run([sys.executable, str(script)], cwd=ROOT, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def _check_date_module():
    spec = importlib.util.spec_from_file_location('check_date', CHECK_DATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def gate_day_files():
    files = store.list_days()
    return Gate('day_files', 'At least one day', bool(len(files)),
                'The daily inputs have at least one day.',
                why='Every step starts from the daily inputs, so with none there is nothing to build.',
                fix='Add a day on the Daily patients tab (upload, historical ingest or manual entry).',
                problems=[] if len(files) else ['no days in the daily inputs'],
                output=f'{len(files)} day(s); ' + ('one day is checked on its own (nothing to compare it with yet)'
                                                   if len(files) == 1 else 'each day is compared with the day before'))


# tests/check_date.py's own checks, run in this process on every day read once (store.day_texts()): starting a new
# Python for the script and reading each day over its own connection, several times, grew slower with every day.
def gate_dates(texts=None):
    texts = store.day_texts() if texts is None else texts
    mod = _check_date_module()
    code, out = mod.report(texts)
    dates = mod.file_dates(texts)
    wrong_day = mod.wrong_day_rows(dates, texts)
    by_day = {}
    for name, d in dates.items():
        if d:
            by_day.setdefault(d, []).append(name)
    no_date = [n for n, d in dates.items() if d is None]
    duplicates = {d.isoformat(): names for d, names in by_day.items() if len(names) > 1}
    missing = []
    if by_day:
        d, last = min(by_day), max(by_day)
        while d <= last:
            if d not in by_day:
                missing.append(d)
            d += pd.Timedelta(days=1)
    problems = ([f'MISSING day {d}' for d in missing] + [f'DUPLICATE {d} in {", ".join(n)}' for d, n in duplicates.items()]
                + [f'NO DATE in {n}' for n in no_date]
                + [f'WRONG DAY in {n}: row {r} {pid} is dated {d}, the day is {dates[n]}' for n, rows in wrong_day.items()
                   for r, pid, d in rows])
    return Gate('dates', 'Every calendar day has exactly one day of data (tests/check_date.py)', code == 0,
                "Each day's extract_date (its most common one) is valid, no two days share a date, no date "
                "between the first and last date is missing, and every row is dated its day's date.",
                why='A missing day hides patients admitted and discharged inside it and shifts admit dates to the day '
                    'after, so length_of_stay comes out wrong. A duplicated day counts the same patients twice. A day '
                    'with no valid date cannot be placed in order at all. A row dated another day is in the wrong day, so the '
                    'patient would be counted in hospital on a day they may not have been. run_patient_tracking.py refuses to build bronze '
                    'until this passes.',
                fix='Missing day: enter or upload that day below. Duplicate: keep the right day and archive the other. '
                    'No date: set extract_date in that day. Wrong day: set the row to its day\'s date if that is right, '
                    'or delete it here and add it to the day it belongs to.',
                problems=problems, output=out,
                data={'missing': missing, 'duplicates': duplicates, 'no_date': no_date,
                      'wrong_day': {n: (dates[n].isoformat(), rows) for n, rows in wrong_day.items()}})


def gate_columns(texts=None):
    texts = store.day_texts() if texts is None else texts
    problems, missing = [], {}
    for name, raw in texts.items():
        header = parse_text(raw)[0].columns
        gone = [c for c in DAY_COLUMNS if c not in header]
        if gone:
            missing[name] = gone
            problems.append(f'{name} is missing {", ".join(gone)}')
    return Gate('columns', 'Every day has the required columns', not missing,
                f'Each day has {", ".join(DAY_COLUMNS)}.',
                why='incremental_load.py holds a whole day when a required column is missing (batch_rejected), and '
                    'run_patient_tracking.py needs facility_id and admission_type to build admissions, so the bronze '
                    'build would fail or that day would vanish from every stay.',
                fix='Add the column and fill in its values for each row below.',
                problems=problems, data={'missing': missing})


# Not blocking before a run: bronze is rebuilt from the daily inputs first, and the pipeline runs this
# check again on the new bronze and stops there if it fails.
def gate_contract():
    if not (ROOT / 'data/bronze/patients.csv').exists():
        return Gate('contract', 'Bronze patients meets the data contract (tests/check_columns.py)', True,
                    'data/bronze/patients.csv is not built yet; checked during the run.', blocking=False)
    code, out = _run(CHECK_COLUMNS)
    return Gate('contract', 'Bronze patients meets the data contract (tests/check_columns.py)', code == 0,
                'data/bronze/patients.csv has every required_columns entry of engineering/contracts/data_contract.json. '
                'This runs again during the pipeline, right after bronze is rebuilt.',
                why='medallion_pipeline.py stops and builds nothing when a contract column is missing.',
                fix='Bronze is rebuilt from the daily inputs on every run, so a missing column here means a day is '
                    'missing it too. Fix the "required columns" gate, then run again.',
                problems=[l.strip() for l in out.splitlines() if 'MISSING' in l], output=out, blocking=False)


def run_gates():
    # Only structure is gated (files, dates, columns), and only for days already added to the database:
    # no folder is scanned for CSVs. Blank or invalid values are the pipeline's job: incremental_load.py
    # and medallion_pipeline.py quarantine them and report RED / YELLOW.
    texts = store.day_texts()
    return [gate_day_files(), gate_dates(texts), gate_columns(texts), gate_contract()]
