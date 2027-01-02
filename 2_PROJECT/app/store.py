# The Streamlit app's store, in the database engineering/db.py connects to (Postgres, or DuckDB data/warehouse.duckdb).
# Daily patient inputs live in the database only; the shared engineering/daily_inputs.py reads and writes
# them (the pipeline scripts use the same module). This file adds the app's own tables:
#   pipeline_runs   one row per full pipeline run, with the run record (steps, status, rows to review, changes; only a
#                   summary after 30 days, storage_limits.py) and how many flags it found, opened and resolved
#   gold_*          the last released gold tables (written only when a run is not RED)
#   flags           persistent flag tracking (see flags.py)
#   coverage_cases  one row per coverage change sent for verification: who sent and verified it, when each step
#                   happened, how often it was sent back, and the newest Health Insurance Change Form PDF
#                   (coverage_cases.py, coverage_forms.py). pdf_source says whether the form was filled in on the
#                   page ('filled') or uploaded as a PDF ('uploaded')
#   notifications   messages to the people working on a case
#   duplicate_reviews  what a person decided about two patient IDs that may be one person (duplicate_patients.py)
#   change_requests maker/checker requests to change roster rows entered before today (see approvals.py)
# Tables from before the merge (flag_events, coverage_forms and others) are copied in once: storage_merge.py.
from pathlib import Path
from datetime import datetime
import importlib, json, re, sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'engineering'))
import db as dbmod


# Streamlit only reloads edited modules inside app/, and the hosted app keeps running when a new version is pushed. When a
# file in engineering/ has changed since this process last looked, load those modules again, each after the ones it uses,
# and let the database upgrades run again. db.py is left out, because it holds the open connections: restart the app after
# changing it. It also keeps the note of which version is loaded.
def _load_changed_code():
    now = {f.name: f.stat().st_mtime_ns for f in (ROOT / 'engineering').glob('*.py')}
    if getattr(dbmod, 'CODE_LOADED', None) == now:
        return
    for name in ('dates', 'patient_checks', 'stored_rows', 'patient_master', 'storage_merge', 'storage_limits', 'recent_cache',
                 'cities', 'duplicate_patients', 'rows_to_check', 'daily_inputs', 'core_rules', 'db_init', 'quick_check'):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
    dbmod.forget_schemas()
    dbmod.CODE_LOADED = now


_load_changed_code()
import daily_inputs, duplicate_patients, patient_master, recent_cache, storage_limits, storage_merge
importlib.reload(daily_inputs)
from daily_inputs import (DAY_COLUMNS, DB_PATH, day_number, files_by_date, plan_day, archive_day, restore_day,
                          archived, versions, has_day,
                          confirm_readmission, confirmed_readmissions)
from stored_rows import ENTERED_COLUMNS
from patient_checks import MISSING, as_text, batch_date, parse_text as parse_csv
from dates import normalize_csv as normalize_dates   # any readable date -> stored YYYY-MM-DD

# The app writes, so every connection it opens is read-write (see daily_inputs.READ_ONLY).
daily_inputs.READ_ONLY = False
DbError = daily_inputs.dbmod.Error   # a database error from either backend


def backend_label():
    return 'Postgres' if daily_inputs.dbmod.backend() == 'postgres' else 'DuckDB'

APP_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS coverage_cases(
    case_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, new_value VARCHAR, changed_on VARCHAR,
    status VARCHAR, multiple_changes BOOLEAN, change_count INTEGER, submitted_by VARCHAR, submitted_name VARCHAR,
    submitted_role VARCHAR, submitted_at TIMESTAMP, updated_at TIMESTAMP, request_id VARCHAR,
    {storage_merge.columns_sql(storage_merge.CASE_COLUMNS)});
