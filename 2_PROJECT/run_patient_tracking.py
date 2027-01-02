# Builds data/bronze/patients.csv and data/bronze/admissions.csv from every day in the daily inputs
# (DuckDB, see engineering/daily_inputs.py). Each daily file lists the patients in hospital that day, so whoever adds
# day 15 and reruns gets bronze files that include everything up to day 15.
# 1. Runs engineering/incremental/incremental_load.py on the daily files. It checks each day against
#    the day before (sex / birth_date / region changes, duplicates, bad values, coverage flips ...)
#    and writes its usual outputs/ files (quarantine, human_review, patient_change_history,
#    decision_ready_admissions, incremental_result.json).
# 2. Every row incremental_load.py held in outputs/quarantine.csv is kept out of bronze:
#    - patients.csv: one row per patient, with the values from the latest day their row was released.
#    - admissions.csv: one row per stay. A stay is the run of consecutive days a patient appears
#      at the same facility with the same admission type. A held row still shows the patient was in
#      hospital that day, so it doesn't split a stay, but its values are never used. A stay with no
#      released row at all is held whole. A patient still in the latest file has no discharge_date yet.
# 3. Prints what was held, what needs human review and what was released (also saved to
#    outputs/patient_tracking_summary.json), then checks the bronze
#    files against the daily files. A check prints only if it fails, and then the script exits with 1.
# 0. Gate: tests/check_date.py must find no extract_date missing or duplicated in the daily inputs, otherwise nothing is built.
#    A missing day hides patients admitted and discharged inside it and shifts admit dates, so the
#    missing file has to be added first.
# Usage:  python run_patient_tracking.py   (from inside 2_PROJECT)
from pathlib import Path
import pandas as pd, json, re, subprocess, sys

ROOT = Path(__file__).resolve().parent
BRONZE = ROOT / 'data/bronze'
OUT = ROOT / 'outputs'
INCREMENTAL = ROOT / 'engineering/incremental/incremental_load.py'
CHECK_DATE = ROOT / 'tests/check_date.py'

# shared patient checks, the same ones incremental_load.py and coverage_history.py use
sys.path.insert(0, str(ROOT / 'engineering'))
from patient_checks import MISSING, as_date, as_text, batch_date
import daily_inputs

patient_columns = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'source_run_id']
admission_columns = ['admission_id', 'patient_id', 'facility_id', 'admit_date', 'discharge_date',
                     'admission_type', 'length_of_stay', 'source_run_id']

def read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)

# Stop before building anything if check_date.py finds an extract_date missing or duplicated in the fixtures.
def require_valid_dates():
    result = subprocess.run([sys.executable, str(CHECK_DATE)], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f'check_date.py failed, nothing built:\n{result.stdout}{result.stderr}')

# Run incremental_load.py over every daily file and return its release summary for each day.
def run_incremental():
    result = subprocess.run([sys.executable, str(INCREMENTAL)], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f'incremental_load.py failed:\n{result.stderr or result.stdout}')
    found = re.findall(r'^(\S+) \(compared with \S+\):\n(\{.*?^\})', result.stdout, re.M | re.S)
    return {Path(path).name: json.loads(body) for path, body in found}

# Every row of the given daily files, with the file and day number (N in dayN) it came from,
# and whether incremental_load.py held it. Rows without a patient_id or a valid extract_date
# can't be placed and are skipped (incremental_load.py holds them).
def read_days(files, held):
    rows = []
    for f in files:
        raw, malformed = daily_inputs.read(f)
        # A row dated another day is held, but the patient was on this day's list, so it counts for this day.
        day = batch_date(raw)
        if pd.notna(as_date(day)):
            raw.loc[raw['extract_date'].map(as_date).notna(), 'extract_date'] = day
            raw = with_unreadable(raw, malformed, day)
        rows.append(raw.assign(source_file=f.source, day=f.number))
    return place_rows(pd.concat(rows, ignore_index=True), held)

