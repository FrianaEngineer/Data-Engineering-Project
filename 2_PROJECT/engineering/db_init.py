# Create the core schema on the backend chosen by DB_BACKEND (see engineering/db.py and .env.example).
# Usage (from the repo root):
#   uv run python 2_PROJECT/engineering/db_init.py            create tables and views (safe to rerun)
#   uv run python 2_PROJECT/engineering/db_init.py --seed     also fill it: facilities from data/bronze/facilities.csv,
#                                                             then the days the latest released pipeline run checked,
#                                                             without the rows it held, replayed in order
#   uv run python 2_PROJECT/engineering/db_init.py --reset    drop the core schema first (asks to confirm)
#   add --backend duckdb|postgres to override DB_BACKEND for one run
# Only the core schema is touched; the app's own DuckDB tables are never dropped or changed.
from pathlib import Path
import argparse, csv, io, json, sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db as dbmod
import core_rules, patient_master, stored_rows
from patient_checks import FILLED_BY_APP

BRONZE = dbmod.ROOT / 'data/bronze'


def init(db, reset=False):
    stored_rows.make_table(db)
    if reset:
        stored_rows.return_all(db)
        db.execute('DROP SCHEMA IF EXISTS core CASCADE')
        if db.backend == 'postgres':       # its views went with the core tables they read (core_rules._staging)
            db.execute('DROP TABLE IF EXISTS pg_temp.staged_rows CASCADE')
    db.script(dbmod.schema_file(db.backend))
    db.script(dbmod.SQL_DIR / 'views.sql')
    stored_rows.make_view(db)


def _in_core(db, table):
    return db.has_table(table, schema='core')


# Every core table, each after the ones that point at it.
CORE_TABLES = ('daily_rows', 'admission_events', 'review_items', 'admissions', 'patient_master', 'day_uploads', 'facilities',
               'review_decisions', 'discharge_answers')
# Replaced by patient_master and held_rows. On Postgres the ones an older database has stay in it, unused, until
# maintenance/drop_old_tables.py is run.
OLD_CORE_TABLES = ('patients', 'daily_staging')


# Empty the core for a rebuild. On Postgres the rows are deleted, not the tables: the app's pages read stored_rows, and
# dropping a table under it would make them wait until the whole rebuild is done. DuckDB can't add a key again in the
# transaction that deleted it, so there the schema is dropped.
def _empty(db):
    if db.backend == 'duckdb' or not _in_core(db, 'daily_rows'):
        init(db, reset=True)
        return
    if _in_core(db, 'patient_master'):
        stored_rows.return_all(db)
        for t in CORE_TABLES:
            db.execute(f'DELETE FROM core.{t}')
    else:                                  # from before patient_master: its tables are made again
        db.execute('DROP VIEW IF EXISTS core.v_staging_dup_rows, core.v_staging_vs_day, core.v_staging_vs_patient, '
                   'core.daily_prefill')
        for t in CORE_TABLES:
            db.execute(f'DROP TABLE IF EXISTS core.{t} CASCADE')
        init(db)
    for s in ('upload_seq', 'review_seq'):
        db.execute(f'ALTER SEQUENCE core.{s} RESTART')


# A database from before the city column gets it, blank, at the end of the three tables that hold it.
def _add_city(db):
    old = [(s, t) for s, t in ((None, 'held_rows'), ('core', 'daily_rows'), ('core', 'patient_master'))
           if db.has_table(t, schema=s) and 'city' not in db.columns(f'{s}.{t}' if s else t)]
    if not old:
        return
    with db.transaction():
        for schema, t in old:
            blank = '' if t == 'patient_master' else " DEFAULT ''"
            db.execute(f"ALTER TABLE {schema + '.' if schema else ''}{t} ADD COLUMN IF NOT EXISTS city VARCHAR{blank}")
        if _in_core(db, 'patient_master'):
            db.script(dbmod.SQL_DIR / 'views.sql')
            stored_rows.make_view(db)


