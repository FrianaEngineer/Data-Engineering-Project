# The hospital rules on the core schema (db/*.sql), the same on DuckDB and Postgres (see engineering/db.py).
#   ingest_day(db, csv_text, ...)       apply one daily CSV upload (db/ingest_day.sql explains each step)
#   confirm_discharge / decline_discharge   answer the "mark as discharged?" pop-up (core.pending_discharges)
#   resolve_review                     accept or reject a review item
#   add_facility / rename_facility / remove_facility   admin only
# Everything an upload changes happens in one transaction, and db/invariants.sql runs before it commits.
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import csv, hashlib, io, re

import db as dbmod
import dates
import patient_checks, patient_master, stored_rows

QUERIES = dbmod.named_queries(dbmod.SQL_DIR / 'ingest_day.sql')
INVARIANTS = dbmod.named_queries(dbmod.SQL_DIR / 'invariants.sql')

REQUIRED = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type', 'extract_date']
OPTIONAL = ['admission_id', 'city']
# Column a rebuild adds to a stored day's rows: each one's place in the day's file (db_init.keep_released).
ROW = '_row'
PATIENT_ID = re.compile(r'P[0-9]{3,}')
# The only values these coded fields may take (the same lists as incremental_load.py's allowed_values and the app's
# pick lists). The schema's CHECK constraints hold the same lists.
ALLOWED = {
    'region': ('Northeast', 'South', 'Midwest', 'West'),
    'coverage_type': ('Medicare', 'Medicaid', 'Commercial'),
    'admission_type': ('Elective', 'Emergency', 'Urgent'),
}
ADMIN = 'admin'


class InvariantError(RuntimeError):
    pass


@dataclass
class UploadResult:
    upload_id: int
    extract_date: date
    status: str
    counts: dict = field(default_factory=dict)      # disposition -> rows
    reviews: int = 0
    admitted: list = field(default_factory=list)    # admission_ids opened
    transferred: list = field(default_factory=list)  # (old admission, new admission)


def q(db, name, **params):
    return db.execute(QUERIES[name], params)


# Any readable way of writing a date (see engineering/dates.py); MM/DD/YYYY is the standard.
def _parse_date(text):
    return dates.parse(text)


def _run_id(file_name, upload_id):
    m = re.search(r'day(\d+)', file_name or '', re.I)
    return f'RUN_D{m.group(1)}' if m else f'RUN_U{upload_id}'


def check_row(row, today):
    """Problems with one raw CSV row, as a list of strings (empty = fine)."""
    problems = [f'{c} is blank' for c in REQUIRED if not (row.get(c) or '').strip()]
    pid = (row.get('patient_id') or '').strip()
    if pid and not PATIENT_ID.fullmatch(pid):
        problems.append(f'patient_id {pid!r} is not P followed by digits')
    for c in ('birth_date', 'extract_date'):
        if (row.get(c) or '').strip() and _parse_date(row[c]) is None:
            problems.append(dates.problem(c, row[c]))
    birth = _parse_date(row.get('birth_date'))
    if birth and birth > today:
        problems.append(f'birth_date {dates.shown(birth)} is in the future')
    sex = (row.get('sex') or '').strip()
    if sex and sex not in ('M', 'F'):
        problems.append(f'sex {sex!r} must be M or F')
    for c, values in ALLOWED.items():
        v = (row.get(c) or '').strip()
        if v and v not in values:
            problems.append(f'{c} {v!r} must be one of {", ".join(values)}')
    return problems


# The temporary table and views one upload is checked in (db/staging.sql), empty. A connection that was given back and
# reused has none, so this asks each time.
def _staging(db):
    if db.one("SELECT count(*) FROM information_schema.tables WHERE table_name = 'staged_rows'"):
        db.execute('DELETE FROM staged_rows')
    else:
        db.script(dbmod.SQL_DIR / 'staging.sql')


