# Turns a run's held rows (outputs/quarantine.csv) and human-review flags (outputs/human_review.csv)
# into one list of patient issues for the "Rows to review" tab: each (patient, date, rule) once, with a
# plain-language explanation and what to correct. Only reads the run record; the files are not changed.
# coverage_history.py's patient-level coverage issue (coverage_changed_multiple_times in its audit trail) is added too:
# intake only catches a flip and flip back on consecutive days, so coverage that changed more than once over
# a longer span is raised only there. Its date is ALL_DAYS, since it is about the patient's whole history.
from pathlib import Path
import re

# human_review.csv names a duplicate 'duplicated'; quarantine.csv calls the same problem 'duplicate_patient_id'.
SAME_RULE = {'duplicated': 'duplicate_patient_id'}
LABEL = {'sex': 'sex', 'birth_date': 'birth date', 'region': 'region', 'coverage_type': 'coverage',
         'extract_date': 'extract date', 'patient_id': 'patient ID', 'facility_id': 'facility', 'admission_type': 'admission type'}
VALUE_COLUMNS = ['birth_date', 'sex', 'region', 'coverage_type', 'extract_date']
ALL_DAYS = 'all days'
# coverage_history.py rules that intake never raises; its per-day rules repeat intake's and are already tracked from there.
SCD_RULES = {'coverage_changed_multiple_times'}


def short_paths(text):
    return re.sub(r'data/fixtures/(day\d+_patients\.csv)', r'\1', str(text))


# The part of a detail about one column (a row held for several reasons has them joined with '; '),
# without the trailing ' in dayN_patients.csv'.
def _part(detail, col):
    parts = [p for p in detail.split('; ') if p.startswith(col)] or [detail]
    return re.sub(r',? in day\d+_patients\.csv$', '', parts[0])


def _change(detail, col):
    m = re.search(rf'{col} (\S+) -> (\S+)', detail)
    return m.groups() if m else (None, None)


def _basis(detail):
    m = re.search(r'last trusted (?:row|record)(?: dated| on) (\d{4}-\d{2}-\d{2})', detail)
    if m:
        back = 'they came back after an absence' if 'absence' in detail else "the day before's row was held"
        return f'their last trusted record ({m.group(1)}; {back})'
    return "the previous day's record"


