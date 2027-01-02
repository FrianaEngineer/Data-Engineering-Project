# Insurance verification workflow. Every change to a patient's coverage_type in the daily roster needs a
# Health Insurance Change Form (the app asks for it when the change is saved), and becomes a case for the Insurance Verifier:
#   awaiting_verification -> verified                       (the pipeline is rerun and the submitter told)
#                         -> returned (Correction needed / Unable to verify, with a reason from REASONS)
#   returned -> awaiting_verification                       (resubmitted: what was fixed, maybe a new form)
#   form_needed -> awaiting_verification                    (the form was added)
#   awaiting_verification / returned -> cancelled           (the roster change it was for was rejected or withdrawn
#                                                            on Approvals, so there is nothing left to verify)
# A case is one coverage change: patient, old and new coverage, and the first day with the new coverage.
# It is one row: who sent it, who verified it, the newest time of each step (sent, sent back with the reason, sent again,
# verified, pipeline rerun, cancelled), how many times it was sent back, and the newest form. log() lists those steps.
# A change saved before its form is ready is a 'form_needed' case: its row is held like any unverified one, and the case goes
# to the verifier once the form is added. It is cancelled by itself when the coverage is corrected instead.
# A form stored before cases existed can have a 'draft' case: nobody sent it, so nothing waits on it.
# A patient whose coverage has changed more than once is marked on the case and in the verifier's notice.
# Notifications are kept in DuckDB too, addressed to a person (the submitter) or a role (the verifiers).
# Until a case is verified, the pipeline holds the patient's rows with the new coverage (rule coverage_unverified,
# see daily_inputs.unverified_coverage_rows): they stay in the roster but out of bronze, gold and the coverage
# history. Verifying the case and rerunning the pipeline releases them. Tables are created in store.py.
from datetime import datetime

import pandas as pd

import coverage_forms, entry_checks, store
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
                'returned': 'Sent back for correction', 'cancelled': 'Cancelled: change not made', 'form_needed': 'Insurance form needed', 'draft': 'Form only, never sent'}
# A case in one of these is finished: nothing to verify, and it holds no rows.
CLOSED = ('verified', 'cancelled', 'draft')


IDENTITY_RULES = {'possible_patient_id_mixup', 'sex_changed', 'birth_date_changed'}


# Stored rows the latest run holds because they may be another patient's, as {(date, patient_id)}. Their coverage says
# nothing about the patient, so it is never the coverage a change is measured from.
def _maybe_another():
    held = ((store.latest_run() or {}).get('review') or {}).get('held_rows', [])
    return {(r['batch_date'], _norm(r['patient_id'])) for r in held if IDENTITY_RULES & set(r['reason'].split('; '))}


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
# A row whose birth date or sex doesn't match the patient's record may be someone else's: it is saved without a form and
# held. Once it is corrected, its coverage is compared with the patient's earlier days, so a change still needs a form.
# A stored change that nobody verified isn't on record yet: a row corrected away from it is compared with the earlier
# days too, so putting back the recorded coverage needs no form.
def detect(items):
    stored = store.query("SELECT batch_date, patient_id, coverage_type FROM stored_rows WHERE batch_date <> 'MISSING' "
                         'ORDER BY batch_date, row_num')
    by_date, seen_covs = {}, {}
    for d, pid, cov in stored.itertuples(index=False):
        by_date.setdefault(d, {}).setdefault(_norm(pid), _norm(cov))
        seen_covs.setdefault((d, _norm(pid)), set()).add(_norm(cov))
    unsure = {k for k, covs in seen_covs.items() if len(covs) > 1} | (_maybe_another() & set(seen_covs))
    for d, pid in unsure:
        del by_date[d][pid]
    listed = cases()
    unverified = {(str(c.changed_on)[:10], _norm(c.patient_id)) for c in listed.itertuples() if c.status != 'verified'} \
        - {(str(c.changed_on)[:10], _norm(c.patient_id)) for c in listed.itertuples() if c.status == 'verified'}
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
        other = {c['pos'] for c in entry_checks.identity_conflicts(df, entry_checks.patient_records(date))} \
            if date != store.MISSING else set()
        for n, (_, r) in enumerate(df.iterrows()):
            pid, cov = _norm(r.get('patient_id')), _norm(r.get('coverage_type'))
            if not pid or pid in rows or n in other:
                continue
            rows[pid] = cov
            if cov not in COVERAGE:
                continue
            if pid in current and (current[pid] == cov or (date, pid) not in unverified):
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
    df = store.query("SELECT batch_date, coverage_type FROM stored_rows WHERE trim(patient_id) = ? AND batch_date < ? "
                     "AND batch_date <> 'MISSING'", [_norm(pid), date])
    unsure = _maybe_another()
    df = df[~df['batch_date'].isin([d for d, other in unsure if other == _norm(pid)])]
    for d, covs in sorted(df.groupby('batch_date')['coverage_type'], key=lambda t: t[0], reverse=True):
        found = {_norm(c) for c in covs}
        if len(found) == 1:
            return found.pop(), d
    return None


