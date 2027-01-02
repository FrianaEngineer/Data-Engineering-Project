# Daily patient inputs, stored in the database (engineering/db.py: Postgres, or DuckDB data/warehouse.duckdb, by
# DB_BACKEND). This is the one authoritative copy:
# the pipeline scripts, the gates and the app all read days from here, and no daily CSV is kept on disk.
#   day_files          one row per current day: name (dayN_patients.csv), day number, batch date, row count,
#                      sha256 and raw_csv, the exact text that was ingested
#   held_rows          the rows of current days that no released run has accepted; accepted ones are in core.daily_rows, and
#                      the view stored_rows is both together: every row of every current day (stored_rows.py)
#   archived_days      full old copies of a day, by kind: 'archived' (a day taken out of the pipeline, which can be
#                      restored for 7 days, storage_limits.py) and 'edited' (the version before a day was replaced or edited)
#   app_settings       highest_patient_id, the highest patient number ever stored, so an ID is never given out twice
#   ingest_log         every import, add, replace, edit, rename, archive, restore and migration
# The exact text is stored, and parsed with patient_checks.parse_text, so every script sees a day exactly
# as it saw the CSV file: malformed rows, blank values, extra columns and column order included.
# Each day keeps the label it had as a file, data/fixtures/dayN_patients.csv, as its source in
# outputs/quarantine.csv and the other outputs, so those files keep the same format and values.
# Days get in only by being added (the app, or migrate() / engineering/maintenance/migrate_daily_inputs.py when run on
# purpose for old CSVs in data/fixtures). Every change to a day runs inside recent_cache.writing(), which keeps the
# copy of the last 7 days in Redis in step (recent_cache.py); everything read from this module is the database.
# Nothing scans a folder: a CSV on disk is never read by the
# pipeline and never blocks it. Every script calls require_database() before reading days.
from collections import namedtuple
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
import csv, hashlib, io, re, shutil, sys, time
import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db as dbmod
import dates
import recent_cache
import storage_merge
import stored_rows

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = (lambda p: p if p.is_absolute() else ROOT / p)(Path(dbmod.settings()['DUCKDB_PATH']))  # DuckDB only
LEGACY_FIXTURES = ROOT / 'data/fixtures'      # where daily CSVs used to live (baseline_admissions.csv stays)
LEGACY_ARCHIVE = ROOT / 'data/app_archive'    # where the app used to move archived day files
SOURCE_PREFIX = 'data/fixtures/'

sys.path.insert(0, str(ROOT / 'engineering'))
from patient_checks import parse_text, batch_date, day_files