# Make held_rows, the core tables and the stored_rows view in a database that hasn't got them (daily_inputs._make_schema
# calls this). A database from before them is brought up to date once, in one transaction: its rows go to held_rows from
# daily_patients (the table every row was in before), and the core is built again from the latest released run, as every pipeline run does.
def prepare(db):
    _add_city(db)
    ready = lambda: _in_core(db, 'patient_master') and db.has_table('stored_rows')
    if ready():
        return
    with db.transaction():
        stored_rows.lock(db)
        if ready():                        # another process did it while this one waited
            return
        if not db.has_table('held_rows'):
            stored_rows.make_table(db)
            stored_rows.fill(db, stored_rows.every_row(db, 'daily_patients') if db.has_table('daily_patients')
                             else stored_rows.from_texts(db))
        if _in_core(db, 'daily_rows') and not _in_core(db, 'patient_master'):
            if db.one('SELECT count(*) FROM core.facilities'):
                rebuild(db, latest_released_run(db) if db.has_table('pipeline_runs') else None, 'storage upgrade')
                return
            _empty(db)
        init(db)


def _rows(name):
    with (BRONZE / f'{name}.csv').open(newline='') as f:
        return [{k: (v.strip() or None) for k, v in r.items()} for r in csv.DictReader(f)]


# ---- what the pipeline let through -------------------------------------------------------------------------
# The core takes a day only after a released (GREEN or YELLOW) pipeline run checked it, and only that run's
# released rows: the rows it held (outputs/quarantine.csv, kept in the run record) wait for a person on Rows to
# review. A day added or changed after that run waits for the next released run.
def latest_released_run(con):
    row = con.execute('SELECT record FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1').fetchone()
    return json.loads(row[0]) if row else None


def keep_released(raw, held_ids):
    """A day's CSV without the rows the pipeline held: rows of held patient_ids, rows with no patient_id, and
    malformed rows (the pipeline holds those always). The header and every other row are kept as they are, with one more
    column (core_rules.ROW): the row's place in the day, as patient_checks.parse_text counts them."""
    rows = [r for r in csv.reader(io.StringIO(raw)) if any(v.strip() for v in r)]
    if not rows:
        return raw
    header = rows[0]
    if 'patient_id' not in header:
        return ','.join(header) + '\n'
    i = header.index('patient_id')
    entered = [k for k, c in enumerate(header) if c.strip() not in FILLED_BY_APP]
    good = [r for r in rows[1:] if len(r) == len(header) and any(r[k].strip() for k in entered)]
    keep = [r + [str(n)] for n, r in enumerate(good, 1) if r[i].strip() and r[i].strip() not in held_ids]
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows([header + [core_rules.ROW]] + keep)
    return out.getvalue()


def released_days(record, con=None):
    """The stored days this released run checked (same content), each without the rows it held, oldest first, as
    (file_name, raw csv). Days the run didn't check, or that changed since, are left out."""
    import daily_inputs
    own = con is None
    con = con or daily_inputs.connect(read_only=True)
    try:
        rows = con.execute('SELECT file_name, batch_date, sha256, raw_csv FROM day_files ORDER BY batch_date').fetchall()
    finally:
        if own:
            con.close()
    checked = record.get('day_files') or {}
    held = {}
    for r in record.get('review', {}).get('held_rows', []):
        held.setdefault(r.get('batch_date', ''), set()).add((r.get('patient_id') or '').strip())
    return [(n, keep_released(raw, held.get(d, set()))) for n, d, h, raw in rows if checked.get(d) == h]


def app_days():
    """Every current day stored in the app (engineering/daily_inputs.py), oldest first, as (file_name, raw csv)."""
    import daily_inputs
    with daily_inputs.connect(read_only=True) as con:
        return con.execute('SELECT file_name, raw_csv FROM day_files ORDER BY batch_date').fetchall()


def build(db, days, actor='backfill', reset=False, now=None):
    """Fill the core schema from the app's stored days, in date order, through the same rules as any upload.
    Facilities come from data/bronze/facilities.csv (the admin's list). On every day but the last, patients who
    are missing from the next day are discharged on the last day they were seen (the history is already known);
    the last day's are left for the app's "were they discharged?" question. One transaction: all or nothing.
    Returns {file_name: UploadResult}."""
    with db.transaction():
        stored_rows.lock(db)
        kept = _decisions(db) if reset else {}
        _empty(db) if reset else init(db)
        if db.one('SELECT count(*) FROM core.facilities') or db.one('SELECT count(*) FROM core.admissions'):
            raise ValueError('the core tables already have rows; rebuild with reset')
        db.executemany('INSERT INTO core.facilities VALUES (?, ?, ?)', kept.get('facilities') or
                       [(r['facility_id'], r['facility_name'], r['source_run_id']) for r in _rows('facilities')])
        for table in ('review_decisions', 'discharge_answers'):
            if kept.get(table):
                marks = ', '.join('?' * len(kept[table][0]))
                db.executemany(f'INSERT INTO core.{table} VALUES ({marks})', kept[table])
        results = {}
        for i, (name, raw) in enumerate(days):
            results[name] = core_rules.ingest_day(db, raw, name, actor, 'system', now=now, refresh=False)
            last = i == len(days) - 1
            pending = core_rules.pending_discharges(db)
            for admission_id, pid, missing_on in pending[['admission_id', 'patient_id', 'missing_on']].itertuples(index=False):
                answer = core_rules.recorded_answer(db, pid, core_rules._as_date(missing_on))
                if answer == 'still_admitted':
                    core_rules.decline_discharge(db, admission_id, actor, now=now)
                elif answer == 'discharged' or not last:   # the history is known: missing the next day = discharged
                    core_rules.confirm_discharge(db, admission_id, actor, now=now)
        core_rules.check_invariants(db)
        patient_master.refresh(db, now=now)
        return results