# Accepting a held row that may be another patient's also accepts its coverage. When that differs from the coverage on
# record and no case was sent for it, this says what to do first; '' when the row can be accepted.
def coverage_to_send(pid, date, cov):
    rec = recorded_coverage(pid, date)
    if not rec or rec[0] not in COVERAGE or _norm(cov) not in COVERAGE or rec[0] == _norm(cov):
        return ''
    sent = cases("WHERE patient_id = ? AND new_value = ? AND changed_on <= ? AND status NOT IN ('cancelled', 'draft')",
                 [_norm(pid), _norm(cov), date])
    return '' if len(sent) else (f'This row also changes {pid}\'s coverage from {rec[0]} to {_norm(cov)}. Send the insurance change '
                                 'form for it first (Insurance changes → Submit a form), or correct the coverage.')


# A roster change that was rejected or withdrawn on Approvals was never saved, so the coverage cases sent with it
# have nothing left to verify: each one still open is cancelled (it holds no rows and leaves the verifier's queue)
# and its submitter is told. A case already verified is left as it is (the request itself keeps its outcome).
# Returns the cancelled case IDs.
def cancel_for_request(request_id, user, outcome):
    linked = cases('WHERE request_id = ?', [request_id])
    done = []
    with store.connect() as con:
        for c in linked.to_dict('records'):
            note = f'roster change {request_id} was {outcome}, so this coverage change was never saved'
            if c['status'] in CLOSED:
                continue
            now = datetime.now()
            _set(con, c['case_id'], status='cancelled', updated_at=now, cancelled_at=now, cancelled_name=user['name'])
            done.append(c['case_id'])
    for cid in done:
        c = linked[linked['case_id'] == cid].iloc[0]
        notify(f'{cid} cancelled: {note}.', cid, to_user=c['submitted_by'])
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
def _set(con, case_id, **changes):
    con.execute(f'UPDATE coverage_cases SET {", ".join(f"{c} = ?" for c in changes)} WHERE case_id = ?',
                [*changes.values(), case_id])
    if 'status' in changes:
        _latest_case(con, con.one('SELECT patient_id FROM coverage_cases WHERE case_id = ?', [case_id]))


# core.patient_master shows the status of each patient's latest case.
def _latest_case(con, patient_id):
    store.patient_master.work(con, [patient_id])


# Every column but the PDF itself, which coverage_forms.pdf reads.
COLUMNS = ', '.join(['case_id', 'patient_id', 'old_value', 'new_value', 'changed_on', 'status', 'multiple_changes', 'change_count',
                     'submitted_by', 'submitted_name', 'submitted_role', 'submitted_at', 'updated_at', 'request_id']
                    + [c for c, _ in store.storage_merge.CASE_COLUMNS if c != 'latest_pdf'])


def cases(where='', params=()):
    return store.query(f'SELECT {COLUMNS} FROM coverage_cases {where} ORDER BY submitted_at DESC', list(params))


def get(case_id):
    df = store.query(f'SELECT {COLUMNS} FROM coverage_cases WHERE case_id = ?', [case_id])
    return df.iloc[0].to_dict() if len(df) else None


# The steps of one case, or of every case, oldest first, read from the case's own dated columns. A step that happened
# more than once is listed at its newest time.
LOG_COLUMNS = ['case_id', 'event_at', 'actor', 'actor_name', 'actor_role', 'event', 'status', 'reason', 'detail']