def ingest_day(db, csv_text, file_name, actor, role, now=None, refresh=True):
    """Apply one daily CSV. Returns an UploadResult; raises ValueError if the file can't be read at all.
    refresh=False when many days are applied in a row and the caller refreshes patient_master afterwards."""
    now = now or datetime.now()
    reader = csv.DictReader(io.StringIO(csv_text))
    missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f'{file_name}: missing columns {missing}')
    raw = [{k: (v or '').strip() for k, v in r.items() if k} for r in reader]
    # A row added but left empty (only extract_date / run_date, which the app fills in) isn't a patient: ignore it.
    raw = [r for r in raw if any(v for k, v in r.items() if k not in ('extract_date', 'run_date', ROW))]
    dates = Counter(d for d in (_parse_date(r.get('extract_date')) for r in raw) if d)
    if not dates:
        raise ValueError(f'{file_name}: no row has a valid extract_date')
    day = dates.most_common(1)[0][0]
    sha = hashlib.sha256(csv_text.encode()).hexdigest()

    with db.transaction():
        stored_rows.lock(db)       # one upload at a time (admission numbering, and the rows each one moves)
        _staging(db)
        u = db.one(QUERIES['next_upload_id'])
        base = dict(u=u, d=day, now=now, actor=actor, role=role, sha=sha, file_name=file_name,
                    row_count=len(raw), run=_run_id(file_name, u))
        result = UploadResult(u, day, 'no_change')

        # 1. Same file for the same day again: record the attempt, change nothing.
        if q(db, 'same_file_loaded', **base).fetchone()[0]:
            q(db, 'insert_upload', **base, status='no_change')
            return result
        q(db, 'insert_upload', **base, status='applied')

        # Row checks, then stage the rows that can be typed.
        today = now.date()
        entered = dict(db.rows('SELECT row_num, run_date FROM held_rows WHERE file_name = ? AND upload_id IS NULL',
                               (file_name,)))
        for i, r in enumerate(raw, start=1):
            i = int(r.get(ROW) or i)
            problems = check_row(r, today)
            if not problems and _parse_date(r['extract_date']) != day:
                problems.append(f"extract_date {dates.shown(r['extract_date'])} is not this file's date {dates.shown(day)}")
            if problems:
                q(db, 'review_row', **base, patient_id=r.get('patient_id') or None, kind='invalid_row',
                  stage='row_check', fields=None, stored=None, incoming=None,
                  fix='Correct the row in the daily csv and re-upload', detail=f'Row {i}: ' + '; '.join(problems))
                q(db, 'mark_waiting', **base, row=i, status='held', reason='invalid_row')
                continue
            q(db, 'stage_row', **base, row=i, patient_id=r['patient_id'], admission_id=r.get('admission_id') or None,
              birth_date=_parse_date(r['birth_date']), sex=r['sex'], region=r['region'],
              coverage_type=r['coverage_type'], facility_id=r['facility_id'], admission_type=r['admission_type'],
              run_date=entered[i] if ROW in r and i in entered else r.get('run_date') or None, city=r.get('city') or '')
        _keep_rejected_values(db, u, day)

        # 2-6: rows that can't go in as they are.
        for step in ('review_unknown_facility', 'hold_unknown_facility',
                     'review_in_file_duplicates', 'hold_in_file_duplicates', 'drop_identical_copies',
                     'review_same_day', 'hold_same_day', 'unchanged_same_day'):
            q(db, step, **base)
        latest = db.one(QUERIES['latest_known_date'])
        if latest is not None and _as_date(latest) > day:
            q(db, 'review_past_day', **base)
            q(db, 'hold_past_day', **base)
        q(db, 'review_already_discharged', **base)
        q(db, 'hold_already_discharged', **base)

        # 7-9: identity check against the patient's record, new patients, admission_id check.
        for step in ('review_identity', 'insert_new_patients', 'review_admission_id_mismatch'):
            q(db, step, **base)

        # 10: admissions, one row at a time.
        for row in q(db, 'pending_rows', **base).fetchall():
            _place(db, base, result, *row)

        # A review a person already decided (before a rebuild) gets the same decision again.
        _reapply_decisions(db, u, now)
        check_invariants(db)
        q(db, 'set_upload_status', **base)
        result.status = db.one('SELECT status FROM core.day_uploads WHERE upload_id = ?', (u,))
        result.counts = dict(db.rows('SELECT disposition, count(*) FROM staged_rows GROUP BY disposition'))
        result.reviews = db.one('SELECT count(*) FROM core.review_items WHERE upload_id = ?', (u,))
        _keep_waiting(db, base)
        if refresh:
            patient_master.refresh(db, [r[0] for r in db.rows('SELECT DISTINCT patient_id FROM staged_rows')] or [''], now)
        db.execute('DELETE FROM staged_rows')
        return result