def rebuild(db, record, actor, waiting=None):
    """Build the core again from the days this released run checked (record; None: no days), without the rows it held.
    Coverage changes already verified and rows already accepted settle the core's matching reviews. The rows the core
    didn't take keep waiting in held_rows. Returns (days, results, how many reviews were settled). All or nothing.
    waiting: how long rows have been held, when they come from another database (stored_rows._waiting)."""
    import daily_inputs
    with db.transaction():
        stored_rows.lock(db)       # before the days are read: a day saved meanwhile waits, then counts as unchecked
        before = stored_rows.before_rebuild(db) if db.has_table('stored_rows') else \
            {'waiting': {}, 'rows': stored_rows.every_row(db, 'held_rows')}
        before['waiting'].update(waiting or {})
        patients = patient_master.saved(db)
        days = released_days(record, db) if record else []
        results = build(db, days, actor=actor, reset=True)
        verified = db.rows("SELECT patient_id, new_value FROM coverage_cases WHERE status = 'verified'") \
            if db.has_table('coverage_cases') else []
        settled = sum(len(core_rules.accept_coverage_change(db, pid, new, actor)) for pid, new in verified)
        settled += sum(len(core_rules.accept_detail_change(db, pid, d, actor)) for pid, d, _ in daily_inputs.accepted_rows(db))
        stored_rows.after_rebuild(db, record, before)
        patient_master.keep_times(db, patients)
        return days, results, settled


def _decisions(db):
    """What a rebuild keeps: the facilities (the admin's list), review decisions and discharge answers."""
    if not db.has_table('review_decisions', schema='core'):
        return {}
    return {'facilities': db.rows('SELECT facility_id, facility_name, source_run_id FROM core.facilities'),
            'review_decisions': db.rows('SELECT * FROM core.review_decisions'),
            'discharge_answers': db.rows('SELECT * FROM core.discharge_answers')}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--backend', choices=dbmod.BACKENDS)
    ap.add_argument('--seed', action='store_true')
    ap.add_argument('--reset', action='store_true')
    ap.add_argument('--yes', action='store_true', help='skip the --reset confirmation')
    args = ap.parse_args()
    db = dbmod.connect(args.backend)
    if db.has_table('day_files'):
        prepare(db)
    run = latest_released_run(db) if args.seed and db.has_table('pipeline_runs') else None
    if args.seed and not run:
        sys.exit('No GREEN or YELLOW pipeline run yet: run the pipeline first. The core only takes rows a '
                 'released run let through.')
    if args.reset and not args.yes and input(f'Drop the core schema on {db.backend}? [y/N] ').lower() != 'y':
        sys.exit('cancelled')
    if args.seed:
        if not args.reset and _in_core(db, 'admissions') and db.one('SELECT count(*) FROM core.admissions'):
            sys.exit('the core tables already have rows; rebuild with --reset')
        days, results, _ = rebuild(db, run, 'backfill')
        held = sum(r.counts.get('held', 0) for r in results.values())
        print(f'replayed {len(days)} days: {held} rows held, '
              f'{sum(r.reviews for r in results.values())} review items')
    else:
        init(db, reset=args.reset)
    counts = {t: db.one(f'SELECT count(*) FROM core.{t}') for t in ('facilities', 'patient_master', 'admissions', 'daily_rows')}
    print(f'core schema ready on {db.backend}: {counts}')
    print(db.df('SELECT * FROM core.facility_census ORDER BY facility_id').to_string(index=False))


if __name__ == '__main__':
    main()
