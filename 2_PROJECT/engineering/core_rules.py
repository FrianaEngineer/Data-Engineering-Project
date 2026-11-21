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

QUERIES = dbmod.named_queries(dbmod.SQL_DIR / 'ingest_day.sql')
INVARIANTS = dbmod.named_queries(dbmod.SQL_DIR / 'invariants.sql')

REQUIRED = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type', 'extract_date']
OPTIONAL = ['admission_id']
PATIENT_ID = re.compile(r'P[0-9]{3,}')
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


def _parse_date(text):
    try:
        return date.fromisoformat(text.strip())
    except (ValueError, AttributeError):
        return None


def _run_id(file_name, upload_id):
    m = re.search(r'day(\d+)', file_name or '', re.I)
    return f'RUN_D{m.group(1)}' if m else f'RUN_U{upload_id}'


def _check_row(row, today):
    """Problems with one raw CSV row, as a list of strings (empty = fine)."""
    problems = [f'{c} is blank' for c in REQUIRED if not (row.get(c) or '').strip()]
    pid = (row.get('patient_id') or '').strip()
    if pid and not PATIENT_ID.fullmatch(pid):
        problems.append(f'patient_id {pid!r} is not P followed by digits')
    for c in ('birth_date', 'extract_date'):
        if (row.get(c) or '').strip() and _parse_date(row[c]) is None:
            problems.append(f'{c} {row[c]!r} is not a YYYY-MM-DD date')
    birth = _parse_date(row.get('birth_date'))
    if birth and birth > today:
        problems.append(f'birth_date {birth} is in the future')
    sex = (row.get('sex') or '').strip()
    if sex and sex not in ('M', 'F'):
        problems.append(f'sex {sex!r} must be M or F')
    return problems


def ingest_day(db, csv_text, file_name, actor, role, now=None):
    """Apply one daily CSV. Returns an UploadResult; raises ValueError if the file can't be read at all."""
    now = now or datetime.now()
    reader = csv.DictReader(io.StringIO(csv_text))
    missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f'{file_name}: missing columns {missing}')
    raw = [{k: (v or '').strip() for k, v in r.items() if k} for r in reader]
    dates = Counter(d for d in (_parse_date(r.get('extract_date')) for r in raw) if d)
    if not dates:
        raise ValueError(f'{file_name}: no row has a valid extract_date')
    day = dates.most_common(1)[0][0]
    sha = hashlib.sha256(csv_text.encode()).hexdigest()

    with db.transaction():
        if db.backend == 'postgres':
            db.execute('SELECT pg_advisory_xact_lock(4242)')   # one upload at a time (admission numbering)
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
        for i, r in enumerate(raw, start=1):
            problems = _check_row(r, today)
            if not problems and _parse_date(r['extract_date']) != day:
                problems.append(f"extract_date {r['extract_date']} is not this file's date {day}")
            if problems:
                q(db, 'review_row', **base, patient_id=r.get('patient_id') or None, kind='invalid_row',
                  stage='row_check', fields=None, stored=None, incoming=None,
                  fix='Correct the row in the daily csv and re-upload', detail=f'Row {i}: ' + '; '.join(problems))
                continue
            q(db, 'stage_row', **base, row=i, patient_id=r['patient_id'], admission_id=r.get('admission_id') or None,
              birth_date=_parse_date(r['birth_date']), sex=r['sex'], region=r['region'],
              coverage_type=r['coverage_type'], facility_id=r['facility_id'], admission_type=r['admission_type'])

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

        # 7-9: identity check against patients, new patients, admission_id check.
        for step in ('review_identity', 'insert_new_patients', 'review_admission_id_mismatch'):
            q(db, step, **base)

        # 10: admissions, one row at a time.
        next_no = db.one(QUERIES['next_admission_number'])
        for row_num, pid, fac, adm_type, open_id, open_fac, open_admit in q(db, 'pending_rows', **base).fetchall():
            ev = dict(base, patient_id=pid, row=row_num)
            if open_id and open_fac == fac:
                admission = open_id
            elif open_id and _as_date(open_admit) >= day:
                q(db, 'review_row', **ev, kind='human_review', stage='same_day', fields='facility_id',
                  stored=f'facility_id={open_fac}', incoming=f'facility_id={fac}',
                  fix='Check which facility the patient is in',
                  detail=f'Admission {open_id} at {open_fac} started on {open_admit}; it cannot be transferred on the same day')
                q(db, 'set_disposition', **ev, disposition='held')
                continue
            else:
                if open_id:   # transfer: close the old stay on the last day seen
                    left = _last_seen(db, open_id, open_admit, day)
                    q(db, 'close_admission', a=open_id, discharge_date=left)
                    q(db, 'log_event', **ev, a=open_id, facility_id=open_fac, event='transferred_out', on=left)
                admission = f'A{next_no:03d}'
                next_no += 1
                q(db, 'open_admission', **ev, a=admission, facility_id=fac, admission_type=adm_type)
                q(db, 'log_event', **ev, a=admission, facility_id=fac,
                  event='transferred_in' if open_id else 'admitted', on=day)
                (result.transferred.append((open_id, admission)) if open_id else result.admitted.append(admission))
            q(db, 'insert_daily_row', **ev, a=admission)
            q(db, 'set_disposition', **ev, disposition='loaded')

        check_invariants(db)
        q(db, 'set_upload_status', **base)
        result.status = db.one('SELECT status FROM core.day_uploads WHERE upload_id = ?', (u,))
        result.counts = dict(db.rows('SELECT disposition, count(*) FROM core.daily_staging WHERE upload_id = ? '
                                     'GROUP BY disposition', (u,)))
        result.reviews = db.one('SELECT count(*) FROM core.review_items WHERE upload_id = ?', (u,))
        return result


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

def pending_discharges(db):
    return db.df('SELECT * FROM core.pending_discharges ORDER BY admission_id')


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


# ---- reviews ------------------------------------------------------------------------------------------------

def resolve_review(db, review_id, accept, actor, now=None):
    """Accept or reject a review item. Accepting an identity review copies the uploaded details into patients.
    Other kinds are fixed by re-uploading a corrected file; deciding them only records the decision."""
    now = now or datetime.now()
    with db.transaction():
        row = q(db, 'get_review', id=review_id).fetchone()
        if not row or row[4] != 'open':
            raise ValueError(f'review {review_id} is not open')
        _, upload_id, pid, stage, _ = row
        if accept and stage == 'identity':
            q(db, 'accept_identity', u=upload_id, patient_id=pid)
        q(db, 'decide_review', id=review_id, status='accepted' if accept else 'rejected', actor=actor, now=now)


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
    db.execute('DELETE FROM core.facilities WHERE facility_id = ?', (facility_id,))
