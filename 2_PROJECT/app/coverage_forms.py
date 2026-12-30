# Health Insurance Change Forms (PDF) for coverage changes, for Insurance changes -> Submit a form.
# A coverage change is one row of the change report (changes.py) for coverage_type: a patient, the old and
# new coverage, the last day with the old value and the day the new one appeared. The form is stored with the change's
# case (coverage_cases.latest_pdf, tables in store.py), so it can be opened later for manual review even if the daily
# data is edited and the change no longer appears. A case keeps only its newest form: a corrected form, or the
# verifier's copy with section 5 filled in, replaces the one before. Storing a form changes nothing else: the daily
# inputs, the coverage history and the pipeline outputs stay as they are, and the pipeline is not run.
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


# Check one PDF for a change and return the form to pass to coverage_cases.submit / decide / resubmit, which store it
# with the case. source: 'filled' (made from the form on the page) or 'uploaded' (a PDF someone completed elsewhere,
# maybe a scan). Raises ValueError for anything that isn't a usable PDF, or the
# same file already attached to this change.
def check(change, file_name, data, note='', source='uploaded'):
    if source not in SOURCES:
        raise ValueError(f'source must be one of {", ".join(SOURCES)}')
    if not data:
        raise ValueError('The file is empty.')
    if len(data) > MAX_BYTES:
        raise ValueError(f'The file is {len(data) / 1e6:.1f} MB; the limit is {MAX_BYTES // (1024 * 1024)} MB.')
    if not data.lstrip()[:5] == b'%PDF-':
        raise ValueError(f'{file_name} is not a PDF file.')
    sha = hashlib.sha256(data).hexdigest()
    with store.connect() as con:
        dup = con.execute('SELECT pdf_file_name, pdf_uploaded_at FROM coverage_cases WHERE pdf_sha256 = ? AND patient_id = ? AND '
                          'old_value = ? AND new_value = ? AND changed_on = ?', [sha, *change_key(change)]).fetchone()
    if dup:
        raise ValueError(f'This file is already attached to this change ({dup[0]}, uploaded {str(dup[1])[:16]}).')
    return {'file_name': file_name, 'pdf': data, 'sha256': sha, 'note': (note or '').strip(), 'source': source}


# Store a checked form with its case, in the place of the one before it. copy: it is the verifier's copy of the form
# that was sent (section 5 filled in), so the file that was sent can still be recognised if it is uploaded again.
def attach(con, case_id, form, copy=False):
    now = datetime.now()
    con.execute('UPDATE coverage_cases SET latest_pdf = ?, pdf_uploaded_at = ?, pdf_file_name = ?, pdf_size = ?, pdf_note = ?, '
                'pdf_source = ?' + ('' if copy else ', pdf_sha256 = ?') + ' WHERE case_id = ?',
                [form['pdf'], now, form['file_name'], len(form['pdf']), form['note'], form['source'],
                 *([] if copy else [form['sha256']]), case_id])
    store._log(con, 'coverage form uploaded', form['file_name'], f'for {case_id}')


# The newest form of every case that has one, without the PDF bytes, newest first.
def all_forms():
    return store.query('SELECT case_id, patient_id, old_value, new_value, old_value_last_seen, changed_on, '
                       'pdf_file_name AS file_name, pdf_size AS size_bytes, pdf_note AS note, pdf_uploaded_at AS uploaded_at, '
                       'pdf_source AS source FROM coverage_cases WHERE pdf_uploaded_at IS NOT NULL ORDER BY pdf_uploaded_at DESC')


def pdf(case_id):
    with store.connect() as con:
        row = con.execute('SELECT latest_pdf FROM coverage_cases WHERE case_id = ?', [case_id]).fetchone()
    return bytes(row[0]) if row and row[0] is not None else None