# Accepted rows leave held_rows; every other one stays there with the reason (engineering/stored_rows.py).
def _keep_waiting(db, base):
    q(db, 'release_loaded', **base)
    q(db, 'keep_as_entered', **base)
    for row, disposition, reason in q(db, 'waiting_rows', **base).fetchall():
        state = dict(base, row=row, status='held' if disposition == 'held' else 'copy',
                     reason=reason or {'unchanged': 'same as the row already accepted',
                                       'duplicate_copy': 'second copy of an accepted row'}.get(disposition, disposition))
        if not q(db, 'mark_waiting', **state).fetchone()[0]:
            q(db, 'add_waiting', **state)


# The rows an upload still has waiting, back in the staging table, for a decision made later.
def _stage_held(db, u):
    _staging(db)
    for row, pid, birth, sex, region, coverage, fac, adm, run_date, city, day in q(db, 'upload_held', u=u).fetchall():
        q(db, 'stage_row', u=u, d=_as_date(day), row=row, patient_id=pid.strip(), admission_id=None, birth_date=_parse_date(birth),
          sex=sex.strip(), region=region.strip(), coverage_type=coverage.strip(), facility_id=fac.strip(),
          admission_type=adm.strip(), run_date=run_date, city=city)
        q(db, 'set_disposition', u=u, row=row, disposition='held')


# Step 10 for one staged row: continue, open or transfer the patient's admission, then load the daily row.
# Returns the admission_id, or None when the row was held (a transfer on the admission's first day).
def _place(db, base, result, row_num, pid, fac, adm_type, open_id, open_fac, open_admit):
    day = base['d']
    ev = dict(base, patient_id=pid, row=row_num)
    if open_id and open_fac == fac:
        admission = open_id
    elif open_id and _as_date(open_admit) >= day:
        q(db, 'review_row', **ev, kind='human_review', stage='same_day', fields='facility_id',
          stored=f'facility_id={open_fac}', incoming=f'facility_id={fac}',
          fix='Check which facility the patient is in',
          detail=f'Admission {open_id} at {open_fac} started on {open_admit}; it cannot be transferred on the same day')
        q(db, 'set_disposition', **ev, disposition='held')
        return None
    else:
        if open_id:   # transfer: close the old stay on the last day seen
            left = _last_seen(db, open_id, open_admit, day)
            q(db, 'close_admission', a=open_id, discharge_date=left)
            q(db, 'log_event', **ev, a=open_id, facility_id=open_fac, event='transferred_out', on=left)
        admission = _next_admission(db, pid, day)
        q(db, 'open_admission', **ev, a=admission, facility_id=fac, admission_type=adm_type)
        q(db, 'log_event', **ev, a=admission, facility_id=fac,
          event='transferred_in' if open_id else 'admitted', on=day)
        (result.transferred.append((open_id, admission)) if open_id else result.admitted.append(admission))
    q(db, 'insert_daily_row', **ev, a=admission)
    q(db, 'set_disposition', **ev, disposition='loaded')
    return admission


# The number for a stay the patient starts on day: the one the released run gave it, so the files and the core call the
# same stay the same. A stay that run doesn't have gets a number neither side has used.
def _next_admission(db, pid, day):
    n = db.one(QUERIES['next_admission_number'])
    if db.has_table('gold_decision_ready_admissions'):
        found = q(db, 'released_number', patient_id=pid, d=str(day)).fetchone()
        if found:
            return found[0]
        n = max(n, db.one(QUERIES['last_released_number']) + 1)
    return f'A{n:03d}'


def _as_date(value):
    return value.date() if isinstance(value, datetime) else value


def _last_seen(db, admission_id, admit_date, before):
    seen = q(db, 'last_seen', a=admission_id, before=before).fetchone()[0]
    return _as_date(seen) if seen else max(_as_date(admit_date), before - timedelta(days=1))


def check_invariants(db):
    broken = {name: db.rows(sql) for name, sql in INVARIANTS.items()}
    broken = {k: v for k, v in broken.items() if v}
    if broken:
        raise InvariantError(f'rolled back, rules broken: {broken}')


# ---- discharge pop-up ---------------------------------------------------------------------------------------

