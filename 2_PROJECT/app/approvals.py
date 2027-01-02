# Maker/checker for daily roster data. Rows entered today (their run_date is today, whatever date they
# describe) can be added, changed and removed freely. A change that would alter or remove a row entered
# before today, or archive or restore a day holding one, is not saved: it becomes a change request in
# change_requests (created in store.py), and is saved only when a second person approves it: an Admin
# approves a Receptionist's request, an Audit Reviewer approves an Admin's, and nobody approves their own.
# A request keeps the exact change (the day's CSV text, or what to archive or restore), so approving it
# saves exactly what was asked. If the day changed after the request was made, it can't be approved (it
# would overwrite that change): it has to be rejected and asked for again. One request per day can wait at
# a time, and a day with a waiting request can't be saved until it is decided or withdrawn.
# Whether a row was entered before today comes from the stored rows (stored_rows.run_date), never from
# run_date values in the incoming file, so writing today's date into an old row doesn't unlock it.
from collections import Counter
from datetime import datetime
import json, re

import pandas as pd

import store
from store import ENTERED_COLUMNS, parse_csv, batch_date
import auth
import coverage_cases

APPROVER = {'receptionist': 'admin', 'admin': 'auditor'}
KINDS = {'write_day': 'Edit a day', 'save_day': 'Add or replace a day', 'archive_day': 'Archive a day',
         'restore_day': 'Restore an archived day'}


def today():
    return datetime.now().date().isoformat()


def approver_label(role):
    return auth.role_label(APPROVER.get(role))


def _norm(v):
    return '' if v is None else str(v).strip()


# A day's stored rows as (values, run_date), values in ENTERED_COLUMNS order.
def _stored(con, name):
    rows = con.execute(f'SELECT {", ".join(ENTERED_COLUMNS)}, run_date FROM stored_rows WHERE file_name = ? '
                       'ORDER BY row_num', [name]).fetchall()
    out = [(tuple(_norm(v) for v in r[:-1]), _norm(r[-1])) for r in rows]
    df, malformed = parse_csv(store.daily_inputs.text(name, con)) if _day(con, name) else (pd.DataFrame(), [])
    # A malformed row has no run_date to read. It was entered today only if every other row of its day was.
    entered = today() if out and not _locked(out) else ''
    return out + [(_unreadable(f, df.columns), entered) for f in malformed]


# A row with the wrong number of values, as its patient ID and its text, so that correcting or removing one is listed
# and needs approval like any other row.
def _unreadable(fields, columns):
    at = list(columns).index('patient_id') if 'patient_id' in columns else 0
    row = {'patient_id': fields[at] if at < len(fields) else '',
           'admission_type': 'wrong number of values: ' + ','.join(fields).rstrip(',')}
    return tuple(_norm(row.get(c, '')) for c in ENTERED_COLUMNS)


def _incoming(raw, keep_dates=False):
    df, malformed = parse_csv(raw)
    rows = df.reindex(columns=ENTERED_COLUMNS + ['run_date']).fillna('')
    out = [(tuple(_norm(v) for v in r[:-1]), _norm(r[-1])) for r in rows.values.tolist()]
    out += [(_unreadable(f, df.columns), '') for f in malformed]
    # An archived day is restored with its rows' own dates (no run_date: entered on the date they describe).
    return [(v, d or (v[ENTERED_COLUMNS.index('extract_date')] if keep_dates else '')) for v, d in out]


def _locked(rows):
    return [(v, d) for v, d in rows if not d or d < today()]


# True when every locked row is still in the new rows unchanged (a new row with no run_date, or with the
# same run_date, can stand for it).
def _keeps(locked, new):
    pool = list(new)
    for values, d in locked:
        i = next((i for i, (v, nd) in enumerate(pool) if v == values and nd in ('', d)), None)
        if i is None:
            return False
        pool.pop(i)
    return True


def _day(con, name):
    return con.execute('SELECT batch_date, sha256 FROM day_files WHERE file_name = ?', [name]).fetchone()


def _archived(con, archive_id):
    return con.execute('SELECT raw_csv, batch_date, file_name FROM archived_days WHERE archive_id = ? AND kind = \'archived\'',
                       [archive_id]).fetchone()