# A row with too many or too few values is held too, and its patient was on the list: the first value is the patient_id, as in
# incremental_load.py. Only who and when are used.
def with_unreadable(rows, malformed, date, **source):
    found = [{'patient_id': v[0].strip(), 'extract_date': date, **source} for v in malformed if v and re.fullmatch(r'P[0-9]{3,}', v[0].strip())]
    return pd.concat([rows, pd.DataFrame(found)], ignore_index=True).fillna('') if found else rows

def place_rows(daily, held):
    daily['date'] = pd.to_datetime(daily['extract_date'], format='%Y-%m-%d', errors='coerce')
    daily['held'] = [(f, k) in held for f, k in zip(daily['source_file'], daily['patient_id'])]
    daily = daily[(daily['patient_id'].map(as_text) != MISSING) & daily['date'].notna()]
    return daily.sort_values(['date', 'day', 'patient_id']).reset_index(drop=True)

# Build the bronze patients and admissions tables from the given daily files, leaving out held rows.
# Returns the two tables, the daily rows, and the stays that were held whole.
# daily, last_date: some patients' rows (as read_days gives them) and the latest stored date, for the quick check.
def build_bronze(files, held, daily=None, last_date=None):
    daily = read_days(files, held) if daily is None else daily
    released = daily[~daily['held']]
    last_date = daily['date'].max() if last_date is None else last_date

    patients = released.groupby('patient_id', sort=True).last().reset_index()
    patients['source_run_id'] = 'RUN_D' + patients['day'].astype(str)

    # Runs of consecutive days each patient appears, held rows included.
    present = daily.drop_duplicates(['patient_id', 'date']).sort_values(['patient_id', 'date'])
    present['run'] = (present['date'] - present.groupby('patient_id')['date'].shift() != pd.Timedelta(days=1)).cumsum()
    bounds = present.groupby('run').agg(patient_id=('patient_id', 'first'), start=('date', 'min'), end=('date', 'max'))

    # Within a run, a new stay starts on the day a released row shows a different facility or admission type.
    rel = released.drop_duplicates(['patient_id', 'date'], keep='last').merge(present[['patient_id', 'date', 'run']])
    rel = rel.sort_values(['run', 'date'])
    prev = rel.groupby('run').shift()
    rel['stay'] = ((rel['facility_id'] != prev['facility_id']) | (rel['admission_type'] != prev['admission_type'])).cumsum()
    adm = rel.groupby('stay').agg(patient_id=('patient_id', 'first'), run=('run', 'first'), facility_id=('facility_id', 'first'),
                                  admission_type=('admission_type', 'first'), first_released=('date', 'min'), day=('day', 'max'))
    same_run_before = adm['run'] == adm['run'].shift()
    same_run_after = adm['run'] == adm['run'].shift(-1)
    adm['admit'] = adm['first_released'].where(same_run_before, adm['run'].map(bounds['start']))
    adm['last_seen'] = (adm['admit'].shift(-1) - pd.Timedelta(days=1)).where(same_run_after, adm['run'].map(bounds['end']))

    # Still in hospital on the latest day: no discharge yet.
    open_stay = adm['last_seen'] == last_date
    adm['admit_date'] = adm['admit'].dt.strftime('%Y-%m-%d')
    adm['discharge_date'] = adm['last_seen'].dt.strftime('%Y-%m-%d').where(~open_stay, '')
    adm['length_of_stay'] = (adm['last_seen'] - adm['admit']).dt.days.astype(str).where(~open_stay, '')
    adm['source_run_id'] = 'RUN_D' + adm['day'].astype(str)
    # IDs follow admit order, so adding a later day doesn't renumber earlier admissions. The exception is a stay whose
    # rows were all held until that day: it takes its place by its real start, and later admissions move up.
    adm = adm.sort_values(['admit', 'patient_id']).reset_index(drop=True)
    adm['admission_id'] = [f'A{i + 1:03d}' for i in adm.index]

    held_stays = bounds[~bounds.index.isin(adm['run'])]
    held_stays = [{'patient_id': r.patient_id, 'from': r.start.strftime('%Y-%m-%d'), 'to': r.end.strftime('%Y-%m-%d')}
                  for r in held_stays.itertuples()]
    return patients[patient_columns], adm[admission_columns], daily, held_stays

