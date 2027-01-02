# Joins each admission to the patient's coverage history from coverage_history.py, to show the coverage
# a patient had during each stay and whether their coverage changed.
# Reads  data/bronze/admissions.csv          (run_patient_tracking.py)
#        data/gold/scd2_coverage_history.csv (engineering/scd/coverage_history.py)
# Writes data/gold/admission_coverage.csv, one row per admission:
#   coverage_at_admit / coverage_at_discharge  the SCD2 version valid on those dates
#                                              (a stay with no discharge yet uses the current version)
#   changed_during_stay                        yes if those two differ
#   current_coverage                           the patient's current SCD2 version
#   patient_changed_coverage                   yes if the patient has more than one coverage version
#   coverage_history                           every version, e.g. Medicare (2026-01-03) -> Commercial (2026-01-20)
# A patient coverage_history.py quarantined has no history, so their coverage is MISSING.
# Usage:  python engineering/scd/admission_coverage.py   (from inside 2_PROJECT)
from pathlib import Path
import pandas as pd, json, sys

ROOT = Path(__file__).resolve().parents[2]
ADMISSIONS = ROOT / 'data/bronze/admissions.csv'
HISTORY = ROOT / 'data/gold/scd2_coverage_history.csv'
for path, script in [(ADMISSIONS, 'run_patient_tracking.py'), (HISTORY, 'engineering/scd/coverage_history.py')]:
    if not path.exists():
        sys.exit(f'{path.relative_to(ROOT)} not found; run {script} first')

adm = pd.read_csv(ADMISSIONS, dtype=str, keep_default_na=False)
hist = pd.read_csv(HISTORY, dtype=str, keep_default_na=False)
hist['effective_from'] = pd.to_datetime(hist['effective_from'])
hist = hist.sort_values(['patient_id', 'effective_from'])

# The coverage valid on a date: the latest version that started on or before it.
def coverage_on(dates):
    # Same datetime unit as effective_from: all-blank dates (nobody discharged yet) parse to a different one.
    lookup = pd.DataFrame({'patient_id': adm['patient_id'], 'date': pd.to_datetime(dates).astype(hist['effective_from'].dtype), 'row': adm.index})
    found = pd.merge_asof(lookup.dropna(subset=['date']).sort_values('date'), hist.sort_values('effective_from')[['patient_id', 'effective_from', 'coverage_type']],
                          left_on='date', right_on='effective_from', by='patient_id', direction='backward')
    return found.set_index('row')['coverage_type'].reindex(adm.index).fillna('MISSING')

current = hist[hist['current_flag'] == '1'].set_index('patient_id')['coverage_type']
versions = hist.groupby('patient_id').size()
history = hist.groupby('patient_id').apply(
    lambda rows: ' -> '.join(f'{r.coverage_type} ({r.effective_from.date()})' for r in rows.itertuples()), include_groups=False)

adm['coverage_at_admit'] = coverage_on(adm['admit_date'])
adm['current_coverage'] = adm['patient_id'].map(current).fillna('MISSING')
discharge = coverage_on(adm['discharge_date'].replace('', None))
adm['coverage_at_discharge'] = discharge.where(adm['discharge_date'] != '', adm['current_coverage'])
adm['changed_during_stay'] = (adm['coverage_at_admit'] != adm['coverage_at_discharge']).map({True: 'yes', False: 'no'})
adm['patient_changed_coverage'] = (adm['patient_id'].map(versions).fillna(0) > 1).map({True: 'yes', False: 'no'})
adm['coverage_history'] = adm['patient_id'].map(history).fillna('MISSING')

columns = ['admission_id', 'patient_id', 'facility_id', 'admit_date', 'discharge_date', 'coverage_at_admit',
           'coverage_at_discharge', 'changed_during_stay', 'current_coverage', 'patient_changed_coverage', 'coverage_history']
adm[columns].to_csv(ROOT / 'data/gold/admission_coverage.csv', index=False)
print(adm[columns].to_string(index=False))
print(json.dumps({
    'admissions': len(adm),
    'admissions_where_coverage_changed_during_stay': int((adm['changed_during_stay'] == 'yes').sum()),
    'patients_who_changed_coverage': int((versions > 1).sum()),
}, indent=2))
