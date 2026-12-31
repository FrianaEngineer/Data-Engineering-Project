# Daily patient snapshot for Daily patients -> Days: who is in hospital on one date, using only the
# day files up to that date (stored in DuckDB's stored_rows). Stays follow run_patient_tracking.py's
# rules: a stay is a run of consecutive days, split when a released row shows a new facility or
# admission type; a held row still counts as a day in hospital, but its values are never used, and a
# stay with no released row isn't an admission yet. Whether a row is held comes from the latest
# pipeline run; a day added or edited after that run is shown as not checked yet. Run date is when the
# shown row was entered (after its date for a late entry). Read-only.
import pandas as pd

import store

LABELS = {
    'sex_changed': 'sex differs from the trusted record',
    'birth_date_changed': 'birth date differs from the trusted record',
    'possible_patient_id_mixup': 'sex and birth date both differ, possibly the wrong patient ID',
    'coverage_reverted': 'coverage flipped and flipped back',
    'duplicate_patient_id': 'patient appears more than once that day',
    'batch_date_mismatch': 'row has a different date than the rest of the day',
    'malformed_row': 'row could not be read',
    'coverage_unverified': 'coverage change waiting for the Insurance Verifier',
}


def label(reason):
    parts = [p for p in str(reason).split('; ') if p]
    out = []
    for p in parts:
        if p in LABELS:
            out.append(LABELS[p])
        elif p.startswith(('missing_', 'invalid_')):
            col = p.split('_', 1)[1].replace('_', ' ')
            out.append(f'{col} is blank' if p.startswith('missing_') else f'{col} is not a valid value')
        else:
            out.append(p.replace('_', ' '))
    return '; '.join(dict.fromkeys(out))


def available_dates():
    return store.query("SELECT DISTINCT batch_date FROM day_files WHERE batch_date <> 'MISSING' ORDER BY 1")['batch_date'].tolist()


# What the latest run checked: (dates it checked, {(date, patient_id): held reason}, run start).
def checked_state(run):
    if not run or not run.get('intake'):
        return set(), {}, None
    started = pd.Timestamp(run['started_at'])
    up_to = run['intake'].get('up_to', '')
    days = store.query('SELECT batch_date, sha256, ingested_at FROM day_files')
    # A day counts as checked when the run covered its date and the file is the one it checked
    # (same content hash). Runs from before hashes were recorded fall back to the file's load time.
    seen = run.get('day_files')
    checked = {d for d, h, at in zip(days['batch_date'], days['sha256'], days['ingested_at'])
               if d <= up_to and (seen.get(d) == h if seen is not None
                                  else pd.Timestamp(at) < started + pd.Timedelta(seconds=1))}
    held = {}
    for r in run['review'].get('held_rows', []):
        key = (r['batch_date'], r['patient_id'])
        held[key] = '; '.join(x for x in [held.get(key), r['reason']] if x)
    return checked, held, started


def build(date, run, facility_names):
    rows = store.query("SELECT * FROM stored_rows WHERE batch_date <> 'MISSING' AND batch_date <= ? "
                       'ORDER BY batch_date, row_num', [date])
    checked, held, _ = checked_state(run)
    rows['patient_id'] = rows['patient_id'].fillna('').str.strip()
    no_id = int(((rows['batch_date'] == date) & (rows['patient_id'] == '')).sum())
    rows = rows[rows['patient_id'] != '']
    rows['checked'] = rows['batch_date'].isin(checked)
    rows['held'] = [(d, p) in held for d, p in zip(rows['batch_date'], rows['patient_id'])]
    # A row is trusted when the latest run checked its day and released it.
    rows['trusted'] = rows['checked'] & ~rows['held']
    today = rows[rows['batch_date'] == date]

    table, firsts, readmits, transfers = [], 0, 0, 0
    for pid, mine in rows.groupby('patient_id', sort=True):
        if pid not in set(today['patient_id']):
            continue
        stays = _stays(mine)
        current, earlier = stays[-1], [s for s in stays[:-1] if s['admission']]
        start = current['start']
        if start == date and current['admission']:
            if not earlier:
                firsts += 1
            elif earlier[-1]['end'] == (pd.Timestamp(date) - pd.Timedelta(days=1)).date().isoformat():
                transfers += 1
            else:
                readmits += 1
        day_rows = today[today['patient_id'] == pid]
        row = day_rows.iloc[-1]
        trusted_before = mine[mine['trusted']]
        if len(day_rows) == 1 and bool(row['trusted']):
            values, status, note = row, '✅ Checked', ''
        elif not bool(row['checked']):
            values, status = row, '⏳ Not checked yet'
            note = 'Added or changed since the last pipeline run; run the pipeline to check it.'
        else:
            reason = label(held.get((date, pid), 'held'))
            if len(trusted_before):
                values = trusted_before.iloc[-1]
                status = '⛔ Held'
                note = f'This day\'s row is held ({reason}). Showing the last checked values, from {values["batch_date"]}.'
            else:
                values, status = row, '⛔ Held, not verified'
                note = f'This day\'s row is held ({reason}) and there is no checked record yet.'
        if not current['admission']:
            note = (note + ' ' if note else '') + 'Every day of this stay so far is held, so it is not an admission yet.'
        age = ''
        b = pd.to_datetime(values['birth_date'], format='%Y-%m-%d', errors='coerce')
        if not pd.isna(b):
            d = pd.Timestamp(date)
            age = d.year - b.year - ((d.month, d.day) < (b.month, b.day))
        table.append({
            'Patient': pid,
            'Admitted on': start if current['admission'] else f'{start} (unconfirmed)',
            'Age': age,
            'Coverage': values['coverage_type'] or '—',
            'Region': values['region'] or '—',
            'City': values.get('city') or '—',
            'Facility': facility_names.get(values['facility_id'], values['facility_id'] or '—'),
            'Admission type': values['admission_type'] or '—',
            'Previous admissions': len(earlier),
            'Run date': values.get('run_date', '') or values['batch_date'],
            'Status': status,
            'Note': note,
        })
    return pd.DataFrame(table), {'present': len(table), 'first': firsts, 'readmissions': readmits,
                                 'transfers': transfers, 'held': sum(r['Status'].startswith('⛔') for r in table),
                                 'unchecked': sum(r['Status'].startswith('⏳') for r in table), 'no_id': no_id}


# Stays for one patient's rows up to the snapshot date: consecutive days, split where a released
# (non-held) row shows a different facility or admission type. Unchecked rows count as released
# here, since nothing has held them yet. A stay with no usable row isn't an admission.
def _stays(rows):
    stays, prev_date, prev_key = [], None, None
    for date, day in rows.groupby('batch_date', sort=True):
        usable = day[~day['held']]
        key = (usable.iloc[-1]['facility_id'], usable.iloc[-1]['admission_type']) if len(usable) == 1 else None
        d = pd.Timestamp(date)
        new_run = prev_date is None or d - prev_date != pd.Timedelta(days=1)
        if new_run or (key and prev_key and key != prev_key):
            stays.append({'start': date, 'end': date, 'admission': bool(key)})
            if new_run:
                prev_key = None
        else:
            stays[-1]['end'] = date
            stays[-1]['admission'] |= bool(key)
        prev_key = key or prev_key
        prev_date = d
    return stays
