# Insurance verification workflow. Every change to a patient's coverage_type in the daily roster needs a
# Health Insurance Change Form (the app makes the person saving the change fill one out or upload one before
# anything is saved), and becomes a case for the Insurance Verifier:
#   awaiting_verification -> verified                       (the pipeline is rerun and the submitter told)
#                         -> returned (Correction needed / Unable to verify, with a reason from REASONS)
#   returned -> awaiting_verification                       (resubmitted: what was fixed, maybe a new form)
#   awaiting_verification / returned -> cancelled           (the roster change it was for was rejected or withdrawn
#                                                            on Approvals, so there is nothing left to verify)
# A case is one coverage change: patient, old and new coverage, and the first day with the new coverage.
# Its log (coverage_case_events) keeps every submission, decision with its reason, resubmission and rerun.
# A patient whose coverage has changed more than once is marked on the case and in the verifier's notice.
# Notifications are kept in DuckDB too, addressed to a person (the submitter) or a role (the verifiers).
# Until a case is verified, the pipeline holds the patient's rows with the new coverage (rule coverage_unverified,
# see daily_inputs.unverified_coverage_rows): they stay in the roster but out of bronze, gold and the coverage
# history. Verifying the case and rerunning the pipeline releases them. Tables are created in store.py.
from datetime import datetime

import pandas as pd

import store
from store import parse_csv, batch_date
import changes

COVERAGE = {'Medicare', 'Medicaid', 'Commercial'}
# Why a verifier didn't approve a change, so the submitter knows what to fix.
REASONS = [
    'Form incomplete: required fields are missing',
    'Coverage type on the form does not match the change',
    'Effective date on the form does not match the date of the change',
    'Patient details do not match the record (name, date of birth or patient ID)',
    'Supporting documents missing (insurance card or coverage confirmation letter)',
    'Member / policy or group number missing, invalid or unreadable',
    'Insurer could not confirm the coverage',
    'Coverage in the roster is wrong (the data needs correcting)',
    'Other (explained in the notes)',
]
DECISIONS = ['Verified', 'Correction needed', 'Unable to verify']
STATUS_LABEL = {'awaiting_verification': 'Waiting for verification', 'verified': 'Verified',
                'returned': 'Sent back for correction', 'cancelled': 'Cancelled: roster change not approved'}
# A case in one of these is finished: nothing to verify, and it holds no rows.
CLOSED = ('verified', 'cancelled')


def _norm(v):
    return '' if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def key(c):
    return (str(c['patient_id']), str(c['old_value']), str(c['new_value']), str(c['changed_on']))


# Coverage changes a set of roster saves would make: [(item index, change)], change = {patient_id, old_value,
# new_value, changed_on, old_value_last_seen, birth_date, facility_id}. items: [(kind, payload)] for
# write_day / save_day. A row's coverage is compared with that patient's row on the same day as stored (an
# edit), or else with their most recent earlier day; days saved together are compared in date order, each with
# the ones before it, as they will be once saved. A new patient, or a blank or invalid coverage, is no change.
# When the stored day holds the patient more than once with different coverages (a duplicate), keeping one copy
# is not an edit of that day: it is compared with the patient's earlier days, so a new patient's duplicate needs
# no form, and a patient who already had coverage needs one only if the copy kept differs from it.
def detect(items):
    stored = store.query("SELECT batch_date, patient_id, coverage_type FROM daily_patients WHERE batch_date <> 'MISSING' "
                         'ORDER BY batch_date, row_num')
    by_date, seen_covs = {}, {}
    for d, pid, cov in stored.itertuples(index=False):
        by_date.setdefault(d, {}).setdefault(_norm(pid), _norm(cov))
        seen_covs.setdefault((d, _norm(pid)), set()).add(_norm(cov))
    for (d, pid), covs in seen_covs.items():
        if len(covs) > 1:
            del by_date[d][pid]
    order = []
    for i, (kind, p) in enumerate(items):
        if kind not in ('write_day', 'save_day'):
            continue
        df, _ = parse_csv(p['raw'])
        if 'patient_id' not in df.columns or 'coverage_type' not in df.columns:
            continue
        order.append((batch_date(df), i, df))
    out = []
    for date, i, df in sorted(order, key=lambda t: t[0]):
        current = by_date.get(date, {})
        rows = {}
        for _, r in df.iterrows():
            pid, cov = _norm(r.get('patient_id')), _norm(r.get('coverage_type'))
            if not pid or pid in rows:
                continue
            rows[pid] = cov
            if cov not in COVERAGE:
                continue
            if pid in current:
                ref, seen = current[pid], date
            else:
                earlier = [d for d in by_date if d < date and pid in by_date[d]]
                ref, seen = (by_date[max(earlier)][pid], max(earlier)) if earlier else (None, None)
            if ref and ref in COVERAGE and ref != cov:
                out.append((i, {'patient_id': pid, 'old_value': ref, 'new_value': cov, 'changed_on': date,
                                'old_value_last_seen': seen, 'birth_date': _norm(r.get('birth_date')),
                                'facility_id': _norm(r.get('facility_id'))}))
        by_date[date] = rows
    return out