# A patient who is on the day's list, but whose row is held, isn't missing from it: nobody is asked about them, and a
# rebuild doesn't discharge them (the core's tables can't tell, because a row the pipeline holds never reaches them).
def pending_discharges(db):
    found = db.df('SELECT * FROM core.pending_discharges ORDER BY length(admission_id), admission_id')
    if found.empty or not db.has_table('day_files'):
        return found
    listed = set()
    for raw, in db.rows('SELECT raw_csv FROM day_files WHERE batch_date = ?', [str(found['missing_on'].iloc[0])[:10]]):
        df, malformed = patient_checks.parse_text(raw)
        listed |= set(df['patient_id'].map(str.strip)) if 'patient_id' in df.columns else set()
        listed |= {fields[0].strip() for fields in malformed if fields}      # a row that can't be read starts with its ID
    return found[~found['patient_id'].isin(listed)].reset_index(drop=True)


def confirm_discharge(db, admission_id, actor, now=None):
    """'Yes, discharged': close the admission on the last day the patient was in a daily file."""
    now = now or datetime.now()
    with db.transaction():
        row = q(db, 'open_admission_row', a=admission_id).fetchone()
        if not row:
            raise ValueError(f'{admission_id} is not an open admission')
        _, pid, fac, admit = row
        missing_on = _as_date(db.one(QUERIES['latest_day'])) or now.date()
        left = _last_seen(db, admission_id, admit, missing_on)
        q(db, 'close_admission', a=admission_id, discharge_date=left)
        q(db, 'log_event', a=admission_id, patient_id=pid, facility_id=fac, event='discharged', on=left,
          u=None, actor=actor, now=now)
        check_invariants(db)
        return left


def decline_discharge(db, admission_id, actor, now=None):
    """'No, not discharged': keep the admission open and log that the patient is missing from the day."""
    now = now or datetime.now()
    with db.transaction():
        row = q(db, 'open_admission_row', a=admission_id).fetchone()
        if not row:
            raise ValueError(f'{admission_id} is not an open admission')
        day = _as_date(db.one(QUERIES['latest_day']))
        q(db, 'review_row', u=None, d=day, patient_id=row[1], kind='missing_from_day', stage='discharge',
          fields=None, stored=None, incoming=None, now=now,
          fix='Add the patient to the daily csv for this day, or discharge them',
          detail=f'{actor} said {row[1]} ({admission_id}) was not discharged, but they are missing from {day}')


def answer_discharge(db, admission_id, discharged, actor, now=None):
    """The pop-up's answer, applied and kept (core.discharge_answers) so a rebuild gives the same answer."""
    now = now or datetime.now()
    with db.transaction():
        row = q(db, 'open_admission_row', a=admission_id).fetchone()
        if not row:
            raise ValueError(f'{admission_id} is not an open admission')
        missing_on = _as_date(db.one(QUERIES['latest_day']))
        out = confirm_discharge(db, admission_id, actor, now) if discharged else \
            decline_discharge(db, admission_id, actor, now)
        q(db, 'record_discharge_answer', patient_id=row[1], missing_on=missing_on,
          answer='discharged' if discharged else 'still_admitted', actor=actor, now=now)
        patient_master.refresh(db, [row[1]], now)
        return out


def recorded_answer(db, patient_id, missing_on):
    row = q(db, 'discharge_answer', patient_id=patient_id, missing_on=missing_on).fetchone()
    return row[0] if row else None


# ---- the check before Save ----------------------------------------------------------------------------------
class _Rollback(Exception):
    pass


def preview(db, csv_text, file_name, actor, role, now=None):
    """What ingest_day would do with this file, without keeping any of it: {'result': UploadResult, 'reviews':
    DataFrame of the review items it would raise, 'new_patients': [...], 'missing': DataFrame of admissions
    whose patient would be missing from the day}. Raises ValueError like ingest_day for a file it can't read."""
    out = {}
    try:
        with db.transaction():
            before = {r[0] for r in db.rows('SELECT patient_id FROM core.patient_master')}
            res = ingest_day(db, csv_text, file_name, actor, role, now)
            out['result'] = res
            out['reviews'] = db.df('SELECT patient_id, kind, stage, fields_differ, stored_values, incoming_values, '
                                   'suggested_fix, detail FROM core.review_items WHERE upload_id = ? ORDER BY review_id',
                                   (res.upload_id,))
            out['new_patients'] = sorted({r[0] for r in db.rows('SELECT patient_id FROM core.patient_master')} - before)
            out['missing'] = pending_discharges(db) if res.status != 'no_change' else pending_discharges(db).iloc[0:0]
            raise _Rollback
    except _Rollback:
        pass
    return out