CREATE TABLE IF NOT EXISTS notifications(
    note_id VARCHAR PRIMARY KEY, to_user VARCHAR, to_role VARCHAR, case_id VARCHAR, message VARCHAR,
    created_at TIMESTAMP, read_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS change_requests(
    request_id VARCHAR PRIMARY KEY, kind VARCHAR, summary VARCHAR, payload VARCHAR, dates VARCHAR, base VARCHAR,
    requested_by VARCHAR, requested_name VARCHAR, requested_role VARCHAR, requested_at TIMESTAMP, status VARCHAR,
    decided_by VARCHAR, decided_name VARCHAR, decided_role VARCHAR, decided_at TIMESTAMP, note VARCHAR);
{duplicate_patients.TABLE};
CREATE TABLE IF NOT EXISTS pipeline_runs(
    run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, status VARCHAR, released BOOLEAN, record VARCHAR,
    {storage_merge.columns_sql(storage_merge.RUN_COLUMNS)});
CREATE TABLE IF NOT EXISTS flags(
    flag_id VARCHAR PRIMARY KEY, patient_id VARCHAR, batch_date VARCHAR, rule VARCHAR, file_name VARCHAR,
    held BOOLEAN, detail VARCHAR, status VARCHAR,
    first_flagged_at TIMESTAMP, first_flagged_run VARCHAR, opened_at TIMESTAMP,
    last_seen_at TIMESTAMP, last_seen_run VARCHAR,
    correction_saved_at TIMESTAMP, resolved_at TIMESTAMP, resolved_run VARCHAR, resolution VARCHAR,
    source VARCHAR, verified_at TIMESTAMP, resolution_method VARCHAR, review_note VARCHAR,
    {storage_merge.columns_sql(storage_merge.FLAG_COLUMNS)});
CREATE TABLE IF NOT EXISTS app_settings(
    name VARCHAR PRIMARY KEY, value VARCHAR, updated_by VARCHAR, updated_at TIMESTAMP);
"""


def connect():
    con = daily_inputs.connect()
    if daily_inputs.dbmod.first_time(con, 'app'):
        prepare(con)
    return con


# Create the app's tables, and bring a database made by an earlier version up to date.
def prepare(con):
    storage_merge.before_schema(con)
    con.execute(con.ddl(APP_SCHEMA))
    _upgrade_flags(con)
    _upgrade_forms(con)
    _upgrade_case_ids(con)
    storage_merge.merge_app(con, new_case_id)


# A coverage case's ID: CASE_<patient>_<date of the change>, e.g. CASE_P001_2026-11-06. A patient can have a second
# case for the same date (the first was verified, then the change came back): it gets _2, _3 and so on. Change
# requests (approvals.py) take their IDs from the same numbering, so a case and a request never share an ID: the
# second record of either kind for that patient and date gets _2.
def new_case_id(con, patient_id, changed_on):
    base = f'CASE_{patient_id}_{changed_on}'
    taken = {r[0] for r in con.execute('SELECT case_id FROM coverage_cases WHERE starts_with(case_id, ?) UNION '
                                       'SELECT request_id FROM change_requests WHERE starts_with(request_id, ?)',
                                       [base, base]).fetchall()}
    n = 1
    while (base if n == 1 else f'{base}_{n}') in taken:
        n += 1
    return base if n == 1 else f'{base}_{n}'


# Cases opened before IDs said whose they were (CASE_<timestamp>) are renamed once, oldest first, and the new ID
# replaces the old one wherever it was kept: the case log, notifications, form notes, flags and run records.
def _upgrade_case_ids(con):
    since = 'submitted_at' if con.has_column('coverage_cases', 'submitted_at') else 'created_at'   # before the merge
    old = [r for r in con.execute(f'SELECT case_id, patient_id, changed_on FROM coverage_cases ORDER BY {since}')
           .fetchall() if re.fullmatch(r'CASE_\d{8}_\d{6}_\d+', r[0])]
    rest = ', '.join(c for c in con.columns('coverage_cases') if c != 'case_id')
    for case_id, pid, changed_on in old:
        new = new_case_id(con, pid, changed_on)
        con.execute(f'INSERT INTO coverage_cases (case_id, {rest}) SELECT ?, {rest} FROM coverage_cases WHERE case_id = ?',
                    [new, case_id])
        con.execute('DELETE FROM coverage_cases WHERE case_id = ?', [case_id])
        for table, id_col, text_cols in [('coverage_case_events', 'case_id', ['detail']),
                                         ('notifications', 'case_id', ['message']), ('coverage_forms', None, ['note']),
                                         ('flags', None, ['resolution']), ('flag_events', None, ['detail']),
                                         ('pipeline_runs', None, ['record']), ('coverage_cases', None, ['pdf_note'])]:
            if not con.has_table(table):      # merged into another table
                continue
            if id_col:
                con.execute(f'UPDATE {table} SET {id_col} = ? WHERE {id_col} = ?', [new, case_id])
            for col in text_cols:
                if not con.has_column(table, col):
                    continue
                con.execute(f'UPDATE {table} SET {col} = replace({col}, ?, ?) WHERE strpos({col}, ?) > 0',
                            [case_id, new, case_id])


# Forms stored before coverage_forms had a source column: a form filled in on the page was always saved with
# "_filled_" in its file name, so every other form was uploaded.
def _upgrade_forms(con):
    if not con.has_table('coverage_forms'):
        return
    con.execute('ALTER TABLE coverage_forms ADD COLUMN IF NOT EXISTS source VARCHAR')
    con.execute("UPDATE coverage_forms SET source = CASE WHEN file_name LIKE '%\\_filled\\_%' ESCAPE '\\' "
                "THEN 'filled' ELSE 'uploaded' END WHERE source IS NULL")


# Flags saved by the first version of flag tracking (fixed_at, no source / verified_at / review state). Done
# once, when fixed_at is still there. Every row and event is kept: fixed_at becomes correction_saved_at, and a
# flag that version resolved without evidence of a fix (its day archived or re-dated, other days changed, or
# no change found) is unresolved again as needs_review, with an event saying why.
def _upgrade_flags(con):
    if not con.has_column('flags', 'fixed_at'):
        return
    con.execute('ALTER TABLE flags RENAME COLUMN fixed_at TO correction_saved_at')
    for col, kind in [('source', 'VARCHAR'), ('verified_at', 'TIMESTAMP'), ('resolution_method', 'VARCHAR'),
                      ('review_note', 'VARCHAR')]:
        con.execute(f'ALTER TABLE flags ADD COLUMN IF NOT EXISTS {col} {kind}')
    for col, kind in [('checked', 'VARCHAR'), ('needs_review', 'INTEGER')]:
        con.execute(f'ALTER TABLE flag_syncs ADD COLUMN IF NOT EXISTS {col} {kind}')
    con.execute("UPDATE flags SET source = 'intake' WHERE source IS NULL")
    con.execute("UPDATE flag_syncs SET checked = CASE WHEN complete THEN 'intake' ELSE '' END WHERE checked IS NULL")
    con.execute("""UPDATE flags SET verified_at = resolved_at, resolution_method = CASE WHEN resolution LIKE 'Confirmed%'
                   THEN 'readmission_confirmed' ELSE 'correction' END
                   WHERE status = 'resolved' AND (resolution LIKE 'Corrected:%' OR resolution LIKE 'Confirmed%')""")
    unproven = con.execute("""SELECT flag_id, resolution FROM flags WHERE status = 'resolved' AND resolution_method IS NULL""").fetchall()
    for fid, text in unproven:
        note = (f'Earlier marked resolved automatically ({text}), but nothing shows it was corrected. Review it and '
                'resolve it here if nothing more is needed.')
        con.execute("""UPDATE flags SET status = 'needs_review', review_note = ?, correction_saved_at = NULL,
                       resolved_at = NULL, resolved_run = NULL, resolution = NULL WHERE flag_id = ?""", [note, fid])
        con.execute('INSERT INTO flag_events (flag_id, event_at, run_id, event, detail) VALUES (?, ?, NULL, ?, ?)',
                    [fid, datetime.now(), 'needs_review', note])


def _log(con, action, name, detail=''):
    con.execute('INSERT INTO ingest_log VALUES (?, ?, ?, ?)', [datetime.now(), action, name, detail])


# Archived days and run reports past their time go (storage_limits.py). Called on every page; it works once a day. A database
# error waits for the next page: nobody should be kept out of the app by a clean-up.
def keep_limits():
    try:
        with connect() as con:
            storage_limits.daily(con)
    except DbError as e:
        print(f'storage_limits: {e}', file=sys.stderr)


def list_days():
    with connect() as con:
        return con.execute("""SELECT day_number, file_name, batch_date, row_count, source, ingested_at
                              FROM day_files ORDER BY day_number""").df()


SETTINGS_TABLE = ('CREATE TABLE IF NOT EXISTS app_settings(name VARCHAR PRIMARY KEY, value VARCHAR, '
                  'updated_by VARCHAR, updated_at TIMESTAMP)')


# Switches an admin sets in the app, e.g. csv_upload ('on' while entering rows on the page isn't working).
def setting(name, default=''):
    with connect() as con:
        con.execute(SETTINGS_TABLE)   # the table may be newer than this database
        row = con.execute('SELECT value FROM app_settings WHERE name = ?', [name]).fetchone()
    return row[0] if row else default


def set_setting(name, value, by):
    with connect() as con:
        con.execute('INSERT INTO app_settings VALUES (?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET '
                    'value = excluded.value, updated_by = excluded.updated_by, updated_at = excluded.updated_at',
                    [name, value, by, datetime.now()])
        daily_inputs._log(con, 'setting', name, f'{value} by {by}')


# The same table for something the app itself keeps, which isn't an admin's choice and so isn't logged as one.
def keep_setting(name, value):
    with connect() as con:
        con.execute(SETTINGS_TABLE)
        con.execute('INSERT INTO app_settings VALUES (?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET '
                    'value = excluded.value, updated_at = excluded.updated_at', [name, value, 'app', datetime.now()])


def query(sql, params=None):
    with connect() as con:
        return con.execute(sql, params or []).df()


def ingest_log(limit=200):
    return query('SELECT * FROM ingest_log ORDER BY logged_at DESC LIMIT ?', [limit])


# The last 7 days come from Redis (engineering/recent_cache.py), older ones from the database.
def read_day(name):
    return parse_csv(day_text(name))


def day_text(name):
    cached = recent_cache.text(name)
    return daily_inputs.text(name) if cached is None else cached


# The stored rows from first to last (YYYY-MM-DD), by date and row number: from Redis when it holds the whole range.
def day_rows(first, last):
    cached = recent_cache.rows(first, last)
    return cached if cached is not None else query(
        'SELECT * FROM stored_rows WHERE batch_date BETWEEN ? AND ? ORDER BY batch_date, row_num', [first, last])


# The last 7 dates that have patients, oldest first: the ones Redis holds, or worked out from the database without it.
def recent_dates():
    held = recent_cache.dates()
    if held:
        return held
    with connect() as con:
        return recent_cache.latest_dates(con)


# Every day's raw CSV as {name: text}, in day order, over one connection.
def day_texts():
    return daily_inputs.texts()


def save_day(text, date, source, replace=False, renumber=False):
    return daily_inputs.save_day(text, date, source, replace=replace, renumber=renumber)


def next_patient_id():
    return daily_inputs.next_patient_id()


# Overwrite an existing day in place (fixing a row, adding a column); the old version goes to history.
def write_day(name, df, source):
    daily_inputs.write_day(name, df.to_csv(index=False), source)


# ---------------------------------------------------------------- pipeline runs and releases
def save_run(record):
    with connect() as con:
        con.execute('INSERT INTO pipeline_runs (run_id, started_at, status, released, record, days_checked) '
                    'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (run_id) DO UPDATE SET '
                    'started_at = excluded.started_at, status = excluded.status, released = excluded.released, '
                    'record = excluded.record, days_checked = excluded.days_checked',
                    [record['run_id'], record['started_at'], record['status'], record['released'],
                     json.dumps(record, default=str),
                     None if record.get('day_files') is None else len(record['day_files'])])


# {day file: its date}.
def file_dates():
    return dict(query('SELECT file_name, batch_date FROM day_files').values.tolist())


def runs():
    return query('SELECT run_id, started_at, status, released FROM pipeline_runs ORDER BY started_at DESC')


# first, last (YYYY-MM-DD): the latest run that started on one of those dates.
def latest_run(first='', last=''):
    where, dates = ('WHERE CAST(started_at AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)', [first, last]) if first else ('', [])
    with connect() as con:
        row = con.execute(f'SELECT record FROM pipeline_runs {where} ORDER BY started_at DESC LIMIT 1', dates).fetchone()
    return json.loads(row[0]) if row else None


# The run before this one, or None.
def previous_run(run_id):
    with connect() as con:
        row = con.execute('''SELECT record FROM pipeline_runs WHERE started_at <
                             (SELECT started_at FROM pipeline_runs WHERE run_id = ?) ORDER BY started_at DESC LIMIT 1''',
                          [run_id]).fetchone()
    return json.loads(row[0]) if row else None


# The released gold tables, and the file a pipeline run makes each one from. The files are only the run's working copies:
# they are not in git, and a hosted app loses them whenever it restarts. So pages read released(), never the files.
RELEASED = {'decision_ready_admissions': 'data/gold/decision_ready_admissions.csv',
            'patients': 'data/silver/patients.csv',
            'facilities': 'data/silver/facilities.csv',
            'admission_coverage': 'data/gold/admission_coverage.csv',
            'scd2_coverage_history': 'data/gold/scd2_coverage_history.csv'}


def read_csv(rel):
    path = ROOT / rel
    if not path.exists() or not path.read_text().strip():
        return pd.DataFrame()
    return pd.read_csv(path, dtype=str, keep_default_na=False)


# A released gold table from the database, as text with '' for blank, like its file. Before anything has been released
# it is the file, if the pipeline was run from the command line.
def released(name):
    with connect() as con:
        if con.has_table(f'gold_{name}'):
            df = con.df(f'SELECT * FROM gold_{name}').drop(columns='run_id', errors='ignore')
            return df.astype(object).where(df.notna(), '').astype(str)
    return read_csv(RELEASED[name])


# Copy this run's gold tables into the database as the released version.
def publish(run_id, tables):
    with connect() as con:
        for name, df in tables.items():
            con.write_frame(f'gold_{name}', df.assign(run_id=run_id))
        _log(con, 'released gold', '', f'{run_id}: {", ".join(tables)}')
