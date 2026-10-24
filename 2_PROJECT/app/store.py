# DuckDB store for the Streamlit app (data/warehouse.duckdb).
# data/fixtures/dayN_patients.csv stays the source every pipeline script reads, so each day saved in
# the app is written there as a CSV and mirrored into DuckDB:
#   day_files       one row per day file: day number, batch date, row count, raw CSV text, where it came from
#   daily_patients  every row of every day file, one row per source row
#   ingest_log      every add / replace / edit / archive / rename done through the app or seen on disk
#   pipeline_runs   one row per full pipeline run, with the run record (steps, status, rows to review, changes)
#   gold_*          the last released gold tables (written only when a run is not RED)
# sync() makes DuckDB match the fixtures folder, so a file added or deleted by hand is picked up too.
from pathlib import Path
from datetime import datetime, timedelta
import csv, hashlib, io, json, shutil, sys
import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'data/fixtures'
ARCHIVE = ROOT / 'data/app_archive'
DB_PATH = ROOT / 'data/warehouse.duckdb'

sys.path.insert(0, str(ROOT / 'engineering'))
from patient_checks import MISSING, as_text, batch_date, day_files

# Columns a day file needs: incremental_load.py's required columns plus the two run_patient_tracking.py
# uses to build admissions.
DAY_COLUMNS = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type', 'extract_date']

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS day_files(
    file_name VARCHAR PRIMARY KEY, day_number INTEGER, batch_date VARCHAR, row_count INTEGER,
    sha256 VARCHAR, raw_csv VARCHAR, source VARCHAR, ingested_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS daily_patients(
    file_name VARCHAR, day_number INTEGER, batch_date VARCHAR, row_num INTEGER,
    {', '.join(f'{c} VARCHAR' for c in DAY_COLUMNS)});
CREATE TABLE IF NOT EXISTS ingest_log(logged_at TIMESTAMP, action VARCHAR, file_name VARCHAR, detail VARCHAR);
CREATE TABLE IF NOT EXISTS pipeline_runs(
    run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, status VARCHAR, released BOOLEAN, record VARCHAR);
"""


def connect():
    con = duckdb.connect(str(DB_PATH))
    con.execute(SCHEMA)
    return con


# Read CSV text the way patient_checks.read_batch reads a file: rows whose field count
# doesn't match the header are set aside as malformed.
def parse_csv(text):
    lines = [r for r in csv.reader(io.StringIO(text)) if any(v.strip() for v in r)]
    header, rows = (lines[0], lines[1:]) if lines else ([], [])
    good = [r for r in rows if len(r) == len(header)]
    return pd.DataFrame(good, columns=header, dtype=str), [r for r in rows if len(r) != len(header)]


def day_number(name):
    return int(name[3:].split('_')[0])


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _log(con, action, name, detail=''):
    con.execute('INSERT INTO ingest_log VALUES (?, ?, ?, ?)', [datetime.now(), action, name, detail])


def _upsert(con, name, text, source):
    df, _ = parse_csv(text)
    date = batch_date(df)
    con.execute('DELETE FROM day_files WHERE file_name = ?', [name])
    con.execute('DELETE FROM daily_patients WHERE file_name = ?', [name])
    con.execute('INSERT INTO day_files VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                [name, day_number(name), date, len(df), _sha(text), text, source, datetime.now()])
    rows = df.reindex(columns=DAY_COLUMNS).fillna('')
    rows.insert(0, 'row_num', range(1, len(rows) + 1))
    rows.insert(0, 'batch_date', date)
    rows.insert(0, 'day_number', day_number(name))
    rows.insert(0, 'file_name', name)
    con.register('incoming_rows', rows)
    con.execute('INSERT INTO daily_patients SELECT * FROM incoming_rows')
    con.unregister('incoming_rows')


# Make DuckDB match data/fixtures: new or changed files are (re)loaded, deleted files are dropped.
def sync():
    with connect() as con:
        known = dict(con.execute('SELECT file_name, sha256 FROM day_files').fetchall())
        on_disk = {f.name: f for f in day_files(FIXTURES)}
        for name, f in on_disk.items():
            text = f.read_text()
            if known.get(name) != _sha(text):
                _upsert(con, name, text, 'fixtures folder' if name not in known else 'changed on disk')
                _log(con, 'loaded from folder' if name not in known else 'changed on disk', name)
        for name in set(known) - set(on_disk):
            con.execute('DELETE FROM day_files WHERE file_name = ?', [name])
            con.execute('DELETE FROM daily_patients WHERE file_name = ?', [name])
            _log(con, 'removed from folder', name)


def list_days():
    with connect() as con:
        return con.execute("""SELECT day_number, file_name, batch_date, row_count, source, ingested_at
                              FROM day_files ORDER BY day_number""").df()


def query(sql, params=None):
    with connect() as con:
        return con.execute(sql, params or []).df()


def ingest_log(limit=200):
    return query('SELECT * FROM ingest_log ORDER BY logged_at DESC LIMIT ?', [limit])


def read_day(name):
    return parse_csv((FIXTURES / name).read_text())


# Day 1's date. Every day file is named after its distance from it (dayN = day 1 + N-1 days).
def anchor_date():
    for f in day_files(FIXTURES):
        d = pd.to_datetime(batch_date(parse_csv(f.read_text())[0]), format='%Y-%m-%d', errors='coerce')
        if not pd.isna(d):
            return (d - timedelta(days=day_number(f.name) - 1)).date()
    return None


def files_by_date():
    out = {}
    for f in day_files(FIXTURES):
        out.setdefault(batch_date(parse_csv(f.read_text())[0]), []).append(f.name)
    return out


# Where a day with this date would be saved, and what is in the way.
# Returns {'file_name', 'existing' (a file already holding this date), 'shift' (days to renumber
# every file by, when the date is before day 1), 'error'}.
def plan_day(date):
    date = pd.Timestamp(date).date()
    existing = files_by_date().get(date.isoformat(), [])
    if existing:
        return {'file_name': existing[0], 'existing': existing[0], 'shift': 0, 'error': None}
    anchor = anchor_date()
    if anchor is None:
        return {'file_name': 'day1_patients.csv', 'existing': None, 'shift': 0, 'error': None}
    n = (date - anchor).days + 1
    shift = max(0, 1 - n)
    name = f'day{n + shift}_patients.csv'
    error = None
    if not shift and (FIXTURES / name).exists():
        error = f'{name} already exists but does not hold {date}; fix its extract_date first (see the Gates tab)'
    return {'file_name': name, 'existing': None, 'shift': shift, 'error': error}


# Rename every dayN file to day(N+shift), highest first so no name collides.
def _renumber(con, shift):
    for f in reversed(day_files(FIXTURES)):
        new = f'day{day_number(f.name) + shift}_patients.csv'
        f.rename(FIXTURES / new)
        for table in ('day_files', 'daily_patients'):
            con.execute(f'UPDATE {table} SET file_name = ?, day_number = ? WHERE file_name = ?',
                        [new, day_number(new), f.name])
        _log(con, 'renumbered', new, f'was {f.name}')


# Save one day's CSV text for this date. Raises ValueError instead of overwriting or renumbering
# unless the caller passed replace / renumber after the user confirmed.
def save_day(text, date, source, replace=False, renumber=False):
    plan = plan_day(date)
    if plan['error']:
        raise ValueError(plan['error'])
    if plan['existing'] and not replace:
        raise ValueError(f'{date} is already in {plan["existing"]}; tick "replace" to overwrite it')
    if plan['shift'] and not renumber:
        raise ValueError(f'{date} is before day 1; every file would be renumbered by +{plan["shift"]}')
    FIXTURES.mkdir(parents=True, exist_ok=True)
    with connect() as con:
        if plan['shift']:
            _renumber(con, plan['shift'])
        (FIXTURES / plan['file_name']).write_text(text)
        _log(con, 'replaced' if plan['existing'] else 'added', plan['file_name'], f'{date} from {source}')
    sync()
    with connect() as con:
        con.execute('UPDATE day_files SET source = ? WHERE file_name = ?', [source, plan['file_name']])
    return plan['file_name']


# Overwrite an existing day file in place (fixing a row, adding a column).
def write_day(name, df, source):
    (FIXTURES / name).write_text(df.to_csv(index=False))
    with connect() as con:
        _log(con, 'edited', name, source)
    sync()
    with connect() as con:
        con.execute('UPDATE day_files SET source = ? WHERE file_name = ?', [source, name])


# Move a day file out of data/fixtures into data/app_archive (nothing is deleted).
def archive_day(name, reason):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    dest = ARCHIVE / f'{datetime.now():%Y%m%d_%H%M%S}_{name}'
    shutil.move(FIXTURES / name, dest)
    with connect() as con:
        _log(con, 'archived', name, f'{reason}; moved to {dest.relative_to(ROOT)}')
    sync()
    return dest


# ---------------------------------------------------------------- pipeline runs and releases
def save_run(record):
    with connect() as con:
        con.execute('INSERT OR REPLACE INTO pipeline_runs VALUES (?, ?, ?, ?, ?)',
                    [record['run_id'], record['started_at'], record['status'], record['released'],
                     json.dumps(record, default=str)])


def runs():
    return query('SELECT run_id, started_at, status, released FROM pipeline_runs ORDER BY started_at DESC')


def latest_run():
    with connect() as con:
        row = con.execute('SELECT record FROM pipeline_runs ORDER BY started_at DESC LIMIT 1').fetchone()
    return json.loads(row[0]) if row else None


# Copy this run's gold tables into DuckDB as the released version.
def publish(run_id, tables):
    with connect() as con:
        for name, df in tables.items():
            con.register('release_df', df.assign(run_id=run_id))
            con.execute(f'CREATE OR REPLACE TABLE gold_{name} AS SELECT * FROM release_df')
            con.unregister('release_df')
        _log(con, 'released gold', '', f'{run_id}: {", ".join(tables)}')