# The coverage already recorded for a patient before a date: their value on the latest earlier day where it is
# unambiguous, as (coverage, that day), or None for a patient with no earlier day (new). A day holding the patient
# more than once with different coverages (an unresolved duplicate) is skipped. This is the value detect()
# compares a duplicate's kept copy with: keeping a copy that differs from it needs a coverage form.
def recorded_coverage(pid, date):
    df = store.query("SELECT batch_date, coverage_type FROM daily_patients WHERE trim(patient_id) = ? AND batch_date < ? "
                     "AND batch_date <> 'MISSING'", [_norm(pid), date])
    for d, covs in sorted(df.groupby('batch_date')['coverage_type'], key=lambda t: t[0], reverse=True):
        found = {_norm(c) for c in covs}
        if len(found) == 1:
            return found.pop(), d
    return None


# A roster change that was rejected or withdrawn on Approvals was never saved, so the coverage cases sent with it
# have nothing left to verify: each one still open is cancelled (it holds no rows and leaves the verifier's queue)
# and its submitter is told. A case already verified is left as it is, with the outcome added to its log.
# Returns the cancelled case IDs.
def cancel_for_request(request_id, user, outcome):
    linked = cases('WHERE request_id = ?', [request_id])
    done = []
    with store.connect() as con:
        for c in linked.to_dict('records'):
            note = f'roster change {request_id} was {outcome}, so this coverage change was never saved'
            if c['status'] in CLOSED:
                _event(con, c['case_id'], user, f'request {outcome}', c['status'], detail=note)
                continue
            con.execute("UPDATE coverage_cases SET status = 'cancelled', updated_at = ? WHERE case_id = ?",
                        [datetime.now(), c['case_id']])
            _event(con, c['case_id'], user, 'cancelled', 'cancelled', detail=note)
            done.append(c['case_id'])
    for cid in done:
        c = linked[linked['case_id'] == cid].iloc[0]
        notify(f'{cid} cancelled: {note}.', cid, to_user=c['created_by'])
        notify(f'{cid} cancelled: {note}. Nothing to verify.', cid, to_role='verifier')
    return done


# ---------------------------------------------------------------- notifications
def notify(message, case_id=None, to_user=None, to_role=None):
    with store.connect() as con:
        con.execute('INSERT INTO notifications VALUES (?, ?, ?, ?, ?, ?, NULL)',
                    [f'N_{datetime.now():%Y%m%d_%H%M%S_%f}', to_user, to_role, case_id, message, datetime.now()])


def notifications(user, unread_only=False):
    return store.query('SELECT * FROM notifications WHERE (to_user = ? OR to_role = ?)'
                       + (' AND read_at IS NULL' if unread_only else '') + ' ORDER BY created_at DESC',
                       [user['username'], user['role']])


def mark_read(user):
    with store.connect() as con:
        con.execute('UPDATE notifications SET read_at = ? WHERE read_at IS NULL AND (to_user = ? OR to_role = ?)',
                    [datetime.now(), user['username'], user['role']])


# ---------------------------------------------------------------- cases
def _event(con, case_id, user, event, status, reason='', detail='', form_id=None):
    con.execute('INSERT INTO coverage_case_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [case_id, datetime.now(), user['username'], user['name'], user['role'], event, status, reason, detail,
                 form_id])


def cases(where='', params=()):
    return store.query(f'SELECT * FROM coverage_cases {where} ORDER BY created_at DESC', list(params))


def get(case_id):
    df = store.query('SELECT * FROM coverage_cases WHERE case_id = ?', [case_id])
    return df.iloc[0].to_dict() if len(df) else None


def log(case_id=None):
    return store.query('SELECT * FROM coverage_case_events' + (' WHERE case_id = ?' if case_id else '')
                       + ' ORDER BY event_at', [case_id] if case_id else [])


# How many different coverage changes the patient has: in the stored days (held rows included) and in cases.
def change_count(pid):
    found = {key(c) for c in changes.build(None, ['coverage_type'], trusted_only=False).to_dict('records')
             if c['patient_id'] == pid}
    found |= {key(c) for c in cases("WHERE patient_id = ? AND status <> 'cancelled'", [pid]).to_dict('records')}
    return len(found)


