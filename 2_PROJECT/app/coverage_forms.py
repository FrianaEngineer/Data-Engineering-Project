# Health Insurance Change Forms (PDF) attached to coverage changes, for Insurance changes -> Submit a form.
# A coverage change is one row of the change report (changes.py) for coverage_type: a patient, the old and
# new coverage, the last day with the old value and the day the new one appeared. Each upload is stored in
# DuckDB (coverage_forms, created in store.py) with that change's details, so a form can be opened later for
# manual review even if the daily data is edited and the change no longer appears. A change can have
# several forms; each patient's changes get their own. Uploading a form only stores the PDF: the daily
# inputs, the coverage history and the pipeline outputs are not changed, and the pipeline is not run.
from datetime import datetime
import hashlib

import store
import changes

MAX_BYTES = 20 * 1024 * 1024
KEY = ['patient_id', 'old_value', 'new_value', 'changed_on']


def change_key(c):
    return tuple(str(c[k]) for k in KEY)


# Every coverage change in the stored days, held rows and days not checked yet included (row_status says
# which), so a form can be attached to a change that is still under review.
def coverage_changes(run):
    df = changes.build(run, ['coverage_type'], trusted_only=False)
    return df[df['field'] == 'coverage_type'].reset_index(drop=True)


SOURCES = ('filled', 'uploaded')


# Store one PDF with its change. source: 'filled' (made from the form on the page) or 'uploaded' (a PDF
# someone completed elsewhere, maybe a scan). Raises ValueError for anything that isn't a usable PDF, or the
# same file already attached to this change.
def save(change, file_name, data, note='', source='uploaded'):
    if source not in SOURCES:
        raise ValueError(f'source must be one of {", ".join(SOURCES)}')
    if not data:
        raise ValueError('The file is empty.')
    if len(data) > MAX_BYTES:
        raise ValueError(f'The file is {len(data) / 1e6:.1f} MB; the limit is {MAX_BYTES // (1024 * 1024)} MB.')
    if not data.lstrip()[:5] == b'%PDF-':
        raise ValueError(f'{file_name} is not a PDF file.')
    sha = hashlib.sha256(data).hexdigest()
    now = datetime.now()
    with store.connect() as con:
        dup = con.execute('SELECT file_name, uploaded_at FROM coverage_forms WHERE sha256 = ? AND patient_id = ? AND '
                          'old_value = ? AND new_value = ? AND changed_on = ?', [sha, *change_key(change)]).fetchone()
        if dup:
            raise ValueError(f'This file is already attached to this change ({dup[0]}, uploaded {str(dup[1])[:16]}).')
        form_id = f'FORM_{now:%Y%m%d_%H%M%S_%f}'
        con.execute('INSERT INTO coverage_forms (form_id, patient_id, old_value, new_value, old_value_last_seen, '
                    'changed_on, file_name, size_bytes, sha256, note, uploaded_at, pdf, source) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [form_id, *(str(change[k]) for k in ['patient_id', 'old_value', 'new_value', 'old_value_last_seen',
                                                        'changed_on']),
                     file_name, len(data), sha, (note or '').strip(), now, data, source])
        store._log(con, 'coverage form uploaded', file_name,
                   f'{form_id} for {change["patient_id"]} {change["old_value"]} -> {change["new_value"]} on {change["changed_on"]}')
    return form_id


# Every stored form without the PDF bytes, newest first.
def all_forms():
    return store.query('SELECT form_id, patient_id, old_value, new_value, old_value_last_seen, changed_on, file_name, '
                       'size_bytes, note, uploaded_at, source FROM coverage_forms ORDER BY uploaded_at DESC')


def pdf(form_id):
    with store.connect() as con:
        row = con.execute('SELECT pdf FROM coverage_forms WHERE form_id = ?', [form_id]).fetchone()
    return bytes(row[0]) if row else None