# Columns a day needs: incremental_load.py's required columns plus the two run_patient_tracking.py
# uses to build admissions.
DAY_COLUMNS = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type', 'extract_date']
# When a row was actually entered. extract_date is the day the row describes (the day a patient was in
# hospital), so a late entry has a run_date after its extract_date. Optional in a file (the pipeline
# doesn't read it); saving a day fills it in, see _run_dates.
RUN_DATE = 'run_date'
# The city the patient lives in is optional too, and no pipeline rule or output uses it. It is stored with the row
# (stored_rows.ENTERED_COLUMNS) and compared by duplicate_patients.py.

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS day_files(
    file_name VARCHAR PRIMARY KEY, day_number INTEGER, batch_date VARCHAR, row_count INTEGER,
    sha256 VARCHAR, raw_csv VARCHAR, source VARCHAR, ingested_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS archived_days(
    archive_id VARCHAR PRIMARY KEY, file_name VARCHAR, day_number INTEGER, batch_date VARCHAR, row_count INTEGER,
    sha256 VARCHAR, raw_csv VARCHAR, source VARCHAR, ingested_at TIMESTAMP, archived_at TIMESTAMP, reason VARCHAR,
    {storage_merge.columns_sql(storage_merge.DAY_COLUMNS)});
CREATE TABLE IF NOT EXISTS app_settings(name VARCHAR PRIMARY KEY, value VARCHAR, updated_by VARCHAR, updated_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS ingest_log(logged_at TIMESTAMP, action VARCHAR, file_name VARCHAR, detail VARCHAR);
CREATE TABLE IF NOT EXISTS confirmed_readmissions(
    patient_id VARCHAR, batch_date VARCHAR, confirmed_at TIMESTAMP, PRIMARY KEY (patient_id, batch_date));
CREATE TABLE IF NOT EXISTS accepted_rows(
    patient_id VARCHAR, batch_date VARCHAR, rule VARCHAR, row_sha VARCHAR, accepted_by VARCHAR, accepted_name VARCHAR,
    accepted_at TIMESTAMP, note VARCHAR, PRIMARY KEY (patient_id, batch_date, rule));
"""

Day = namedtuple('Day', 'name number source batch_date sha256')

# The pipeline scripts only read. The app sets this to False, so every connection it opens has the same
# configuration (DuckDB refuses a read-only and a read-write connection to one file in the same process).
READ_ONLY = True


# A connection (engineering/db.py: DuckDB or Postgres, from DB_BACKEND), with the daily-input tables created.
# On DuckDB: read-write for the app (creates the tables); read-only for the pipeline scripts. Another process
# writing at the same moment holds the file briefly, so an open retries for a few seconds (read-only for 5,
# read-write for 10, since the app waits on a pipeline script or a second app process reading the file).
# On Postgres there is no file lock: every connection is read-write and the tables are created on first use.
def connect(read_only=False):
    if dbmod.backend() == 'postgres':
        con = dbmod.connect('postgres')
        _make_schema(con)
        return con
    if read_only and not READ_ONLY:
        read_only = False
    if read_only:
        if not DB_PATH.exists():
            raise SystemExit(f'{_shown(DB_PATH)} not found: no daily inputs yet. '
                             'Add days in the app, or import CSVs with python engineering/maintenance/migrate_daily_inputs.py')
        for attempt in range(20):
            try:
                return dbmod.connect('duckdb', duckdb_path=DB_PATH, read_only=True)
            except duckdb.IOException:
                if attempt == 19:
                    raise
                time.sleep(0.25)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(40):
        try:
            con = dbmod.connect('duckdb', duckdb_path=DB_PATH)
            break
        except duckdb.IOException:
            if attempt == 39:
                raise
            time.sleep(0.25)
    _make_schema(con)
    return con


def _make_schema(con):
    if not dbmod.first_time(con, 'daily_inputs'):
        return
    con.execute(con.ddl(SCHEMA))
    # Databases from before run_date: rows already stored count as entered on their own date.
    if con.has_table('daily_patients') and not con.has_column('daily_patients', RUN_DATE):
        con.execute(f'ALTER TABLE daily_patients ADD COLUMN {RUN_DATE} VARCHAR')
        con.execute(f'UPDATE daily_patients SET {RUN_DATE} = extract_date')
    if con.has_table('daily_patients') and not con.has_column('daily_patients', 'city'):
        con.execute("ALTER TABLE daily_patients ADD COLUMN city VARCHAR DEFAULT ''")
    storage_merge.merge_days(con)      # databases from before old versions moved into archived_days
    import db_init                     # held_rows, the core tables and the view over both
    try:
        db_init.prepare(con)
    except BaseException:
        dbmod.not_done(con, 'daily_inputs')
        raise


# A change to a day moves rows between several tables. On Postgres it is one transaction, and waits for a core rebuild
# that is moving them too. DuckDB has a single writer, and can't use a key again in the transaction that freed it.
@contextmanager
def _saving():
    with recent_cache.writing(), connect() as con:
        if con.backend == 'duckdb':
            yield con
            return
        with con.transaction():
            stored_rows.lock(con)
            yield con


# Whether there is a database to read days from: the DuckDB file, or a reachable Postgres database.
def database_exists():
    if dbmod.backend() == 'postgres':
        try:
            dbmod.connect('postgres').close()
            return True
        except Exception:
            return False
    return DB_PATH.exists()


def _shown(path):
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def day_number(name):
    return int(name[3:].split('_')[0])


def source_label(name):
    return SOURCE_PREFIX + name


def _has_table(con, name):
    return con.has_table(name)


def _log(con, action, name, detail=''):
    con.execute('INSERT INTO ingest_log VALUES (?, ?, ?, ?)', [datetime.now(), action, name, detail])


# ---------------------------------------------------------------- reading (scripts and app)
def days(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'day_files'):
            return []
        rows = con.execute('SELECT file_name, day_number, batch_date, sha256 FROM day_files ORDER BY day_number').fetchall()
    finally:
        if own:
            con.close()
    return [Day(n, d, source_label(n), b, h) for n, d, b, h in rows]


def text(name, con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        row = con.execute('SELECT raw_csv FROM day_files WHERE file_name = ?', [name]).fetchone()
    finally:
        if own:
            con.close()
    if row is None:
        raise KeyError(f'{name} is not in the daily inputs')
    return row[0]


# Every day's raw CSV as {name: text}, in day order, from one connection. Reading the days one by one with text()
# opens a connection per day, which gets slow as days are added.
def texts(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'day_files'):
            return {}
        return dict(con.execute('SELECT file_name, raw_csv FROM day_files ORDER BY day_number').fetchall())
    finally:
        if own:
            con.close()


def read(day):
    return parse_text(text(day.name if isinstance(day, Day) else day))


# A day by its source label (data/fixtures/dayN_patients.csv) from the database. Any other path, such
# as a test file passed to incremental_load.py --previous / --incoming, is read as that file.
def read_source(source):
    source = str(source)
    if source.startswith(SOURCE_PREFIX) and re.fullmatch(r'day\d+_patients\.csv', source[len(SOURCE_PREFIX):]):
        return parse_text(text(source[len(SOURCE_PREFIX):]))
    path = Path(source) if Path(source).is_absolute() else ROOT / source
    with open(path, newline='') as f:
        return parse_text(f.read())


# The next unused patient ID (P and a number, at least 3 digits), past every ID in any current, earlier or
# archived version of a day, and past the highest one ever stored, so a new ID never collides with a patient seen before.
def next_patient_id(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        texts = [r[0] for t in ('day_files', 'archived_days') if _has_table(con, t)
                 for r in con.execute(f'SELECT raw_csv FROM {t}').fetchall()]
        highest = storage_merge.highest_id(con) if _has_table(con, 'app_settings') else 0
    finally:
        if own:
            con.close()
    used = [n for t in texts for n in storage_merge.patient_numbers(t)]
    return f'P{max(used + [highest]) + 1:03d}'


def has_day(name):
    return any(d.name == name for d in days())


def files_by_date(con=None):
    out = {}
    for d in days(con):
        out.setdefault(d.batch_date, []).append(d.name)
    return out


# A patient back the day after a discharge that a person confirmed is a real readmission, as
# {(patient_id, batch_date)}. incremental_load.py doesn't flag these as re-added.
def confirmed_readmissions(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'confirmed_readmissions'):
            return set()
        return {tuple(r) for r in con.execute('SELECT patient_id, batch_date FROM confirmed_readmissions').fetchall()}
    finally:
        if own:
            con.close()


# Rows whose coverage change is waiting for the Insurance Verifier (the app's coverage_cases: a case not yet
# verified), as {(patient_id, batch_date): (case_id, old_value, new_value, changed_on)}. They are the patient's
# rows from the change date on, while their coverage stays at the new value; incremental_load.py and
# coverage_history.py hold them (rule coverage_unverified) until the case is verified. A change with no case (one made
# before verification existed) is not held.
def unverified_coverage_rows(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'coverage_cases'):
            return {}
        held = {}
        for case_id, pid, old, new, start in con.execute(
                "SELECT case_id, patient_id, old_value, new_value, changed_on FROM coverage_cases "
                "WHERE status NOT IN ('verified', 'cancelled', 'draft') "
                'ORDER BY changed_on, case_id').fetchall():
            rows = con.execute('SELECT batch_date, coverage_type FROM stored_rows WHERE patient_id = ? AND batch_date >= ? '
                               "AND batch_date <> 'MISSING' ORDER BY batch_date, row_num", [pid, start]).fetchall()
            for date, cov in rows:
                if (cov or '').strip() != new:
                    break
                held.setdefault((pid, date), (case_id, old, new, start))
        return held
    finally:
        if own:
            con.close()


# Coverage changes the Insurance Verifier verified, as {(patient_id, old_value, new_value, changed_on)}.
# coverage_history.py never holds the coverage period a verified change starts, and doesn't count it as a change.
def verified_coverage_changes(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'coverage_cases'):
            return set()
        return {tuple(r) for r in con.execute("SELECT patient_id, old_value, new_value, changed_on FROM coverage_cases "
                                              "WHERE status = 'verified'").fetchall()}
    finally:
        if own:
            con.close()


# Held rows a reviewer accepted as they are (Rows to review), as {(patient_id, batch_date, rule): row_sha}.
# incremental_load.py releases such a row instead of holding it, while its values still match row_sha: an edit to
# the row needs a fresh accept. Only rules for values that are valid but suspicious can be accepted.
ACCEPTABLE_RULES = ('sex_changed', 'birth_date_changed', 'possible_patient_id_mixup', 'coverage_reverted')
ROW_KEY_COLUMNS = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'extract_date']


def row_sha(values):
    """A held row's fingerprint: its patient, identity, coverage and date values."""
    text = '|'.join(str(values.get(c) if values.get(c) is not None else '').strip() for c in ROW_KEY_COLUMNS)
    return hashlib.sha256(text.encode()).hexdigest()


def accepted_rows(con=None):
    own = con is None
    con = con or connect(read_only=True)
    try:
        if not _has_table(con, 'accepted_rows'):
            return {}
        return {(p, d, r): h for p, d, r, h in con.execute('SELECT patient_id, batch_date, rule, row_sha FROM accepted_rows')
                .fetchall()}
    finally:
        if own:
            con.close()


def accept_row(patient_id, date, rule, values, user, note):
    if rule not in ACCEPTABLE_RULES:
        raise ValueError(f'{rule} can\'t be accepted as is: correct the row instead')
    if not (note or '').strip():
        raise ValueError('Say why the row is right as it is.')
    with connect() as con:
        con.execute('DELETE FROM accepted_rows WHERE patient_id = ? AND batch_date = ? AND rule = ?', [patient_id, date, rule])
        con.execute('INSERT INTO accepted_rows VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    [patient_id, date, rule, row_sha(values), user['username'], user['name'], datetime.now(), note.strip()])
        _log(con, 'row accepted as is', '', f'{patient_id} on {date} ({rule}) by {user["name"]}: {note.strip()}')


def confirm_readmission(patient_id, date, confirmed=True):
    with connect() as con:
        con.execute('DELETE FROM confirmed_readmissions WHERE patient_id = ? AND batch_date = ?', [patient_id, date])
        if confirmed:
            con.execute('INSERT INTO confirmed_readmissions VALUES (?, ?, ?)', [patient_id, date, datetime.now()])
        _log(con, 'readmission confirmed' if confirmed else 'readmission unconfirmed', '', f'{patient_id} on {date}')


# ---------------------------------------------------------------- legacy CSVs and migration
def _file_text(path):
    with open(path, newline='') as f:
        return f.read()


# Every daily CSV still on disk and how it compares with the database:
# fixture files: 'new' (not in the database), 'same' (identical), 'conflict' (different content);
# old archive files: 'archive-new' or 'archive-same'.
def legacy_files():
    out = []
    con = connect(read_only=True) if database_exists() or not READ_ONLY else None
    try:
        current = dict(con.execute('SELECT file_name, sha256 FROM day_files').fetchall()) \
            if con and _has_table(con, 'day_files') else {}
        archived = {r[0] for r in con.execute('SELECT archive_id FROM archived_days').fetchall()} \
            if con and _has_table(con, 'archived_days') else set()
    finally:
        if con:
            con.close()
    for f in day_files(LEGACY_FIXTURES):
        h = sha(_file_text(f))
        status = 'new' if f.name not in current else ('same' if current[f.name] == h else 'conflict')
        out.append({'path': f, 'name': f.name, 'status': status})
    for f in sorted(LEGACY_ARCHIVE.glob('*_day*_patients.csv')) if LEGACY_ARCHIVE.exists() else []:
        out.append({'path': f, 'name': f.name, 'status': 'archive-same' if f.stem in archived else 'archive-new'})
    return out


def pending():
    return [f for f in legacy_files() if f['status'] in ('new', 'conflict')]


# Called by every script before it reads days. Only the database is checked; CSVs on disk are ignored.
def require_database():
    if not database_exists():
        # The address holds a password, and this message ends up in the pipeline logs shown in the app.
        where = 'The Postgres database in DATABASE_URL' if dbmod.backend() == 'postgres' else str(_shown(DB_PATH))
        raise SystemExit(f'{where} not found: no daily inputs yet. Add days in the app.')


# run_date for each row of a day being saved. A run_date already in the file is kept. A row that was
# already in the saved version of this day (same patient_id and extract_date) keeps its run_date, or its
# extract_date if it was saved before run_date existed. Any other row is new, so it was entered today
# (never before the day it describes, for days dated ahead of the clock).
def _run_dates(df, old_raw, keep_dates):
    today = datetime.now().date().isoformat()
    before = {}
    if old_raw is not None:
        prev, _ = parse_text(old_raw)
        for _, r in prev.iterrows():
            ext = str(r.get('extract_date', ''))
            before.setdefault((str(r.get('patient_id', '')), ext), []).append(str(r.get(RUN_DATE) or '') or ext)
    out = []
    for _, r in df.iterrows():
        ext = str(r.get('extract_date', '') or '')
        given = str(r.get(RUN_DATE, '') or '').strip()
        earlier = before.get((str(r.get('patient_id', '')), ext))
        if given:
            out.append(given)
        elif earlier:
            out.append(earlier.pop(0))
        elif keep_dates:
            out.append(ext)
        else:
            out.append(max(today, ext) if len(ext) == 10 else today)
    return out


# Keep the version of a day that is about to be replaced or edited.
def _keep_version(con, name, number, date, row_count, sha256, raw, source, ingested_at, action):
    now = datetime.now()
    con.execute("INSERT INTO archived_days VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'edited')",
                [f'version_{now:%Y%m%d_%H%M%S_%f}_{name.removesuffix(".csv")}', name, number, date, row_count, sha256, raw,
                 source, ingested_at, now, action])


# keep_dates: rows that have no run_date count as entered on their own date (importing old CSVs,
# restoring an archived day).
def _put(con, name, raw, source, action, keep_dates=False):
    old = con.execute('SELECT * FROM day_files WHERE file_name = ?', [name]).fetchone()
    if old:
        _keep_version(con, *old, action)
    df, malformed = parse_text(raw)
    if len(df.columns):
        dates = _run_dates(df, old[5] if old else None, keep_dates)
        # A new or edited day's stored text carries run_date too (malformed rows are kept as they were). An
        # imported or restored day's text is stored unchanged, since its rows' run_dates follow from it.
        if not keep_dates and (RUN_DATE not in df.columns or list(df[RUN_DATE]) != dates):
            df[RUN_DATE] = dates
            # With one more column, a row that had one value too many would suddenly fit: it stays one too long.
            out = io.StringIO()
            csv.writer(out, lineterminator='\n').writerows(f + [''] * (len(f) == len(df.columns)) for f in malformed)
            raw = df.to_csv(index=False) + out.getvalue()
        df[RUN_DATE] = dates
    date = batch_date(df)
    con.execute('DELETE FROM day_files WHERE file_name = ?', [name])
    con.execute('INSERT INTO day_files VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                [name, day_number(name), date, len(df), sha(raw), raw, source, datetime.now()])
    storage_merge.remember_ids(con, [raw])
    rows = df.reindex(columns=stored_rows.ROW_COLUMNS).fillna('')
    stored_rows.hold_day(con, name, rows.values.tolist())


# Import legacy CSVs. keep maps a conflicting day's name to 'file' or 'database'; a conflict without a
# choice is left where it is and reported. Every imported day is read back and compared byte for byte.
# Files that are in the database afterwards are moved to backup_dir (nothing is deleted).
def migrate(keep=None, backup_dir=None):
    keep = keep or {}
    backup_dir = backup_dir or ROOT / f'data/migration_backup_{datetime.now():%Y%m%d_%H%M%S}'
    report = []
    found = legacy_files()
    with _saving() as con:
        for f in found:
            raw = _file_text(f['path'])
            status, done = f['status'], None
            if status == 'new' or (status == 'conflict' and keep.get(f['name']) == 'file'):
                _put(con, f['name'], raw, 'imported from data/fixtures', 'replaced by CSV during migration', keep_dates=True)
                done = 'imported' if status == 'new' else 'conflict: kept the CSV (database version saved in history)'
                _log(con, 'migrated', f['name'], done)
                stored = con.execute('SELECT raw_csv FROM day_files WHERE file_name = ?', [f['name']]).fetchone()[0]
                if stored != raw or parse_text(stored)[0].to_dict() != parse_text(raw)[0].to_dict():
                    raise RuntimeError(f'{f["name"]} did not read back identically; nothing more was imported')
            elif status == 'conflict' and keep.get(f['name']) == 'database':
                df, _ = parse_text(raw)
                _keep_version(con, f['name'], day_number(f['name']), batch_date(df), len(df), sha(raw), raw,
                              'CSV not imported (database kept)', None, 'conflict resolved: database kept')
                storage_merge.remember_ids(con, [raw])
                done = 'conflict: kept the database (CSV saved in history)'
                _log(con, 'migrated', f['name'], done)
            elif status == 'conflict':
                report.append({'file': str(f['path'].relative_to(ROOT)), 'result': 'CONFLICT, left in place: choose file or database'})
                continue
            elif status == 'archive-new':
                m = re.fullmatch(r'(\d{8}_\d{6})_(day\d+_patients\.csv)', f['name'])
                name, when = (m.group(2), datetime.strptime(m.group(1), '%Y%m%d_%H%M%S')) if m else (f['name'], datetime.now())
                df, _ = parse_text(raw)
                storage_merge.remember_ids(con, [raw])
                con.execute("INSERT INTO archived_days VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'archived')",
                            [f['path'].stem, name, day_number(name), batch_date(df), len(df), sha(raw), raw,
                             'imported from data/app_archive', None, when, 'archived before migration'])
                done = 'imported into archived days'
                _log(con, 'migrated', name, f'{done} ({f["name"]})')
            else:
                done = 'already in the database (identical)'
            dest = backup_dir / f['path'].parent.relative_to(ROOT / 'data') / f['path'].name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(f['path'], dest)
            report.append({'file': str(f['path'].relative_to(ROOT)), 'result': done,
                           'moved to': str(dest.relative_to(ROOT))})
    return report


# ---------------------------------------------------------------- writing (app)
# Day 1's date. Every day is named after its distance from it (dayN = day 1 + N-1 days).
def anchor_date(con=None):
    for d in days(con):
        t = pd.to_datetime(d.batch_date, format='%Y-%m-%d', errors='coerce')
        if not pd.isna(t):
            return (t - timedelta(days=d.number - 1)).date()
    return None


# Where a day with this date would be saved, and what is in the way: {'file_name', 'existing' (a day
# already holding this date), 'shift' (days to renumber every day by, when the date is before day 1), 'error'}.
def plan_day(date):
    date = pd.Timestamp(date).date()
    existing = files_by_date().get(date.isoformat(), [])
    if existing:
        return {'file_name': existing[0], 'existing': existing[0], 'shift': 0, 'error': None}
    error = None
    if date > datetime.now().date():     # its arrivals would be admitted after today, which stops every day's release
        error = f'{dates.shown(date)} hasn\'t happened yet, so it can\'t be saved. Pick the right date; the rows stay as entered.'
    anchor = anchor_date()
    if anchor is None:
        return {'file_name': 'day1_patients.csv', 'existing': None, 'shift': 0, 'error': error}
    n = (date - anchor).days + 1
    shift = max(0, 1 - n)
    name = f'day{n + shift}_patients.csv'
    if not error and not shift and has_day(name):
        error = f'{name} already exists but does not hold {date}; fix its extract_date first (see the Gates tab)'
    return {'file_name': name, 'existing': None, 'shift': shift, 'error': error}


# Rename every dayN to day(N+shift), highest first so no name collides.
def _renumber(con, shift):
    for d in reversed(days(con)):
        new = f'day{d.number + shift}_patients.csv'
        con.execute('UPDATE day_files SET file_name = ?, day_number = ? WHERE file_name = ?', [new, d.number + shift, d.name])
        stored_rows.rename_day(con, d.name, new)
        _log(con, 'renumbered', new, f'was {d.name}')


# Save one day's CSV text for this date. Raises ValueError instead of overwriting or renumbering unless
# the caller passed replace / renumber after the user confirmed.
def save_day(raw, date, source, replace=False, renumber=False, keep_dates=False):
    raw = dates.normalize_csv(raw)      # 03/22/1985, 1985/03/22, 22-03-1985 ... are stored as 1985-03-22
    found = batch_date(parse_text(raw)[0])
    if found != pd.Timestamp(date).date().isoformat():
        raise ValueError(f'the rows are dated {found}, not {pd.Timestamp(date).date()}; nothing was saved')
    plan = plan_day(date)
    if plan['error']:
        raise ValueError(plan['error'])
    if plan['existing'] and not replace:
        raise ValueError(f'{date} is already saved as {plan["existing"]}; tick "replace" to overwrite it')
    if plan['shift'] and not renumber:
        raise ValueError(f'{date} is before day 1; every day would be renumbered by +{plan["shift"]}')
    with _saving() as con:
        if plan['shift']:
            _renumber(con, plan['shift'])
        _put(con, plan['file_name'], raw, source, 'replaced', keep_dates)
        _log(con, 'replaced' if plan['existing'] else 'added', plan['file_name'], f'{date} from {source}')
    return plan['file_name']


# Overwrite an existing day in place (fixing a row, adding a column). The old version goes to history.
def write_day(name, raw, source):
    raw = dates.normalize_csv(raw)
    with _saving() as con:
        if not con.execute('SELECT count(*) FROM day_files WHERE file_name = ?', [name]).fetchone()[0]:
            raise ValueError(f'{name} is not in the daily inputs')
        _put(con, name, raw, source, 'edited')
        _log(con, 'edited', name, source)


# Take a day out of the pipeline. It is kept in archived_days and can be restored for 7 days (storage_limits.py).
def archive_day(name, reason):
    archive_id = f'{datetime.now():%Y%m%d_%H%M%S_%f}_{name.removesuffix(".csv")}'
    with _saving() as con:
        n = con.execute('''INSERT INTO archived_days SELECT ?, file_name, day_number, batch_date, row_count, sha256,
                               raw_csv, source, ingested_at, ?, ?, 'archived' FROM day_files WHERE file_name = ?''',
                        [archive_id, datetime.now(), reason, name]).fetchone()[0]
        if not n:
            raise ValueError(f'{name} is not in the daily inputs')
        con.execute('DELETE FROM day_files WHERE file_name = ?', [name])
        stored_rows.drop_day(con, name)
        _log(con, 'archived', name, f'{reason}; kept as archived day {archive_id}')
    return archive_id


# Put an archived day back, under the name its date gets now (renumbering when needed).
def restore_day(archive_id, replace=False, renumber=False):
    with connect() as con:
        row = con.execute('SELECT raw_csv, batch_date FROM archived_days WHERE archive_id = ? AND kind = \'archived\'', [archive_id]).fetchone()
    if row is None:
        raise ValueError(f'no archived day {archive_id}')
    # A restored day keeps its run_dates; one archived before run_date existed counts as entered on time.
    name = save_day(row[0], row[1], f'restored from archive {archive_id}', replace=replace, renumber=renumber,
                    keep_dates=True)
    with connect() as con:
        con.execute('DELETE FROM archived_days WHERE archive_id = ?', [archive_id])
        _log(con, 'restored', name, f'from archived day {archive_id}')
    return name


def archived():
    with connect() as con:
        return con.execute('''SELECT archive_id, file_name, batch_date, row_count, reason, archived_at
                              FROM archived_days WHERE kind = 'archived' ORDER BY archived_at DESC''').df()


def versions(name=None):
    with connect() as con:
        return con.execute(f'''SELECT file_name, batch_date, sha256, source, ingested_at, archived_at AS replaced_at, reason
                               FROM archived_days WHERE kind = 'edited' {"AND file_name = ?" if name else ""}
                               ORDER BY archived_at DESC''', [name] if name else []).df()