def log(case_id=None):
    out = []
    for c in (cases('WHERE case_id = ?', [case_id]) if case_id else cases()).to_dict('records'):
        c = {k: None if pd.isna(v) else v for k, v in c.items()}
        sender = (c['submitted_by'], c['submitted_name'], c['submitted_role'])
        back, many = c['times_sent_back'] or 0, ''
        if back > 1:
            many = f' (sent back {int(back)} times; this is the last one)'
        first = ('submitted', 'awaiting_verification') if sender[0] else ('form stored', 'draft')
        if c['status'] == 'form_needed':
            first = ('saved without a form', 'form_needed')
        steps = [
            (c['submitted_at'], *sender, *first,
             '', f'coverage change {c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on {c["changed_on"]}'),
            (c['sent_back_at'], c['sent_back_by'], c['sent_back_name'], None, c['sent_back_decision'], 'returned',
             c['sent_back_reason'], (c['sent_back_notes'] or '') + many),
            (c['resubmitted_at'], *sender, 'resubmitted', 'awaiting_verification', '', c['resubmitted_note']),
            (c['verified_at'], c['verified_by'], c['verified_name'], None, 'verified', 'verified', '', ''),
            (c['rerun_at'], c['verified_by'], c['verified_name'], None,
             'pipeline not rerun' if (c['rerun_result'] or '').startswith('blocked') else 'pipeline rerun', 'verified', '',
             c['rerun_result']),
            (c['cancelled_at'], None, c['cancelled_name'], None, 'cancelled', 'cancelled', '',
             f'the roster change it was for ({c["request_id"]}) was not approved' if c['request_id'] else
             'the coverage was corrected, so no form is needed')]
        out += [(c['case_id'], *s) for s in steps if s[0] is not None]
    return pd.DataFrame(out, columns=LOG_COLUMNS).sort_values('event_at', kind='stable').reset_index(drop=True)


# How many different coverage changes the patient has: in the stored days (held rows included) and in cases.
def change_count(pid):
    found = {key(c) for c in changes.build(None, ['coverage_type'], trusted_only=False).to_dict('records')
             if c['patient_id'] == pid}
    found |= {key(c) for c in cases("WHERE patient_id = ? AND status <> 'cancelled'", [pid]).to_dict('records')}
    return len(found)


# A coverage change with its form (coverage_forms.check, or None), sent to the verifiers. A change that already has an
# open case gets the new form on that case instead, in the place of the one before. request_id: the change is still waiting for maker/checker approval.
# later: the form isn't ready. The row is held, and the verifier hears of it once the form is added.
def submit(change, form, user, request_id=None, later=False):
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
            if later:
                return case_id          # already held, by a case that is further on
            _set(con, case_id, status='awaiting_verification', updated_at=now, change_count=n, multiple_changes=n > 1)
            if open_.iloc[0]['status'] == 'form_needed':
                _set(con, case_id, submitted_by=user['username'], submitted_name=user['name'], submitted_role=user['role'],
                     submitted_at=now)
            elif open_.iloc[0]['status'] == 'draft':
                _set(con, case_id, submitted_by=user['username'], submitted_name=user['name'], submitted_role=user['role'],
                     submitted_at=now, request_id=request_id)
            elif open_.iloc[0]['status'] == 'returned':
                _set(con, case_id, resubmitted_at=now, resubmitted_note='another form for the same change')
        else:
            case_id = store.new_case_id(con, change['patient_id'], change['changed_on'])
            con.execute('INSERT INTO coverage_cases (case_id, patient_id, old_value, new_value, changed_on, status, '
                        'multiple_changes, change_count, submitted_by, submitted_name, submitted_role, submitted_at, updated_at, '
                        'request_id, old_value_last_seen, times_sent_back) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)',
                        [case_id, change['patient_id'], change['old_value'], change['new_value'], change['changed_on'],
                         'form_needed' if later else 'awaiting_verification', n > 1, n, user['username'], user['name'], user['role'], now, now,
                         request_id, change.get('old_value_last_seen')])
            _latest_case(con, change['patient_id'])
        if form:
            coverage_forms.attach(con, case_id, form)
    if later:
        return case_id
    notify(f'📋 Coverage change to verify ({case_id}): {what}, submitted by {user["name"]}.{many}{pending}',
           case_id, to_role='verifier')
    return case_id


# A change saved without its form, whose row no longer has the new coverage, has nothing left to send: cancel its case. One whose
# roster change still waits for approval is left. Called after each pipeline run. Returns the cancelled case IDs.
def drop_unneeded():
    done = []
    with store.connect() as con:
        for cid, pid, new, day in con.rows(
                "SELECT case_id, patient_id, new_value, changed_on FROM coverage_cases WHERE status = 'form_needed' AND "
                "(request_id IS NULL OR request_id NOT IN (SELECT request_id FROM change_requests WHERE status = 'pending'))"):
            if not con.one('SELECT count(*) FROM stored_rows WHERE trim(patient_id) = ? AND batch_date = ? AND '
                           'trim(coverage_type) = ?', [pid, day, new]):
                now = datetime.now()
                _set(con, cid, status='cancelled', updated_at=now, cancelled_at=now, cancelled_name='the app', request_id=None)
                done.append(cid)
    return done