# Locked rows that can go without approval: the extra copies of a duplicated patient ID when the patient is new
# (on no earlier day), and what is kept of them is copies as stored, unchanged. Removing such a copy fixes the
# duplicate without changing anything anyone relied on. A patient with earlier days still needs approval.
def _free_copies(con, date, before, after):
    i = ENTERED_COLUMNS.index('patient_id')
    free = set()
    for pid, n in Counter(v[i] for v, _ in before).items():
        if n < 2 or not pid:
            continue
        if con.execute("SELECT 1 FROM stored_rows WHERE patient_id = ? AND batch_date < ? AND batch_date <> 'MISSING' "
                       'LIMIT 1', [pid, date]).fetchone():
            continue
        kept = Counter(v for v, _ in after if v[i] == pid)
        if kept and not kept - Counter(v for v, _ in before if v[i] == pid):
            free.add(pid)
    return free


# What a change touches: (dates, {day file: its sha now, or None}, needs approval, rows before, rows after).
def _scope(con, kind, p):
    if kind == 'write_day':
        day = _day(con, p['name'])
        if day is None:
            raise ValueError(f'{p["name"]} is not in the daily inputs')
        before = _stored(con, p['name'])
        after = _incoming(p['raw'])
        dates = {day[0], batch_date(parse_csv(p['raw'])[0])}
        free = _free_copies(con, day[0], before, after)
        locked = [(v, d) for v, d in _locked(before) if v[ENTERED_COLUMNS.index('patient_id')] not in free]
        return dates, {p['name']: day[1]}, not _keeps(locked, after), before, after
    if kind == 'save_day':
        plan = store.plan_day(p['date'])
        name = plan['existing']
        before = _stored(con, name) if name else []
        after = _incoming(p['raw'])
        base = {name: _day(con, name)[1]} if name else {}
        return {p['date']}, base, not _keeps(_locked(before), after), before, after
    if kind == 'archive_day':
        day = _day(con, p['name'])
        if day is None:
            raise ValueError(f'{p["name"]} is not in the daily inputs')
        before = _stored(con, p['name'])
        return {day[0]}, {p['name']: day[1]}, bool(_locked(before)), before, []
    if kind == 'restore_day':
        row = _archived(con, p['archive_id'])
        if row is None:
            raise ValueError(f'no archived day {p["archive_id"]}')
        name = store.plan_day(row[1])['existing']
        before = _stored(con, name) if name else []
        after = _incoming(row[0], keep_dates=True)
        base = {name: _day(con, name)[1]} if name else {}
        base[f'archive:{p["archive_id"]}'] = 'present'
        return {row[1]}, base, bool(_locked(before)) or bool(_locked(after)), before, after
    raise ValueError(f'unknown change {kind}')


def _base_now(con, base):
    now = {}
    for key in base:
        if key.startswith('archive:'):
            now[key] = 'present' if _archived(con, key.split(':', 1)[1]) else None
        else:
            day = _day(con, key)
            now[key] = day[1] if day else None
    return now


# The same checks save_day makes, so a request that could never be saved is refused when it is made.
def _validate(kind, p):
    if kind == 'save_day':
        found = batch_date(parse_csv(p['raw'])[0])
        if found != p['date']:
            raise ValueError(f'the rows are dated {found}, not {p["date"]}; nothing was saved')
        plan = store.plan_day(p['date'])
        if plan['error']:
            raise ValueError(plan['error'])
        if plan['existing'] and not p.get('replace'):
            raise ValueError(f'{p["date"]} is already saved as {plan["existing"]}; tick "replace" to overwrite it')
        if plan['shift'] and not p.get('renumber'):
            raise ValueError(f'{p["date"]} is before day 1; every day would be renumbered by +{plan["shift"]}')


# How many of a stored day's rows were entered before today (changing or removing one needs approval).
def locked_rows(name):
    with store.connect() as con:
        return len(_locked(_stored(con, name)))


def pending_for(date):
    df = store.query("SELECT * FROM change_requests WHERE status = 'pending'")
    return [r for r in df.to_dict('records') if date in json.loads(r['dates'])]


def needs_approval(kind, payload):
    with store.connect() as con:
        return _scope(con, kind, payload)[2]