# (explanation, what to correct) for one issue.
def describe(rule, detail, pid, date, file, values):
    d = short_paths(detail)
    f = file or 'the day file'
    if rule in ('sex_changed', 'birth_date_changed'):
        col = 'sex' if rule == 'sex_changed' else 'birth_date'
        old, new = _change(d, col)
        label = LABEL[col]
        return (f'{pid}\'s {label} is **{new}** in the {date} file, but {_basis(d)} says **{old}**.',
                f'If {old} is right, change {label} to {old} for {pid} in {f}. If {new} is right, the earlier '
                f'records are wrong: correct them so every day agrees.')
    if rule == 'possible_patient_id_mixup':
        if d.startswith('Patient '):
            return (d.replace('. Check whether', '.\n\nCheck whether'),
                    f'Confirm who this row describes. If it is a different person, give it the right patient ID in {f}; '
                    f'if it was a typo, correct sex and birth date for {pid}.')
        return (d, f'Confirm who this row describes and fix the patient ID or the values in {f}.')
    if rule == 'coverage_reverted':
        return (f'{pid}\'s coverage flipped and flipped back: {d.split(" for ")[0]}.',
                f'Confirm which coverage is right and correct the day that is wrong (this one is {f}).')
    if rule == 'duplicate_patient_id':
        return (f'{pid} appears more than once in the {date} file, so none of the copies is used: {_part(d, "patient_id")}.',
                f'Keep the one correct row for {pid} in {f} and delete the other copies.')
    if rule.startswith(('missing_', 'invalid_')):
        col = rule.split('_', 1)[1]
        label = LABEL.get(col, col)
        if rule.startswith('missing_'):
            return (f'{pid}\'s {label} is blank in the {date} file.', f'Fill in {label} for {pid} in {f}.')
        return (f'{pid}\'s {label} is not a valid value: {_part(d, col)}.', f'Correct {label} for {pid} in {f}.')
    if rule == 'batch_date_mismatch':
        return (f'{pid}\'s row has a different extract date than the rest of the {date} file. {d}',
                f'Move the row to the right day file, or set its extract date to {date} in {f}.')
    if rule == 'previous_row_quarantined':
        trusted = re.search(r'match the last trusted row on (\S+)', d)
        return ('The day before was held, so this row could not be compared with it. It was checked on its own'
                + (f' and its sex and birth date match the last trusted record ({trusted.group(1)})' if trusted else '')
                + ', so it was **released**.',
                'Nothing to change in this row. Resolve the held row from the day before.')
    if rule == 'coverage_unverified':
        m = re.search(r'coverage_type (\S+) -> (\S+) for \S+ from (\S+) is waiting for verification \((\S+)\)', d)
        what = f'**{m.group(1)} → {m.group(2)}** from {m.group(3)} ({m.group(4)})' if m else 'change'
        return (f'{pid}\'s coverage {what} is waiting for the Insurance Verifier, so this row is held: it is kept out of '
                'bronze, gold and the coverage history until the change is verified.',
                'If its insurance form isn\'t in yet, add it on Insurance changes. The Insurance Verifier then verifies it, or sends it back with a '
                'reason to fix; the row is released when it is verified and the pipeline reruns.')
    if rule == 're-added':
        return (f'{pid} was discharged and is back the very next day. {d}',
                'Check whether a day of data is missing for this patient or it is a real readmission. Nothing is held.')
    if rule == 'malformed_row':
        return (f'A row in the {date} file has the wrong number of fields, so it can\'t be read. {d}',
                f'Re-enter the row in {f} with every column filled in.')
    if rule == 'batch_rejected':
        return (d, f'Fix the problem named above in {f}; the whole day is held until then.')
    if rule == 'coverage_changed_multiple_times':
        return (f'{pid}\'s {d}. Coverage history can\'t be trusted with more than one unverified change without a '
                f'person checking it, so {pid}\'s coverage periods are kept out of the coverage history (SCD2) and their '
                'admission coverage shows MISSING, except periods that start with a change the Insurance Verifier '
                'verified, which are always kept. Bronze and gold admissions are not affected.',
                f'Send {pid}\'s coverage changes to the Insurance Verifier (Insurance changes → Submit a form) to have them '
                'verified, or correct the days that are wrong (Daily patients → View / edit a day); then run the pipeline '
                'again.')
    return (d, 'See the audit trail for details.')


# Short names for the review table's Issue column; any other rule is shown with its underscores as spaces.
ISSUE_LABEL = {'possible_patient_id_mixup': 'Possible patient ID mix-up', 'sex_changed': 'Sex changed',
               'birth_date_changed': 'Birth date changed', 'duplicate_patient_id': 'Duplicate patient ID',
               'coverage_unverified': 'Coverage change unverified', 'coverage_reverted': 'Coverage flipped back',
               'previous_row_quarantined': 'Previous day held', 're-added': 'Back the day after discharge',
               'batch_date_mismatch': 'Extract date mismatch', 'malformed_row': 'Malformed row',
               'batch_rejected': 'Whole day rejected',
               'coverage_changed_multiple_times': 'Coverage changed more than once'}
NO_TRUSTED = 'No last trusted record'


def issue_label(rule):
    return ISSUE_LABEL.get(rule, str(rule).replace('_', ' ').capitalize())