# Raises ValueError unless this user may record this decision: someone other than the submitter, on a case
# waiting for verification; anything but Verified needs a reason from REASONS (and notes for "Other").
def check_decision(case_id, user, decision, reason='', notes=''):
    c = get(case_id)
    if c is None or c['status'] != 'awaiting_verification':
        raise ValueError(f'{case_id} is not waiting for verification.')
    if user['username'] == c['submitted_by']:
        raise ValueError('You submitted this change, so someone else has to verify it.')
    if decision not in DECISIONS:
        raise ValueError(f'Choose one of: {", ".join(DECISIONS)}.')
    if decision != 'Verified' and reason not in REASONS:
        raise ValueError('Choose the reason it is not approved, so the submitter knows what to fix.')
    if reason.startswith('Other') and not (notes or '').strip():
        raise ValueError('Explain the reason in the notes.')
    return c


# The verifier's decision, after check_decision. form: the copy of the form with section 5 filled in, or None.
def decide(case_id, user, decision, reason='', notes='', form=None):
    c = check_decision(case_id, user, decision, reason, notes)
    status = 'verified' if decision == 'Verified' else 'returned'
    with store.connect() as con:
        now = datetime.now()
        _set(con, case_id, status=status, updated_at=now)
        if status == 'verified':
            _set(con, case_id, verified_at=now, verified_by=user['username'], verified_name=user['name'])
        else:
            _set(con, case_id, sent_back_at=now, sent_back_by=user['username'], sent_back_name=user['name'],
                 sent_back_decision=decision.lower(), sent_back_reason=reason, sent_back_notes=(notes or '').strip(),
                 times_sent_back=(0 if pd.isna(c['times_sent_back']) else int(c['times_sent_back'])) + 1)
        if form:
            coverage_forms.attach(con, case_id, form, copy=True)
    what = f'{c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on {c["changed_on"]}'
    if decision == 'Verified':   # the core schema's matching patient-details review is accepted (core_sync.py)
        import core_sync
        core_sync.coverage_verified(c['patient_id'], c['new_value'])
    if decision != 'Verified':
        notify(f'↩️ Not approved ({case_id}, {decision}): {what}. Reason: {reason}.'
               + (f' Notes: {notes.strip()}.' if (notes or '').strip() else '')
               + ' Fix it and send it back on Insurance changes.', case_id, to_user=c['submitted_by'])
    return c


# After a verified case: record the pipeline rerun and tell the submitter.
def verified_and_rerun(case_id, user, run_status, blocked=''):
    c = get(case_id)
    what = f'{c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on {c["changed_on"]}'
    with store.connect() as con:
        _set(con, case_id, rerun_at=datetime.now(),
             rerun_result=f'pipeline finished {run_status}' if not blocked else f'blocked by {blocked}')
    notify(f'✅ Verified ({case_id}): {what}, by {user["name"]}. '
           + (f'The pipeline has been rerun ({run_status}): the new coverage is now used.' if not blocked else
              f'The pipeline could not be rerun (blocked by {blocked}); an Admin has to fix that first.'),
           case_id, to_user=c['submitted_by'])


# The submitter sends a returned case back, saying what they fixed (and maybe with a corrected form).
def resubmit(case_id, user, fixed, form=None):
    c = get(case_id)
    if c is None or c['status'] != 'returned':
        raise ValueError(f'{case_id} has not been sent back for correction.')
    if not (fixed or '').strip():
        raise ValueError('Say what you fixed.')
    with store.connect() as con:
        now = datetime.now()
        _set(con, case_id, status='awaiting_verification', updated_at=now, resubmitted_at=now, resubmitted_note=fixed.strip())
        if form:
            coverage_forms.attach(con, case_id, form)
    notify(f'🔁 Sent back for verification ({case_id}): {c["patient_id"]}: {c["old_value"]} → {c["new_value"]} on '
           f'{c["changed_on"]}, by {user["name"]}. It was returned for "{c["sent_back_reason"]}"; fixed: {fixed.strip()}.'
           + (' A corrected form is attached.' if form else ''), case_id, to_role='verifier')