# ---------------------------------------------------------------- checks
# Checks run on every build but print nothing unless one fails.
results = []
def check(name, ok, detail=''):
    ok = bool(ok)
    results.append(ok)
    if not ok:
        print(f'CHECK FAILED: {name}' + (f'  ({detail})' if detail else ''))

def test_bronze(patients, admissions, daily, files):
    # dayN+1 must be a later date than dayN, otherwise days overlap and stays are split wrongly.
    dates = [batch_date(daily_inputs.read(f)[0]) for f in files]
    out_of_order = [f'{b.name} ({db}) not after {a.name} ({da})' for a, b, da, db in zip(files, files[1:], dates, dates[1:]) if not db > da]
    check("each daily file's extract_date is later than the previous file's", not out_of_order, out_of_order)
    contract = json.loads((ROOT / 'engineering/contracts/data_contract.json').read_text())
    check('patients.csv has every column the data contract requires', set(contract['required_columns']) <= set(patients.columns))

    released = daily[~daily['held']]
    check('one patients.csv row per patient with a released row', patients['patient_id'].is_unique
          and set(patients['patient_id']) == set(released['patient_id']))
    latest = released.groupby('patient_id').last()
    stale = [k for k, r in patients.set_index('patient_id').iterrows()
             if any(r[c] != latest.loc[k, c] for c in ['birth_date', 'sex', 'region', 'coverage_type'])]
    check("patients.csv has each patient's latest released values (no held row used)", not stale, stale)

    # Every released day falls inside exactly one admission, and admissions only cover days the patient appears.
    last_date = daily['date'].max()
    adm = admissions.assign(admit=pd.to_datetime(admissions['admit_date']),
                            discharge=pd.to_datetime(admissions['discharge_date']).fillna(last_date))
    uncovered = [f'{r.patient_id} {r.extract_date}' for r in released.drop_duplicates(['patient_id', 'date']).itertuples()
                 if ((adm['patient_id'] == r.patient_id) & (adm['admit'] <= r.date) & (adm['discharge'] >= r.date)).sum() != 1]
    check('every released day in hospital belongs to exactly one admission', not uncovered, uncovered[:5])
    present = set(zip(daily['patient_id'], daily['date']))
    absent = [f'{r.patient_id} {d.date()}' for r in adm.itertuples() for d in pd.date_range(r.admit, r.discharge)
              if (r.patient_id, d) not in present]
    check('admissions cover no days the patient was absent', not absent, absent[:5])
    on_last = set(daily.loc[daily['date'] == last_date, 'patient_id'])
    open_adm = admissions[admissions['discharge_date'] == '']
    check('only patients in the latest file have no discharge_date', set(open_adm['patient_id']) <= on_last)
    closed = adm[admissions['discharge_date'] != '']
    check('length_of_stay = discharge_date - admit_date',
          (closed['length_of_stay'].astype(int) == (closed['discharge'] - closed['admit']).dt.days).all())
    # In number order: as text, A1000 would come before A101.
    check('admission_id is unique and follows admit order', admissions['admission_id'].is_unique
          and admissions.sort_values('admission_id', key=lambda ids: ids.str[1:].astype(int))['admit_date'].is_monotonic_increasing)