# One row per field an issue is about: (field, last trusted date, last trusted value, incoming value), read from
# the issue's own detail and held-row values only, so another patient in the same day file never shows up here.
# A trusted value comes from the detail; when intake compared with the day before (no other date named), the
# trusted date is the previous day file's date. A check that looked at the row on its own gives NO_TRUSTED.
def comparison(i, files_by_date):
    d = short_paths(' | '.join(i['details']))
    vals = i['values'][0] if i['values'] else {}
    earlier = [x for x in files_by_date if x < i['date']] if i['date'] != ALL_DAYS else []
    named = re.search(r'last trusted (?:row|record)(?: dated| on) (\d{4}-\d{2}-\d{2})', d)
    since = named.group(1) if named else (max(earlier) if earlier else NO_TRUSTED)

    def incoming(col):
        v = vals.get(col)
        return '(blank)' if v == '' else (v if v is not None else '—')

    rule = i['rule']
    if rule == 'possible_patient_id_mixup':
        sex = re.search(r'Sex: (\S+) → (\S+?)\.', d)
        birth = re.search(r'Birth date: (\S+) → (\S+?)\.', d)
        rows = [('Sex', since, *sex.groups()) if sex else ('Sex', since, '—', incoming('sex')),
                ('Birth date', since, *birth.groups()) if birth else ('Birth date', since, '—', incoming('birth_date'))]
        return rows
    if rule in ('sex_changed', 'birth_date_changed'):
        col = 'sex' if rule == 'sex_changed' else 'birth_date'
        old, new = _change(d, col)
        return [(LABEL[col].capitalize(), since, old or '—', new or incoming(col))]
    if rule == 'coverage_unverified':
        m = re.search(r'coverage_type (\S+) -> (\S+)', d)
        return [('Coverage', since, *(m.groups() if m else ('—', incoming('coverage_type'))))]
    if rule == 'previous_row_quarantined':
        m = re.search(r'match the last trusted row on (\S+)', d)
        return [('Sex, birth date', m.group(1) if m else NO_TRUSTED, 'Same as incoming' if m else '—', 'Released')]
    if rule == 're-added':
        m = re.search(r'discharged on (\S+);', d)
        return [('Patient status', m.group(1) if m else NO_TRUSTED, 'Discharged', f'Back on {i["date"]}')]
    if rule == 'duplicate_patient_id':
        return [('Patient ID', NO_TRUSTED, '—', f'{i["patient_id"]} × {max(i["held_copies"], 2)} rows')]
    if rule.startswith(('missing_', 'invalid_')):
        col = rule.split('_', 1)[1]
        return [(LABEL.get(col, col).capitalize(), NO_TRUSTED, '—', incoming(col))]
    if rule == 'coverage_changed_multiple_times':
        return [('Coverage', NO_TRUSTED, '—', 'Changed more than once (all days)')]
    return [('—', NO_TRUSTED, '—', '—')]


def build(review, files_by_date, scd_audit=()):
    held_rows, flags = review.get('held_rows', []), review.get('human_review', [])
    issues = {}

    def add(pid, date, rule, detail, file, held, values=None, source=''):
        key = (pid, date, SAME_RULE.get(rule, rule))
        i = issues.setdefault(key, {'patient_id': pid, 'date': date, 'rule': key[2], 'details': [], 'file': file,
                                    'held': False, 'held_copies': 0, 'values': [], 'sources': set(),
                                    'check': 'scd' if key[2] in SCD_RULES else 'intake'})
        if detail and detail not in i['details']:
            i['details'].append(detail)
        i['file'] = i['file'] or file
        i['held'] |= held
        i['held_copies'] += held
        if values:
            i['values'].append(values)
        i['sources'].add(source)

    flag_details = {(r['patient_id'], r['extract_date'], SAME_RULE.get(r['event'], r['event'])): r['detail'] for r in flags}
    for r in held_rows:
        rules = [x for x in r['reason'].split('; ') if x]
        file = Path(r['source_file']).name
        values = {c: r.get(c, '') for c in VALUE_COLUMNS}
        # A row held for several reasons has their details joined in one field. Use each reason's own
        # human_review detail when there is one; otherwise the joined detail.
        for rule in rules:
            own = flag_details.get((r['patient_id'], r['batch_date'], rule))
            add(r['patient_id'], r['batch_date'], rule, own or r['detail'],
                file, True, values, 'quarantine.csv')
    for r in flags:
        if r['patient_id'] == 'ALL' and r['event'] == 'batch_rejected':
            pid = 'whole day'
        else:
            pid = r['patient_id']
        file = (files_by_date.get(r['extract_date']) or [''])[0]
        add(pid, r['extract_date'], r['event'], r['detail'], file, False, source='human_review.csv')
    for a in scd_audit:
        if a.get('rule') in SCD_RULES:
            add(a['record_key'], ALL_DAYS, a['rule'], a['detail'], '', False, source='scd audit trail')

    out = []
    for i in issues.values():
        detail = ' | '.join(i['details'])
        i['explanation'], i['correction'] = describe(i['rule'], detail, i['patient_id'], i['date'], i['file'], i['values'])
        i['sources'] = sorted(s for s in i['sources'] if s)
        out.append(i)
    return sorted(out, key=lambda i: (i['patient_id'], i['date'], i['rule']))
