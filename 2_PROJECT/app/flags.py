# Persistent flag tracking: when the system flagged an issue, how long it stayed open, and how it was resolved.
# Every patient issue a pipeline run raises (the cards on Rows to review: intake's held rows
# and human-review flags, and scd_demo.py's coverage issue) is kept in DuckDB, keyed by patient, data date and
# rule, so it survives app restarts and pipeline reruns (tables created in store.py):
#   flags        one row per issue: first flagged, last seen, state, and how it was resolved
#   flag_events  every flagged / reopened / needs_review / resolved event, so a flag keeps its history
#   flag_syncs   every run that was compared with the flags, and which checks it re-ran over every day
# States: open (still raised), needs_review (no longer raised, but nothing shows it was fixed), resolved.
# Seeing an issue again never adds a second row or resets first_flagged_at. A flag is resolved automatically
# only when a run that re-ran its check (intake or SCD) over every day no longer raises it AND there is
# evidence of a human action: a confirmed readmission, a verified coverage change, or a saved change to this
# patient's rows on the flagged day or a day it is compared with. Without that evidence (the day was archived
# or re-dated, or the issue just stopped being raised), it moves to needs_review and stays unresolved until a
# person resolves it on Admin -> Flags. A run that didn't re-run the check never changes a flag's state.
# Timestamps are only ever a run's start time, a version's save time, a confirmation time or the time a person
# resolved a flag, all from the database.
from datetime import datetime
import importlib, json
import pandas as pd

import store
import issues
# A running app can still hold an issues module loaded before an edit to it; reload so ALL_DAYS and the
# scd_audit argument of issues.build are there (store.py does the same for daily_inputs).
importlib.reload(issues)
from issues import ALL_DAYS

UNRESOLVED = ('open', 'needs_review')


def key(pid, date, rule):
    return f'{pid}|{date}|{rule}'


# The checks this run re-ran over every stored day: 'intake' when Build bronze succeeded (it stops before
# writing anything when the date gate fails, and exits non-zero when its own checks fail), 'scd' when
# scd_demo.py succeeded.
def checked(record):
    ok = {s['name'] for s in record.get('steps', []) if s.get('returncode') == 0}
    if record.get('day_files') is None:
        return set()
    return ({'intake'} if 'Build bronze' in ok and record.get('intake') else set()) | \
           ({'scd'} if 'SCD1 / SCD2' in ok and 'scd' in record.get('audit', {}) else set())


def complete(record):
    return checked(record) == {'intake', 'scd'}


def _run_day_files(con, run_id):
    row = con.execute('SELECT record FROM pipeline_runs WHERE run_id = ?', [run_id]).fetchone()
    return json.loads(row[0]).get('day_files') if row else None


# A day's text by its content hash, from any version the database still holds.
def _text_by_sha(con, sha):
    for table in ('day_files', 'day_file_versions', 'archived_days'):
        row = con.execute(f'SELECT raw_csv FROM {table} WHERE sha256 = ? LIMIT 1', [sha]).fetchone()
        if row:
            return row[0]
    return None


# One patient's rows in a day's text, comparable between versions (run_date, the entry date, is left out).
def _rows(text, pid):
    if text is None:
        return []
    df, malformed = store.parse_csv(text)
    cols = [c for c in store.DAY_COLUMNS if c in df.columns]
    mine = df[df['patient_id'].fillna('').str.strip() == pid][cols] if 'patient_id' in df.columns else df.iloc[0:0]
    return sorted(map(tuple, mine.fillna('').values.tolist())) + sorted(tuple(f) for f in malformed if f and f[0] == pid)


# When the change to this patient's rows on this date was saved: the first version saved after the flag was
# last seen whose rows for the patient already match the version the verifying run checked. Later saves that
# didn't touch the patient don't move it.
def _correction_saved_at(con, date, pid, rows_now, since, whole_day):
    versions = con.execute('''SELECT raw_csv, ingested_at FROM day_file_versions WHERE batch_date = ? AND ingested_at > ?
                              UNION ALL SELECT raw_csv, ingested_at FROM day_files WHERE batch_date = ?
                              ORDER BY ingested_at''', [date, since, date]).fetchall()
    current = con.execute('SELECT raw_csv FROM day_files WHERE batch_date = ?', [date]).fetchone()[0]
    for text, at in versions:
        if (text == current) if whole_day else (_rows(text, pid) == rows_now):
            return at
    return versions[-1][1] if versions else None


