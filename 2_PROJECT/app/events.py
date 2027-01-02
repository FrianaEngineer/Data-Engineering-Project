# Patient events for the "Audit trail" and "What changed" tabs: admitted, discharged, readmitted,
# transferred, coverage changed, region changed. Built from the pipeline's own outputs, the same way
# bronze is: stays come from the admissions, and coverage / region changes from the released daily rows (rows
# the run held are left out). Nothing here changes any data.
import pandas as pd

import store

ORDER = {'Admitted': 0, 'Readmitted': 0, 'Transferred': 1, 'Coverage changed': 2, 'Region changed': 2, 'Discharged': 3}


def _released_rows(held):
    held = set(zip(held.get('source_file', []), held.get('patient_id', [])))
    rows = []
    for name, raw in store.day_texts().items():
        df, _ = store.daily_inputs.parse_text(raw)
        src = store.daily_inputs.source_label(name)
        if {'patient_id', 'extract_date'} <= set(df.columns):
            rows.append(df[[(src, k) not in held for k in df['patient_id']]])
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def build(run=None):
    """Every patient event. Without run, from the files the pipeline has just made. With a run's record, from the released
    gold and the rows that run held, for a page: the files may be gone or from another run."""
    if run is None:
        adm, held = store.read_csv('data/bronze/admissions.csv'), store.read_csv('outputs/quarantine.csv')
    else:
        adm, held = store.released('decision_ready_admissions'), pd.DataFrame(run['review']['held_rows'])
    fac = store.read_csv('data/bronze/facilities.csv')
    names = dict(zip(fac.get('facility_id', []), fac.get('facility_name', [])))
    place = lambda r: f'{names.get(r.facility_id, r.facility_id or "no facility")} · {r.admission_type or "no type"}'
    held_days = set(zip(held.get('patient_id', []), held.get('batch_date', [])))
    events = []

    def add(pid, date, event, previous='', new='', detail=''):
        note = 'this day\'s row was held (see Rows to review)' if (pid, date) in held_days else ''
        events.append({'patient_id': pid, 'date': date, 'event': event, 'previous': previous, 'new': new,
                       'detail': detail, 'note': note})

    if not adm.empty:
        adm = adm.sort_values(['patient_id', 'admit_date'])
        for pid, stays in adm.groupby('patient_id'):
            prev = None
            for s in stays.itertuples():
                if prev is None:
                    add(pid, s.admit_date, 'Admitted', new=place(s))
                elif pd.Timestamp(s.admit_date) - pd.Timestamp(prev.discharge_date) > pd.Timedelta(days=1):
                    gap = (pd.Timestamp(s.admit_date) - pd.Timestamp(prev.discharge_date)).days - 1
                    add(pid, s.admit_date, 'Readmitted', previous=place(prev), new=place(s),
                        detail=f'back after {gap} day(s) out of hospital (discharged {prev.discharge_date})')
                else:
                    add(pid, s.admit_date, 'Transferred', previous=place(prev), new=place(s), detail='new stay with no gap')
                if s.discharge_date:
                    add(pid, s.discharge_date, 'Discharged', previous=place(s),
                        detail=f'{s.length_of_stay} day stay' if s.length_of_stay else '')
                prev = s

    rows = _released_rows(held)
    if not rows.empty:
        rows = rows.sort_values(['patient_id', 'extract_date'])
        for col, event in [('coverage_type', 'Coverage changed'), ('region', 'Region changed')]:
            if col not in rows.columns:
                continue
            for pid, r in rows.groupby('patient_id'):
                before = r[col].shift()
                for date, old, new in zip(r['extract_date'], before, r[col]):
                    if isinstance(old, str) and old != new:
                        add(pid, date, event, previous=old, new=new)
    return sorted(events, key=lambda e: (e['patient_id'], e['date'], ORDER.get(e['event'], 9)))


def sentence(e):
    pid, d = e['patient_id'], e['date']
    return {
        'Admitted': f'Patient {pid} was admitted on {d} ({e["new"]}).',
        'Readmitted': f'Patient {pid} was readmitted on {d} ({e["new"]}).',
        'Transferred': f'Patient {pid} moved from {e["previous"]} to {e["new"]} on {d}.',
        'Discharged': f'Patient {pid} was discharged on {d}.',
        'Coverage changed': f'Patient {pid}\'s coverage changed from {e["previous"]} to {e["new"]} on {d}.',
        'Region changed': f'Patient {pid}\'s region changed from {e["previous"]} to {e["new"]} on {d}.',
    }.get(e['event'], f'Patient {pid}: {e["event"]} on {d}.')


# Split audit records into normal patient movements and genuine validation issues. coverage_history.py's
# patient_not_in_every_day only says a patient wasn't in every day file, which is normal between
# stays, so it is replaced by what actually happened. Every other record is kept as an issue.
def split_audit(audit, events):
    by_patient = {}
    for e in events:
        by_patient.setdefault(e['patient_id'], []).append(e)
    movements, issues = [], []
    for a in audit:
        if a.get('rule') == 'patient_not_in_every_day':
            evs = by_patient.get(a['record_key'], [])
            readmits = [e for e in evs if e['event'] == 'Readmitted']
            if readmits:
                text = ' '.join(f'Patient {a["record_key"]} was readmitted on {e["date"]}.' for e in readmits)
            else:
                stays = [e for e in evs if e['event'] in ('Admitted', 'Discharged')]
                text = ' '.join(sentence(e) for e in stays) or \
                    f'Patient {a["record_key"]} was not in hospital on every day of the period.'
            movements.append({'patient_id': a['record_key'], 'what happened': text,
                              'stays': sum(e['event'] in ('Admitted', 'Readmitted', 'Transferred') for e in evs)})
        else:
            issues.append(a)
    return movements, issues


# The date of a day from its source label (data/fixtures/dayN_patients.csv), or '' for anything else.
def file_date(dataset):
    name = str(dataset).rsplit('/', 1)[-1]
    if name.startswith('day') and store.has_day(name):
        return store.batch_date(store.read_day(name)[0])
    return ''
