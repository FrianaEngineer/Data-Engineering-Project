# DuckDB store for the Streamlit app (data/warehouse.duckdb).
# Daily patient inputs live in the database only; the shared engineering/daily_inputs.py reads and writes
# them (the pipeline scripts use the same module). This file adds the app's own tables:
#   pipeline_runs   one row per full pipeline run, with the run record (steps, status, rows to review, changes)
#   gold_*          the last released gold tables (written only when a run is not RED)
#   flags, flag_events, flag_syncs   persistent flag tracking (see flags.py)
#   coverage_cases, coverage_case_events, notifications   insurance verification workflow (coverage_cases.py)
#   change_requests maker/checker requests to change roster rows entered before today (see approvals.py)
#   coverage_forms  uploaded Health Insurance Change Form PDFs, each saved with the coverage change it is for
#                   (see coverage_forms.py); uploading one never changes the coverage record
from pathlib import Path
from datetime import datetime
import importlib, json, sys
import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'engineering'))
import daily_inputs
# Streamlit only reloads edited modules inside app/, so pick up edits to engineering/daily_inputs.py here.
importlib.reload(daily_inputs)
from daily_inputs import (DAY_COLUMNS, DB_PATH, day_number, files_by_date, plan_day, archive_day, restore_day,
                          archived, versions, has_day,
                          confirm_readmission, confirmed_readmissions)
from patient_checks import MISSING, as_text, batch_date, parse_text as parse_csv

# The app writes, so every connection it opens is read-write (see daily_inputs.READ_ONLY).
daily_inputs.READ_ONLY = False

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS coverage_cases(
    case_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, new_value VARCHAR, changed_on VARCHAR,
    status VARCHAR, multiple_changes BOOLEAN, change_count INTEGER, created_by VARCHAR, created_name VARCHAR,
    created_role VARCHAR, created_at TIMESTAMP, updated_at TIMESTAMP, request_id VARCHAR);
CREATE TABLE IF NOT EXISTS coverage_case_events(
    case_id VARCHAR, event_at TIMESTAMP, actor VARCHAR, actor_name VARCHAR, actor_role VARCHAR, event VARCHAR,
    status VARCHAR, reason VARCHAR, detail VARCHAR, form_id VARCHAR);
CREATE TABLE IF NOT EXISTS notifications(
    note_id VARCHAR PRIMARY KEY, to_user VARCHAR, to_role VARCHAR, case_id VARCHAR, message VARCHAR,
    created_at TIMESTAMP, read_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS change_requests(
    request_id VARCHAR PRIMARY KEY, kind VARCHAR, summary VARCHAR, payload VARCHAR, dates VARCHAR, base VARCHAR,
    requested_by VARCHAR, requested_name VARCHAR, requested_role VARCHAR, requested_at TIMESTAMP, status VARCHAR,
    decided_by VARCHAR, decided_name VARCHAR, decided_role VARCHAR, decided_at TIMESTAMP, note VARCHAR);
CREATE TABLE IF NOT EXISTS coverage_forms(
    form_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, new_value VARCHAR,
    old_value_last_seen VARCHAR, changed_on VARCHAR, file_name VARCHAR, size_bytes INTEGER, sha256 VARCHAR,
    note VARCHAR, uploaded_at TIMESTAMP, pdf BLOB);
CREATE TABLE IF NOT EXISTS pipeline_runs(
    run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, status VARCHAR, released BOOLEAN, record VARCHAR);
CREATE TABLE IF NOT EXISTS flags(
    flag_id VARCHAR PRIMARY KEY, patient_id VARCHAR, batch_date VARCHAR, rule VARCHAR, file_name VARCHAR,
    held BOOLEAN, detail VARCHAR, status VARCHAR,
    first_flagged_at TIMESTAMP, first_flagged_run VARCHAR, opened_at TIMESTAMP,
    last_seen_at TIMESTAMP, last_seen_run VARCHAR,
    correction_saved_at TIMESTAMP, resolved_at TIMESTAMP, resolved_run VARCHAR, resolution VARCHAR,
    source VARCHAR, verified_at TIMESTAMP, resolution_method VARCHAR, review_note VARCHAR);
CREATE TABLE IF NOT EXISTS flag_events(
    flag_id VARCHAR, event_at TIMESTAMP, run_id VARCHAR, event VARCHAR, detail VARCHAR);
CREATE TABLE IF NOT EXISTS flag_syncs(
    run_id VARCHAR PRIMARY KEY, synced_at TIMESTAMP, complete BOOLEAN, detected INTEGER, opened INTEGER,
    resolved INTEGER, checked VARCHAR, needs_review INTEGER);
"""


def connect():
    con = daily_inputs.connect()
    con.execute(APP_SCHEMA)
    _upgrade_flags(con)
    return con


# Flags saved by the first version of flag tracking (fixed_at, no source / verified_at / review state). Done
# once, when fixed_at is still there. Every row and event is kept: fixed_at becomes correction_saved_at, and a
# flag that version resolved without evidence of a fix (its day archived or re-dated, other days changed, or
# no change found) is unresolved again as needs_review, with an event saying why.
def _upgrade_flags(con):
    if not con.execute("SELECT count(*) FROM information_schema.columns WHERE table_name = 'flags' "
                       "AND column_name = 'fixed_at'").fetchone()[0]:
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
    return daily_inputs.read(name)


def day_text(name):
    return daily_inputs.text(name)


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
        con.execute('INSERT OR REPLACE INTO pipeline_runs VALUES (?, ?, ?, ?, ?)',
                    [record['run_id'], record['started_at'], record['status'], record['released'],
                     json.dumps(record, default=str)])


def runs():
    return query('SELECT run_id, started_at, status, released FROM pipeline_runs ORDER BY started_at DESC')


def latest_run():
    with connect() as con:
        row = con.execute('SELECT record FROM pipeline_runs ORDER BY started_at DESC LIMIT 1').fetchone()
    return json.loads(row[0]) if row else None


# The run before this one, or None.
def previous_run(run_id):
    with connect() as con:
        row = con.execute('''SELECT record FROM pipeline_runs WHERE started_at <
                             (SELECT started_at FROM pipeline_runs WHERE run_id = ?) ORDER BY started_at DESC LIMIT 1''',
                          [run_id]).fetchone()
    return json.loads(row[0]) if row else None


# Copy this run's gold tables into DuckDB as the released version.
def publish(run_id, tables):
    with connect() as con:
        for name, df in tables.items():
            con.register('release_df', df.assign(run_id=run_id))
            con.execute(f'CREATE OR REPLACE TABLE gold_{name} AS SELECT * FROM release_df')
            con.unregister('release_df')
        _log(con, 'released gold', '', f'{run_id}: {", ".join(tables)}')