# What a check-complete run that no longer raises this open flag means for it:
# ('resolved', method, resolution, correction_saved_at) or ('needs_review', None, note, None).
def _outcome(con, flag, now_days, run_id):
    pid, date, rule = flag['patient_id'], flag['batch_date'], flag['rule']
    if rule == 'coverage_changed_multiple_times':
        row = con.execute('''SELECT c.case_id, e.actor_name, e.event_at FROM coverage_cases c JOIN coverage_case_events e
                             ON e.case_id = c.case_id WHERE c.patient_id = ? AND c.status = 'verified' AND e.event = 'verified'
                             AND e.event_at > ? ORDER BY e.event_at DESC LIMIT 1''', [pid, flag['last_seen_at']]).fetchone()
        if row:
            return 'resolved', 'coverage_verified', f'Coverage change verified ({row[0]}, by {row[1]})', row[2]
    if rule == 'coverage_unverified':
        row = con.execute('''SELECT c.case_id, e.actor_name, e.event_at FROM coverage_cases c JOIN coverage_case_events e
                             ON e.case_id = c.case_id WHERE c.patient_id = ? AND c.changed_on <= ? AND c.status = 'verified'
                             AND e.event = 'verified' ORDER BY e.event_at DESC LIMIT 1''', [pid, date]).fetchone()
        if row:
            return 'resolved', 'coverage_verified', f'Coverage change verified ({row[0]}, by {row[1]})', row[2]
    if rule == 're-added':
        row = con.execute('SELECT confirmed_at FROM confirmed_readmissions WHERE patient_id = ? AND batch_date = ?',
                          [pid, date]).fetchone()
        if row:
            return 'resolved', 'readmission_confirmed', 'Confirmed as a real readmission', row[0]
    row = con.execute('SELECT accepted_name, accepted_at, note FROM accepted_rows WHERE patient_id = ? AND batch_date = ? '
                      'AND rule = ?', [pid, date, rule]).fetchone() if con.has_table('accepted_rows') else None
    if row:
        return 'resolved', 'accepted', f'Accepted as is by {row[0]}: {row[2]}', row[1]
    if date != ALL_DAYS and date not in now_days:
        return ('needs_review', None, f'No longer raised by {run_id} because the day {date} was archived or re-dated, so '
                'the issue could not be re-checked. Nothing shows it was corrected: review it and resolve it here if '
                'nothing more is needed.', None)
    before = _run_day_files(con, flag['last_seen_run']) or {}
    whole_day = pid == 'whole day'
    # Days that can affect this issue: the flagged day and the days it is compared with (intake compares each
    # day with earlier ones), or every day for a patient-level coverage issue.
    dates = sorted(d for d in now_days if date == ALL_DAYS or d <= date)
    since = flag['last_seen_at']
    changed = []
    for d in dates:
        if before.get(d) == now_days[d]:
            continue
        if whole_day:
            if d == date:
                changed.append((d, _correction_saved_at(con, d, pid, None, since, True)))
            continue
        old = _text_by_sha(con, before[d]) if d in before else None
        rows_now = _rows(_text_by_sha(con, now_days[d]), pid)
        if rows_now != _rows(old, pid) and (rows_now or d == date):
            changed.append((d, _correction_saved_at(con, d, pid, rows_now, since, False)))
    if changed:
        where = ', '.join(f'{d} (saved {str(at)[:16]})' for d, at in changed)
        who = 'the day' if whole_day else f"{pid}'s rows on"
        return 'resolved', 'correction', f'Correction verified: {who} {where} changed', max((at for _, at in changed if at), default=None)
    scope = 'any day' if date == ALL_DAYS else f'{date} or the days before it'
    return ('needs_review', None, f'No longer raised by {run_id}, but no saved change to '
            + ('the day' if whole_day else f"{pid}'s rows") + f' on {scope} and no confirmation was found, so it may not '
            'have been fixed. Review it and resolve it here if nothing more is needed.', None)


