# Gates that must pass before the app lets the full pipeline run. Each returns a Gate with what was
# checked, why a failure matters, how to fix it, and the data the fix form on the page needs.
# The date and contract gates run the project's own tests/check_date.py and tests/check_columns.py.
from dataclasses import dataclass, field
from pathlib import Path
import importlib.util, subprocess, sys
import pandas as pd

from store import ROOT, FIXTURES, DAY_COLUMNS, MISSING, as_text, parse_csv, day_files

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
    files = day_files(FIXTURES)
    return Gate('day_files', 'At least one day file', bool(files),
                'data/fixtures has at least one dayN_patients.csv file.',
                why='Every step starts from the day files, so with none there is nothing to build.',
                fix='Add a day on the Daily patients tab (upload, historical ingest or manual entry).',
                problems=[] if files else ['no day files in data/fixtures'],
                output=f'{len(files)} day file(s); ' + ('one day is checked on its own (nothing to compare it with yet)'
                                                       if len(files) == 1 else 'each day is compared with the day before'))


def gate_dates():
    code, out = _run(CHECK_DATE)
    dates = _check_date_module().file_dates()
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
                + [f'NO DATE in {n}' for n in no_date])
    return Gate('dates', 'Every calendar day has exactly one file (tests/check_date.py)', code == 0,
                "Each file's extract_date (its most common one) is valid, no two files share a date, and no day "
                'between the first and last date is missing.',
                why='A missing day hides patients admitted and discharged inside it and shifts admit dates to the day '
                    'after, so length_of_stay comes out wrong. A duplicated day counts the same patients twice. A file '
                    'with no valid date cannot be placed in order at all. run_patient_tracking.py refuses to build bronze '
                    'until this passes.',
                fix='Missing day: enter or upload that day below. Duplicate: keep the right file and archive the other. '
                    'No date: set extract_date in that file.',
                problems=problems, output=out,
                data={'missing': missing, 'duplicates': duplicates, 'no_date': no_date})


def gate_columns():
    problems, missing = [], {}
    for f in day_files(FIXTURES):
        header = parse_csv(f.read_text())[0].columns
        gone = [c for c in DAY_COLUMNS if c not in header]
        if gone:
            missing[f.name] = gone
            problems.append(f'{f.name} is missing {", ".join(gone)}')
    return Gate('columns', 'Every day file has the required columns', not missing,
                f'Each day file has {", ".join(DAY_COLUMNS)}.',
                why='incremental_load.py holds a whole day when a required column is missing (batch_rejected), and '
                    'run_patient_tracking.py needs facility_id and admission_type to build admissions, so the bronze '
                    'build would fail or that day would vanish from every stay.',
                fix='Add the column and fill in its values for each row below.',
                problems=problems, data={'missing': missing})


# Not blocking before a run: bronze is rebuilt from the day files first, and the pipeline runs this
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
                fix='Bronze is rebuilt from the day files on every run, so a missing column here means a day file is '
                    'missing it too. Fix the "required columns" gate, then run again.',
                problems=[l.strip() for l in out.splitlines() if 'MISSING' in l], output=out, blocking=False)


def run_gates():
    # Only structure is gated (files, dates, columns). Blank or invalid values are the pipeline's
    # job: incremental_load.py and medallion_pipeline.py quarantine them and report RED / YELLOW.
    return [gate_day_files(), gate_dates(), gate_columns(), gate_contract()]