# The patient part of a request's ID (CASE_<this>_<day's date>): the patient whose rows the request changes, or the
# first of them and how many others ('P001+2': P001 and 2 more), or 'DAY' when no patient's rows change.
# Characters other than letters, digits and '-' are dropped from an ID typed into a row.
def request_patients(before, after):
    changed = row_changes([v for v, _ in before], [v for v, _ in after])
    pids = sorted({p for p in (re.sub(r'[^A-Za-z0-9-]', '', x) for x in changed['patient_id']) if p})
    if not pids:
        return 'DAY'
    return pids[0] + (f'+{len(pids) - 1}' if len(pids) > 1 else '')


# Saves the change now (('saved', what save returns)) when it only touches rows entered today; otherwise
# records a request (('requested', request id)). Raises ValueError for a change that can't be made.
def change(kind, payload, summary, user):
    _validate(kind, payload)
    with store.connect() as con:
        dates, base, approval, before, after = _scope(con, kind, payload)
    waiting = [r for d in dates for r in pending_for(d)]
    if waiting:
        r = waiting[0]
        raise ValueError(f'{", ".join(sorted(dates))} has a change waiting for approval ({r["request_id"]}, requested by '
                         f'{r["requested_name"]}). Wait for it to be decided, or withdraw it on Approvals.')
    if not approval:
        return 'saved', _apply(kind, payload, '')
    if user['role'] not in APPROVER:
        raise ValueError(f'{auth.role_label(user["role"])} can\'t request changes.')
    with store.connect() as con:
        rid = store.new_case_id(con, request_patients(before, after), min(dates))
        con.execute('''INSERT INTO change_requests (request_id, kind, summary, payload, dates, base, requested_by,
                       requested_name, requested_role, requested_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [rid, kind, summary, json.dumps(payload), json.dumps(sorted(dates)), json.dumps(base),
                     user['username'], user['name'], user['role'], datetime.now(), 'pending'])
        store._log(con, 'change requested', ', '.join(sorted(dates)), f'{rid}: {summary}; by {user["name"]} '
                   f'({auth.role_label(user["role"])}), for approval by {approver_label(user["role"])}')
    return 'requested', rid


# Saves the change. The pipeline runs straight after (streamlit_app.changed), and the core takes the rows it lets
# through (core_sync.after_run), so nothing here writes to the core.
def _apply(kind, p, note):
    di = store.daily_inputs
    if kind == 'write_day':
        di.write_day(p['name'], p['raw'], p['source'] + note)
        return p['name']
    if kind == 'save_day':
        return di.save_day(p['raw'], p['date'], p['source'] + note, replace=p.get('replace', False),
                           renumber=p.get('renumber', False))
    if kind == 'archive_day':
        return di.archive_day(p['name'], p['reason'] + note)
    if kind == 'restore_day':
        return di.restore_day(p['archive_id'], replace=p.get('replace', False), renumber=p.get('renumber', False))
    raise ValueError(f'unknown change {kind}')


def get(rid):
    df = store.query('SELECT * FROM change_requests WHERE request_id = ?', [rid])
    return df.iloc[0].to_dict() if len(df) else None


def can_decide(r, user):
    return (r['status'] == 'pending' and user['username'] != r['requested_by']
            and APPROVER.get(r['requested_role']) == user['role'])


def _decide(rid, user, status, note):
    with store.connect() as con:
        con.execute('''UPDATE change_requests SET status = ?, decided_by = ?, decided_name = ?, decided_role = ?,
                       decided_at = ?, note = ? WHERE request_id = ?''',
                    [status, user['username'], user['name'], user['role'], datetime.now(), (note or '').strip(), rid])


# Approve and save the change. Raises ValueError when the user may not approve it or the day changed since.
def approve(rid, user, note=''):
    r = get(rid)
    if r is None or not can_decide(r, user):
        raise ValueError(f'{rid} can\'t be approved by you: a request is approved by '
                         f'{approver_label(r["requested_role"]) if r else "its approver"}, never by the person who made it, '
                         'and only while it is waiting.')
    base = json.loads(r['base'])
    with store.connect() as con:
        if _base_now(con, base) != base:
            raise ValueError(f'The day changed after {rid} was requested, so approving it would overwrite that change. '
                             'Reject it and ask for it again.')
    p = json.loads(r['payload'])
    out = _apply(r['kind'], p, f' · {rid}: requested by {r["requested_name"]}, approved by {user["name"]}')
    _decide(rid, user, 'approved', note)
    with store.connect() as con:
        store._log(con, 'change approved', ', '.join(json.loads(r['dates'])),
                   f'{rid}: {r["summary"]}; requested by {r["requested_name"]}, approved by {user["name"]}'
                   + (f'; {note.strip()}' if (note or '').strip() else ''))
    return out


def reject(rid, user, note):
    r = get(rid)
    if r is None or not can_decide(r, user):
        raise ValueError(f'{rid} can\'t be rejected by you.')
    if not (note or '').strip():
        raise ValueError('Say why it is rejected.')
    _decide(rid, user, 'rejected', note)
    coverage_cases.cancel_for_request(rid, user, 'rejected')
    with store.connect() as con:
        store._log(con, 'change rejected', ', '.join(json.loads(r['dates'])),
                   f'{rid}: {r["summary"]}; requested by {r["requested_name"]}, rejected by {user["name"]}: {note.strip()}')


def withdraw(rid, user):
    r = get(rid)
    if r is None or r['status'] != 'pending' or r['requested_by'] != user['username']:
        raise ValueError(f'{rid} can\'t be withdrawn by you.')
    _decide(rid, user, 'withdrawn', 'withdrawn by the requester')
    coverage_cases.cancel_for_request(rid, user, 'withdrawn')


def requests(where='', params=()):
    return store.query(f'SELECT * FROM change_requests {where} ORDER BY requested_at DESC', list(params))


# What a request would change: the rows it removes and adds (an edited row shows as one of each).
def preview(r):
    p = json.loads(r['payload'])
    with store.connect() as con:
        try:
            _, _, _, before, after = _scope(con, r['kind'], p)
        except ValueError:
            return None
    return row_changes([v for v, _ in before], [v for v, _ in after])


# Rows (value tuples in ENTERED_COLUMNS order) that are in before but not after ('removed') and the other way
# round ('added'), as a DataFrame with a change column then ENTERED_COLUMNS.
def row_changes(before, after):
    old, new = Counter(before), Counter(after)
    rows = [('removed', v) for v in (old - new).elements()] + [('added', v) for v in (new - old).elements()]
    df = pd.DataFrame([[c, *v] for c, v in rows], columns=['change'] + ENTERED_COLUMNS)
    return df.sort_values(['patient_id', 'change'], ascending=[True, False], kind='stable').reset_index(drop=True)


# What saving a day's edited CSV would change, compared with the stored rows (None if the day isn't stored).
def edit_preview(name, raw):
    with store.connect() as con:
        if _day(con, name) is None:
            return None
        before = _stored(con, name)
    return row_changes([v for v, _ in before], [v for v, _ in _incoming(raw)])


# The removed and added rows of row_changes() read as edits: a removed and an added row for the same patient
# are one edited row, shown once with only the values that changed (patient, field, old value, new value).
# A removed row with no added row for that patient was deleted; an added row with no removed row is new.
# Returns a list of dicts with change ('edited', 'deleted' or 'added'), patient_id, field, old and new.
def field_diff(df):
    if df is None or df.empty:
        return []
    cols = [c for c in ENTERED_COLUMNS if c != 'patient_id']
    removed = {p: g[ENTERED_COLUMNS].to_dict('records') for p, g in df[df['change'] == 'removed'].groupby('patient_id', sort=False)}
    added = {p: g[ENTERED_COLUMNS].to_dict('records') for p, g in df[df['change'] == 'added'].groupby('patient_id', sort=False)}
    whole = lambda r: ' · '.join(str(r[c]) for c in cols if str(r[c]).strip())
    out = []
    for pid in list(dict.fromkeys([*removed, *added])):
        olds, news = removed.get(pid, []), added.get(pid, [])
        for old, new in zip(olds, news):
            out += [{'change': 'edited', 'patient_id': pid, 'field': c, 'old': old[c], 'new': new[c]}
                    for c in cols if str(old[c]).strip() != str(new[c]).strip()]
        out += [{'change': 'deleted', 'patient_id': pid, 'field': 'whole row', 'old': whole(r), 'new': ''}
                for r in olds[len(news):]]
        out += [{'change': 'added', 'patient_id': pid, 'field': 'whole row', 'old': '', 'new': whole(r)}
                for r in news[len(olds):]]
    return out