# Compare one finished run with the stored flags. Safe to call twice for the same run.
def sync(record):
    run_id = record['run_id']
    at = pd.Timestamp(record['started_at']).to_pydatetime()
    found = {key(i['patient_id'], i['date'], i['rule']): i
             for i in issues.build(record.get('review', {}), store.files_by_date(), record.get('audit', {}).get('scd', []))}
    done = checked(record)
    opened = resolved = review = 0
    with store.connect() as con:
        if con.execute('SELECT count(*) FROM flag_syncs WHERE run_id = ?', [run_id]).fetchone()[0]:
            return
        event = lambda fid, what, detail: con.execute(
            'INSERT INTO flag_events (flag_id, event_at, run_id, event, detail) VALUES (?, ?, ?, ?, ?)',
            [fid, at, run_id, what, detail])
        stored = {r['flag_id']: r for r in con.execute('SELECT * FROM flags').df().to_dict('records')}
        for fid, i in found.items():
            detail = ' | '.join(issues.short_paths(d) for d in i['details'])
            old = stored.get(fid)
            if old is None:
                con.execute('''INSERT INTO flags (flag_id, patient_id, batch_date, rule, file_name, held, detail, status,
                               source, first_flagged_at, first_flagged_run, opened_at, last_seen_at, last_seen_run)
                               VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?)''',
                            [fid, i['patient_id'], i['date'], i['rule'], i['file'], i['held'], detail, i['check'],
                             at, run_id, at, at, run_id])
                event(fid, 'flagged', detail)
                opened += 1
                continue
            if old['status'] == 'resolved':
                con.execute('''UPDATE flags SET opened_at = ?, correction_saved_at = NULL, verified_at = NULL,
                               resolved_at = NULL, resolved_run = NULL, resolution = NULL, resolution_method = NULL
                               WHERE flag_id = ?''', [at, fid])
                event(fid, 'reopened', f'raised again after being resolved ({old["resolution"]})')
                opened += 1
            elif old['status'] == 'needs_review':
                event(fid, 'raised again', 'raised again while waiting for review; open again')
            con.execute('''UPDATE flags SET status = 'open', review_note = NULL, last_seen_at = ?, last_seen_run = ?,
                           held = ?, detail = ?, file_name = ? WHERE flag_id = ?''',
                        [at, run_id, i['held'], detail, i['file'] or old['file_name'], fid])
        for fid, old in stored.items():
            # Only a run that re-ran this flag's check over every day can say it is gone; needs_review flags
            # wait for a person, since an edit after the issue had already gone is no evidence of a fix.
            if old['status'] != 'open' or fid in found or old['source'] not in done:
                continue
            state, method, text, saved = _outcome(con, old, record['day_files'], run_id)
            if state == 'resolved':
                con.execute('''UPDATE flags SET status = 'resolved', correction_saved_at = ?, verified_at = ?, resolved_at = ?,
                               resolved_run = ?, resolution = ?, resolution_method = ? WHERE flag_id = ?''',
                            [saved, at, at, run_id, text, method, fid])
                event(fid, 'resolved', text)
                resolved += 1
            else:
                con.execute("UPDATE flags SET status = 'needs_review', review_note = ? WHERE flag_id = ?", [text, fid])
                event(fid, 'needs_review', text)
                review += 1
        con.execute('INSERT INTO flag_syncs (run_id, synced_at, complete, detected, opened, resolved, checked, needs_review) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    [run_id, datetime.now(), complete(record), len(found), opened, resolved, ', '.join(sorted(done)), review])


# A person resolves a flag waiting for review. note says what they checked; it is required.
def resolve_manually(flag_id, note):
    note = (note or '').strip()
    if not note:
        raise ValueError('Say what you checked before resolving the flag.')
    now = datetime.now()
    with store.connect() as con:
        row = con.execute('SELECT status FROM flags WHERE flag_id = ?', [flag_id]).fetchone()
        if not row or row[0] != 'needs_review':
            raise ValueError(f'{flag_id} is not waiting for review')
        text = f'Resolved by review: {note}'
        con.execute('''UPDATE flags SET status = 'resolved', resolved_at = ?, resolved_run = NULL, resolution = ?,
                       resolution_method = 'manual', correction_saved_at = NULL, verified_at = NULL WHERE flag_id = ?''',
                    [now, text, flag_id])
        con.execute('INSERT INTO flag_events (flag_id, event_at, run_id, event, detail) VALUES (?, ?, NULL, ?, ?)',
                    [flag_id, now, 'resolved manually', note])
        store._log(con, 'flag resolved manually', '', f'{flag_id}: {note}')


# ---------------------------------------------------------------- reading (app)
# Hours from start to end, rounded to the nearest hour with half an hour rounding up (under 30 minutes is 0,
# 30 minutes to 1 h 29 min is 1, 1 h 30 min is 2); up to now while unresolved, the resolution once resolved.
def hours_open(start, end=None):
    end = pd.Timestamp(end) if end is not None and not pd.isna(end) else pd.Timestamp.now()
    return int((end - pd.Timestamp(start)).total_seconds() // 1800 + 1) // 2


# How long a flag was (or has been) open, as a number of hours; shown under an "open for" heading.
def open_for_text(start, end=None):
    n = hours_open(start, end)
    return f'{n} hour{"s" * (n != 1)}'


def all_flags():
    return store.query('SELECT * FROM flags ORDER BY status, opened_at, patient_id, batch_date, rule')


def by_key():
    return {r['flag_id']: r for r in all_flags().to_dict('records')}


def history(flag_id=None):
    return store.query('SELECT * FROM flag_events ' + ('WHERE flag_id = ? ' if flag_id else '')
                       + 'ORDER BY event_at, flag_id', [flag_id] if flag_id else [])


def last_sync():
    df = store.query('SELECT * FROM flag_syncs ORDER BY synced_at DESC LIMIT 1')
    return df.iloc[0].to_dict() if len(df) else None