# ---- integrity ----------------------------------------------------------------------------------------------
def audit(db):
    """Everything that would mean bad data got into the core tables, as {check: rows}. Empty means clean."""
    found = {name: db.rows(sql) for name, sql in INVARIANTS.items()}
    for table, cols in (('patient_master', ('region', 'coverage_type')), ('daily_rows', ('region', 'coverage_type', 'admission_type')),
                        ('admissions', ('admission_type',))):
        for c in cols:
            marks = ', '.join('?' * len(ALLOWED[c]))
            found[f'{table}.{c} not allowed'] = db.rows(
                f'SELECT {c}, count(*) FROM core.{table} WHERE {c} NOT IN ({marks}) GROUP BY {c}', ALLOWED[c])
    found['patient_master.sex not M/F'] = db.rows("SELECT sex, count(*) FROM core.patient_master WHERE sex NOT IN ('M', 'F') GROUP BY sex")
    found['daily_rows facility unknown'] = db.rows(
        'SELECT facility_id, count(*) FROM core.daily_rows r WHERE NOT EXISTS '
        '(SELECT 1 FROM core.facilities f WHERE f.facility_id = r.facility_id) GROUP BY facility_id')
    return {k: v for k, v in found.items() if v}


# ---- reviews ------------------------------------------------------------------------------------------------
# Accepting a review applies what it was about:
#   identity (patient details differ)              -> those fields take the patient's latest day's values
#   same_day / in_file / past_day / discharge       -> the held row becomes that day's row (apply_held_row);
#   (entry_error, human_review), unknown_facility      for in_file, use_row picks which copy is right
#   invalid_row                                     -> can't be accepted: the row couldn't be read; re-upload it fixed
#   admission_id, missing_from_day                  -> nothing to apply (the real admission was already used /
#                                                      the patient stays admitted); the decision is recorded
# Rejecting records the decision and changes nothing.
APPLY_STAGES = ('same_day', 'in_file', 'past_day', 'discharge')
IDENTITY = ('birth_date', 'sex', 'region', 'coverage_type')


VALUE_FIELDS = ('birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type')


def signature(extract_date, patient_id, kind, stage, fields, incoming):
    """What a review is about, independent of its id (core.review_decisions)."""
    return f'{_as_date(extract_date)}|{patient_id or ""}|{kind}|{stage}|{fields or ""}|{incoming or ""}'


def _values_text(row):
    """A staged row's compared values as 'field=value; ...' (the format review values use)."""
    return '; '.join(f'{f}={_as_date(v) if f == "birth_date" else v}' for f, v in zip(VALUE_FIELDS, row))


def _parse_values(text):
    return dict(part.split('=', 1) for part in (text or '').split('; ') if '=' in part)


def _keep_rejected_values(db, u, day):
    """A same-day change a reviewer rejected keeps the values they kept, when the day comes in again with the
    rejected values (a rebuild replays the stored day, which holds them)."""
    for sig, kept in q(db, 'rejected_same_day', prefix=f'{day}|%').fetchall():
        _, pid, _, stage, _, incoming = sig.split('|', 5)
        if stage != 'same_day':
            continue
        rejected, kept = _parse_values(incoming), _parse_values(kept)
        if not set(rejected) <= set(VALUE_FIELDS) or set(kept) != set(rejected):
            continue
        for row_num, *vals in q(db, 'staged_values', u=u, patient_id=pid).fetchall():
            now_vals = _parse_values(_values_text(vals))
            if all(now_vals.get(f) == v for f, v in rejected.items()):
                for f, v in kept.items():
                    db.execute(f'UPDATE staged_rows SET {f} = ? WHERE upload_id = ? AND row_num = ?',
                               (_parse_date(v) if f == 'birth_date' else v, u, row_num))


def _reapply_decisions(db, u, now):
    for rid, d, pid, kind, stage, fields, incoming in q(db, 'upload_reviews', u=u).fetchall():
        found = q(db, 'get_decision', signature=signature(d, pid, kind, stage, fields, incoming)).fetchone()
        if not found:
            continue
        decision, chosen, by = found
        use_row = None
        if decision == 'accepted' and stage == 'in_file':
            use_row = next((r[0] for r in q(db, 'staged_values', u=u, patient_id=pid).fetchall()
                            if _values_text(r[1:]) == chosen), None)
        try:
            resolve_review(db, rid, decision == 'accepted', by, use_row=use_row, now=now, record=False)
        except ValueError:
            pass   # no longer applies as it did: left open for a person


