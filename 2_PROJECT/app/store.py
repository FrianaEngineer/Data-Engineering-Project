# DuckDB store for the Streamlit app (data/warehouse.duckdb).
# Daily patient inputs live in the database only; the shared engineering/daily_inputs.py reads and writes
# them (the pipeline scripts use the same module). This file adds the app's own tables:
#   pipeline_runs   one row per full pipeline run, with the run record (steps, status, rows to review, changes)
#   gold_*          the last released gold tables (written only when a run is not RED)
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
CREATE TABLE IF NOT EXISTS pipeline_runs(
    run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, status VARCHAR, released BOOLEAN, record VARCHAR);
"""


def connect():
    con = daily_inputs.connect()
    con.execute(APP_SCHEMA)
    return con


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
