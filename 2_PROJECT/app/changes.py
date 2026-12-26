# Change report for the Change report page: every time a patient's coverage, region, facility,
# admission type, sex or birth date changed over every stored day, in one table with the counts per patient
# and field. A change is a patient's value differing from their previous row, wherever that row is: the day
# before, or their last day before a discharge (intake's patient_change_history.csv only compares
# consecutive days, so a change across a discharge and readmission is missing there). When the patient was
# out of hospital between the two rows, the discharge and readmission dates are shown, as in admissions:
# discharged_on is the last day in hospital and readmitted_on the first day back. Any row, held or not,
# counts as a day in hospital (as in run_patient_tracking.py). By default only rows the latest run checked
# and released are compared, as in the daily snapshot, so a held (wrong) value doesn't count as two changes.
# Read-only: nothing is written; the app builds the CSV download in memory.
import pandas as pd

import store
import snapshot

FIELDS = ['coverage_type', 'region', 'facility_id', 'admission_type', 'sex', 'birth_date']
COLUMNS = ['patient_id', 'field', 'old_value', 'new_value', 'old_value_last_seen', 'changed_on', 'discharged_on',
           'readmitted_on', 'change_no', 'field_changes', 'patient_changes', 'row_status']


# (discharged_on, readmitted_on) for each time the patient left hospital between two dates, from the days
# they have any row.
def _absences(present, start, end):
    days = [d for d in present if start <= d <= end]
    return [(a, b) for a, b in zip(days, days[1:]) if (pd.Timestamp(b) - pd.Timestamp(a)).days > 1]


# One row per change, oldest first per patient. trusted_only=False also compares held rows and days not
# checked yet. all_patients adds a row for each patient with no change (field blank, counts 0).
# period (period.Period): keep only changes in it. Rows from before it are still compared, so the first change inside it
# is found, and the counts are of the changes kept.
def build(run, fields=FIELDS, trusted_only=True, all_patients=False, period=None):
    rows = store.query("SELECT * FROM daily_patients WHERE batch_date <> 'MISSING' ORDER BY batch_date, row_num")
    rows['patient_id'] = rows['patient_id'].fillna('').str.strip()
    rows = rows[rows['patient_id'] != '']
    present = rows.groupby('patient_id')['batch_date'].apply(lambda s: sorted(set(s))).to_dict()
    checked, held, _ = snapshot.checked_state(run)
    rows['status'] = ['held' if (d, p) in held else 'checked' if d in checked else 'not checked yet'
                      for d, p in zip(rows['batch_date'], rows['patient_id'])]
    compared = rows[rows['status'] == 'checked'] if trusted_only else rows
    out = []
    for pid, mine in compared.groupby('patient_id', sort=True):
        # A duplicated patient_id has several rows on one day; the first is compared, as nothing else orders them.
        mine = mine.drop_duplicates('batch_date')
        prev = None
        for r in mine.itertuples():
            if prev is not None:
                gaps = _absences(present[pid], prev.batch_date, r.batch_date)
                for f in fields:
                    old, new = store.as_text(getattr(prev, f)), store.as_text(getattr(r, f))
                    if old != new:
                        out.append({'patient_id': pid, 'field': f, 'old_value': old, 'new_value': new,
                                    'old_value_last_seen': prev.batch_date, 'changed_on': r.batch_date,
                                    'discharged_on': '; '.join(a for a, _ in gaps),
                                    'readmitted_on': '; '.join(b for _, b in gaps), 'row_status': r.status})
            prev = r
    df = pd.DataFrame(out, columns=[c for c in COLUMNS if c not in ('change_no', 'field_changes', 'patient_changes')])
    if period is not None:
        df, rows = period.rows(df, 'changed_on'), period.rows(rows, 'batch_date')
    if len(df):
        df = df.copy()
        by_field = df.groupby(['patient_id', 'field'])
        n = by_field.cumcount() + 1
        df['field_changes'] = by_field['field'].transform('size')
        df['change_no'] = [f'{a} of {b}' for a, b in zip(n, df['field_changes'])]
        df['patient_changes'] = df.groupby('patient_id')['field'].transform('size')
    if all_patients:
        quiet = sorted(set(rows['patient_id']) - set(df['patient_id']))
        df = pd.concat([df, pd.DataFrame({'patient_id': quiet, 'field_changes': 0, 'patient_changes': 0})], ignore_index=True)
    df = df.reindex(columns=COLUMNS)
    df[['field_changes', 'patient_changes']] = df[['field_changes', 'patient_changes']].fillna(0).astype(int)
    df = df.fillna('')
    # Patients with the most changes first; each patient's changes in date order.
    return df.sort_values(['patient_changes', 'patient_id', 'changed_on', 'field'],
                          ascending=[False, True, True, True], kind='stable').reset_index(drop=True)


# The report as shown on the Change report page and in its CSV download: one row per change from
# build(), with readable column and field names. 'When it changed' is 'After readmission' when the patient was
# discharged and readmitted between the two rows, 'During the same stay' otherwise, and blank for a patient
# with no change. Discharge and readmission dates that don't apply show a dash.
LABELS = {'coverage_type': 'Coverage type', 'region': 'Region', 'facility_id': 'Facility', 'admission_type': 'Admission type',
          'sex': 'Sex', 'birth_date': 'Birth date'}
NOT_APPLICABLE = '—'


def report_table(df):
    changed, away = df['field'] != '', df['discharged_on'] != ''
    return pd.DataFrame({
        'Patient': df['patient_id'],
        'What changed': df['field'].map(LABELS).fillna(df['field']),
        'Old value': df['old_value'],
        'New value': df['new_value'],
        'Old value last seen': df['old_value_last_seen'],
        'New value first seen': df['changed_on'],
        'When it changed': ['' if not c else 'After readmission' if a else 'During the same stay'
                            for c, a in zip(changed, away)],
        'Discharged on': df['discharged_on'].where(away, NOT_APPLICABLE),
        'Readmitted on': df['readmitted_on'].where(away, NOT_APPLICABLE),
        'Times this field changed': df['field_changes'],
    })