def resolve_review(db, review_id, accept, actor, use_row=None, now=None, record=True):
    """Returns a short description of what was applied. record=False when re-applying a recorded decision."""
    now = now or datetime.now()
    with db.transaction():
        if record:                 # a decision made now: the upload's staged rows are long gone
            stored_rows.lock(db)
        row = q(db, 'get_review', id=review_id).fetchone()
        if not row or row[4] != 'open':
            raise ValueError(f'review {review_id} is not open')
        _, upload_id, pid, stage, _, kind, *_ = row
        if record:
            _stage_held(db, upload_id)
        done = 'decision recorded'
        if accept and stage == 'identity':
            # The change was real: the reviewed fields follow the patient's latest day (it may have changed again
            # since the day the review was raised, e.g. coverage changed and later changed back).
            fields = [f for f in (row[7] or '').split(', ') if f in IDENTITY]
            for f in fields:
                db.execute(f'UPDATE core.patient_master SET {f} = (SELECT r.{f} FROM core.daily_rows r WHERE r.patient_id = ? '
                           'ORDER BY r.extract_date DESC LIMIT 1) WHERE patient_id = ?', (pid, pid))
            done = f'patient {pid} updated ({", ".join(fields)})'
        elif accept and kind == 'invalid_row':
            raise ValueError('This row could not be read, so there is nothing to apply. Correct it in the daily csv '
                             'and upload the day again.')
        elif accept and (kind == 'unknown_facility' or (kind in ('entry_error', 'human_review') and stage in APPLY_STAGES)):
            held = [r[0] for r in q(db, 'held_rows', u=upload_id, patient_id=pid).fetchall()]
            if use_row is None and len(held) == 1:
                use_row = held[0]
            if use_row not in held:
                raise ValueError(f'Choose which row to use for {pid}: rows {held}' if held else
                                 f'Nothing is held for {pid} in this upload any more. If the day was changed since, run '
                                 'the pipeline first')
            admission = apply_held_row(db, upload_id, use_row, actor, now)
            done = f'row {use_row} applied to {pid} ({admission})'
        q(db, 'decide_review', id=review_id, status='accepted' if accept else 'rejected', actor=actor, now=now)
        if record:
            chosen = None
            if accept and stage == 'in_file':
                chosen = next(_values_text(r[1:]) for r in q(db, 'staged_values', u=upload_id, patient_id=pid).fetchall()
                              if r[0] == use_row)
            elif not accept and stage == 'same_day':
                chosen = row[9]
            q(db, 'record_decision', signature=signature(row[6], pid, kind, stage, row[7], row[8]),
              decision='accepted' if accept else 'rejected', chosen=chosen, actor=actor, now=now)
            patient_master.refresh(db, [pid], now)
            db.execute('DELETE FROM staged_rows')
        return done