# A coverage change with its form, sent to the verifiers. A change that already has an open case gets the new
# form added to that case instead. request_id: the change is still waiting for maker/checker approval.
def submit(change, form_id, user, request_id=None):
    open_ = cases("WHERE patient_id = ? AND old_value = ? AND new_value = ? AND changed_on = ? "
                  "AND status NOT IN ('verified', 'cancelled')",
                  list(key(change)))
    n = change_count(change['patient_id'])
    what = f'{change["patient_id"]}: {change["old_value"]} → {change["new_value"]} on {change["changed_on"]}'
    many = f' ⚠️ {change["patient_id"]}\'s coverage has now changed {n} times: check the whole history.' if n > 1 else ''
    pending = f' The roster change is waiting for approval ({request_id}).' if request_id else ''
    now = datetime.now()
    with store.connect() as con:
        if len(open_):
            case_id = open_.iloc[0]['case_id']
            con.execute("UPDATE coverage_cases SET status = 'awaiting_verification', updated_at = ?, change_count = ?, "
                        'multiple_changes = ? WHERE case_id = ?', [now, n, n > 1, case_id])
            _event(con, case_id, user, 'form added', 'awaiting_verification', detail='another form for the same change',
                   form_id=form_id)
        else:
            case_id = store.new_case_id(con, change['patient_id'], change['changed_on'])
            con.execute('INSERT INTO coverage_cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        [case_id, change['patient_id'], change['old_value'], change['new_value'], change['changed_on'],
                         'awaiting_verification', n > 1, n, user['username'], user['name'], user['role'], now, now,
                         request_id])
            _event(con, case_id, user, 'submitted', 'awaiting_verification', detail=f'coverage change {what}' + pending,
                   form_id=form_id)
    notify(f'📋 Coverage change to verify ({case_id}): {what}, submitted by {user["name"]}.{many}{pending}',
           case_id, to_role='verifier')
    return case_id


# Raises ValueError unless this user may record this decision: someone other than the submitter, on a case
# waiting for verification; anything but Verified needs a reason from REASONS (and notes for "Other").
def check_decision(case_id, user, decision, reason='', notes=''):
    c = get(case_id)
    if c is None or c['status'] != 'awaiting_verification':
        raise ValueError(f'{case_id} is not waiting for verification.')
    if user['username'] == c['created_by']:
        raise ValueError('You submitted this change, so someone else has to verify it.')
    if decision not in DECISIONS:
        raise ValueError(f'Choose one of: {", ".join(DECISIONS)}.')
    if decision != 'Verified' and reason not in REASONS:
        raise ValueError('Choose the reason it is not approved, so the submitter knows what to fix.')
    if reason.startswith('Other') and not (notes or '').strip():
        raise ValueError('Explain the reason in the notes.')
    return c


# The verifier's decision, after check_decision. form_id: the copy of the form with section 5 filled in.
def decide(case_id, user, decision, reason='', notes='', form_id=None):
    c = check_decision(case_id, user, decision, reason, notes)
    status = 'verified' if decision == 'Verified' else 'returned'
    with store.connect() as con:
        con.execute('UPDATE coverage_cases SET status = ?, updated_at = ? WHERE case_id = ?', [status, datetime.now(), case_id])
        _event(con, case_id, user, decision.lower(), status, reason if decision != 'Verified' else '',
               (notes or '').strip(), form_id)
    what = f'{c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on {c["changed_on"]}'
    if decision == 'Verified':   # the core schema's matching patient-details review is accepted (core_sync.py)
        import core_sync
        core_sync.coverage_verified(c['patient_id'], c['new_value'])
    if decision != 'Verified':
        notify(f'↩️ Not approved ({case_id}, {decision}): {what}. Reason: {reason}.'
               + (f' Notes: {notes.strip()}.' if (notes or '').strip() else '')
               + ' Fix it and send it back on Insurance changes.', case_id, to_user=c['created_by'])
    return c


# After a verified case: record the pipeline rerun and tell the submitter.
def verified_and_rerun(case_id, user, run_status, blocked=''):
    c = get(case_id)
    what = f'{c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on {c["changed_on"]}'
    with store.connect() as con:
        _event(con, case_id, user, 'pipeline rerun' if not blocked else 'pipeline not rerun', c['status'],
               detail=f'pipeline finished {run_status}' if not blocked else f'blocked by {blocked}')
    notify(f'✅ Verified ({case_id}): {what}, by {user["name"]}. '
           + (f'The pipeline has been rerun ({run_status}): the new coverage is now used.' if not blocked else
              f'The pipeline could not be rerun (blocked by {blocked}); an Admin has to fix that first.'),
           case_id, to_user=c['created_by'])


# The submitter sends a returned case back, saying what they fixed (and maybe with a corrected form).
def resubmit(case_id, user, fixed, form_id=None):
    c = get(case_id)
    if c is None or c['status'] != 'returned':
        raise ValueError(f'{case_id} has not been sent back for correction.')
    if not (fixed or '').strip():
        raise ValueError('Say what you fixed.')
    last = log(case_id)
    last = last[last['event'].isin(['correction needed', 'unable to verify'])].iloc[-1]
    with store.connect() as con:
        con.execute("UPDATE coverage_cases SET status = 'awaiting_verification', updated_at = ? WHERE case_id = ?",
                    [datetime.now(), case_id])
        _event(con, case_id, user, 'resubmitted', 'awaiting_verification', last['reason'], fixed.strip(), form_id)
    notify(f'🔁 Sent back for verification ({case_id}): {c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on '
           f'{c["changed_on"]}, by {user["name"]}. It was returned for "{last["reason"]}"; fixed: {fixed.strip()}.'
           + (' A corrected form is attached.' if form_id else ''), case_id, to_role='verifier')