# Rebuilding from only the first N daily files (someone who only has up to day N) must use
# nothing after day N, and must give the same rows for admissions already finished by then.
# incremental_load.py only compares a day with the one before it, so day N's held rows don't
# depend on later days.
# A stay with only held rows by day N isn't an admission yet. When a later day releases a row of it, the full build has
# it from its real start, so the admissions after it move up a number. Those are left out before comparing the numbers;
# one that day N should have had already is a failure.
def test_up_to_day(files, admissions, held):
    for n in sorted({2, 14, len(files) - 1} & set(range(1, len(files)))):
        pat_n, adm_n, daily_n, _ = build_bronze(files[:n], held)
        last = daily_n['date'].max()
        check(f'up to day {n}: nothing after {last.date()} is used',
              (pd.to_datetime(adm_n['admit_date']) <= last).all() and set(pat_n['patient_id']) <= set(daily_n['patient_id']))
        done = adm_n[(adm_n['discharge_date'] != '') & (pd.to_datetime(adm_n['discharge_date']) < last)]
        known = set(zip(adm_n['patient_id'], adm_n['admit_date']))
        upto = admissions[pd.to_datetime(admissions['admit_date']) <= last]
        late = pd.Series([k not in known for k in zip(upto['patient_id'], upto['admit_date'])], index=upto.index, dtype=bool)
        released = daily_n[~daily_n['held']]
        missed = [f'{r.patient_id} {r.admit_date}' for r in upto[late].itertuples()
                  if ((released['patient_id'] == r.patient_id) & (released['extract_date'] >= r.admit_date)
                      & ((released['extract_date'] <= r.discharge_date) | (r.discharge_date == ''))).any()]
        check(f'up to day {n}: admissions only the full build has were still held', not missed, missed[:5])
        then = upto[~late].reset_index(drop=True)
        in_order = list(upto['admission_id']) == [f'A{i + 1:03d}' for i in range(len(upto))]
        then['admission_id'] = [f'A{i + 1:03d}' for i in then.index]
        same = in_order and done.merge(then, how='left', indicator=True)['_merge'].eq('both').all()
        check(f'up to day {n}: finished admissions match the full build', same)

# ---------------------------------------------------------------- run
# Under a main guard because the quick check (engineering/quick_check.py) uses build_bronze above.
if __name__ == '__main__':
    daily_inputs.require_database()
    files = daily_inputs.days()
    if not files:
        sys.exit('no days in the daily inputs')
    require_valid_dates()

    days = run_incremental()
    quarantine = read_csv(OUT / 'quarantine.csv')
    review = read_csv(OUT / 'human_review.csv')
    held = set(zip(quarantine['source_file'], quarantine['patient_id']))

    patients, admissions, daily, held_stays = build_bronze(files, held)
    patients.to_csv(BRONZE / 'patients.csv', index=False)
    admissions.to_csv(BRONZE / 'admissions.csv', index=False)

    # Days incremental_load.py didn't release as GREEN, with the summary it printed for them.
    flagged = {day: out for day, out in days.items() if out['release_status'] != 'GREEN'}
    print('incremental_load.py — days not GREEN:')
    print(json.dumps(flagged, indent=2) if flagged else '  none, every day is GREEN')
    worst = 'RED' if any(o['release_status'] == 'RED' for o in days.values()) else ('YELLOW' if flagged else 'GREEN')
    summary = {
        'release_status': worst,
        'days_checked': len(files),
        'up_to': daily['extract_date'].max(),
        'held_rows': [{'file': Path(r.source_file).name, 'patient_id': r.patient_id, 'reason': r.reason, 'detail': r.detail}
                      for r in quarantine.itertuples()],
        'held_stays': held_stays,
        'human_review': [{'patient_id': r.patient_id, 'event': r.event, 'extract_date': r.extract_date} for r in review.itertuples()],
        'decision_ready_rows': int((~daily['held']).sum()),
        'bronze': {'patients': len(patients), 'admissions': len(admissions),
                   'still_in_hospital': int((admissions['discharge_date'] == '').sum())},
    }
    print('patient tracking summary:')
    print(json.dumps(summary, indent=2))
    # The same JSON as printed above, saved for later: the days not GREEN and the summary.
    (OUT / 'patient_tracking_summary.json').write_text(
        json.dumps({'incremental_days_not_green': flagged, 'summary': summary}, indent=2))

    test_bronze(patients, admissions, daily, files)
    test_up_to_day(files, admissions, held)
    sys.exit(0 if all(results) else 1)