def apply_held_row(db, upload_id, row_num, actor, now=None):
    """Make a held staged row that day's row for its patient, fixing the admission to match. Raises ValueError (and
    the caller's transaction rolls back) when it would contradict later days."""
    now = now or datetime.now()
    with db.transaction():
        found = q(db, 'staged_row', u=upload_id, row=row_num).fetchone()
        if not found:
            raise ValueError(f'row {row_num} of upload {upload_id} is not staged')
        pid, fac, adm_type, day, disposition, file_name = found
        day = _as_date(day)
        if disposition == 'loaded':
            raise ValueError(f'row {row_num} is already loaded')
        if not db.one('SELECT count(*) FROM core.facilities WHERE facility_id = ?', (fac,)):
            raise ValueError(f'facility {fac} is not in facilities; an admin has to add it first')
        base = dict(u=upload_id, d=day, now=now, actor=actor, run=_run_id(file_name, upload_id))
        ev = dict(base, patient_id=pid, row=row_num)
        q(db, 'insert_patient_row', **ev)
        cover = q(db, 'admission_covering', patient_id=pid, d=day).fetchone()
        if cover is None:                               # not admitted on that day yet
            open_row = q(db, 'open_admission_for', patient_id=pid).fetchone() or (None, None, None)
            admission = _place(db, base, UploadResult(upload_id, day, 'applied'), row_num, pid, fac, adm_type, *open_row)
            if admission is None:
                raise ValueError(f'{pid} on {day} conflicts with admission {open_row[0]}: it cannot be applied')
        else:
            aid, a_fac, a_admit, a_dis = cover
            a_admit, a_dis = _as_date(a_admit), _as_date(a_dis)
            if a_fac != fac and q(db, 'rows_after', a=aid, d=day).fetchone()[0]:
                raise ValueError(f'{aid} has later days at {a_fac}; correct those days first')
            if a_fac == fac or a_admit == day:          # same facility, or wrong from the first day: correct it
                admission = aid
                if a_admit == day:
                    q(db, 'correct_admission', a=aid, facility_id=fac, admission_type=adm_type)
            else:                                       # moved during the stay: split it into a transfer
                left = _last_seen(db, aid, a_admit, day)
                q(db, 'set_discharge', a=aid, discharge_date=left)
                q(db, 'log_event', **ev, a=aid, facility_id=a_fac, event='transferred_out', on=left)
                admission = _next_admission(db, pid, day)
                q(db, 'insert_admission', **ev, a=admission, facility_id=fac, admission_type=adm_type,
                  discharge_date=a_dis, los=(a_dis - day).days if a_dis else None)
                q(db, 'log_event', **ev, a=admission, facility_id=fac, event='transferred_in', on=day)
            if q(db, 'daily_row_exists', **ev).fetchone()[0]:
                q(db, 'keep_replaced_row', **ev)
                q(db, 'replace_daily_row', **ev, a=admission)
            else:
                q(db, 'insert_daily_row', **ev, a=admission)
            q(db, 'set_disposition', **ev, disposition='loaded')
        latest = _as_date(q(db, 'patient_latest_day', patient_id=pid).fetchone()[0])
        if latest is None or latest <= day:             # the patient's latest day: their details are these
            q(db, 'patient_from_row', **ev)
        for step in ('release_loaded', 'keep_as_entered'):
            q(db, step, **ev, file_name=file_name)
        check_invariants(db)
        return admission


def accept_detail_change(db, patient_id, extract_date, actor, now=None):
    """A row a reviewer accepted as is in the pipeline's review (a sex or birth-date change, ...) settles the core's
    matching patient-details review for that patient and day: it is the same decision, so it isn't asked twice."""
    ids = [r[0] for r in db.rows("SELECT review_id FROM core.review_items WHERE status = 'open' AND stage = 'identity' "
                                 'AND patient_id = ? AND extract_date = ?', (patient_id, _parse_date(str(extract_date))))]
    for rid in ids:
        resolve_review(db, rid, True, actor, now=now)
    return ids


def accept_coverage_change(db, patient_id, new_value, actor, now=None):
    """A coverage change verified in the app settles the matching open identity reviews (they are accepted)."""
    ids = [r[0] for r in q(db, 'coverage_reviews', patient_id=patient_id,
                           incoming=f'coverage_type={new_value}').fetchall()]
    for rid in ids:
        resolve_review(db, rid, True, actor, now=now)
    return ids


# ---- facilities (admin only) --------------------------------------------------------------------------------

def _require_admin(role):
    if role != ADMIN:
        raise PermissionError('only an admin can change facilities')


def add_facility(db, facility_id, facility_name, source_run_id, role):
    _require_admin(role)
    db.execute('INSERT INTO core.facilities (facility_id, facility_name, source_run_id) VALUES (?, ?, ?)',
               (facility_id, facility_name, source_run_id))


def rename_facility(db, facility_id, facility_name, role):
    _require_admin(role)
    db.execute('UPDATE core.facilities SET facility_name = ? WHERE facility_id = ?', (facility_name, facility_id))


def remove_facility(db, facility_id, role):
    """Fails (foreign key) if any admission or daily row points at the facility."""
    _require_admin(role)
    used = db.one('SELECT count(*) FROM core.admissions WHERE facility_id = ?', (facility_id,))
    if used:
        raise ValueError(f'{facility_id} is used by {used} admission(s), so it cannot be removed; rename it instead')
    db.execute('DELETE FROM core.facilities WHERE facility_id = ?', (facility_id,))
