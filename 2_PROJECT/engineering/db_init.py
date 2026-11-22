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
import core_rules

BRONZE = dbmod.ROOT / 'data/bronze'


def init(db, reset=False):
    if reset:
        db.execute('DROP SCHEMA IF EXISTS core CASCADE')
    db.script(dbmod.schema_file(db.backend))
    db.script(dbmod.SQL_DIR / 'views.sql')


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
    malformed rows (the pipeline holds those always). The header and every other row are kept as they are."""
    rows = [r for r in csv.reader(io.StringIO(raw)) if any(v.strip() for v in r)]
    if not rows:
        return raw
    header = rows[0]
    if 'patient_id' not in header:
        return ','.join(header) + '\n'
    i = header.index('patient_id')
    keep = [r for r in rows[1:] if len(r) == len(header) and r[i].strip() and r[i].strip() not in held_ids]
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows([header] + keep)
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
        kept = _decisions(db) if reset else {}
        init(db, reset=reset)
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
            results[name] = core_rules.ingest_day(db, raw, name, actor, 'system', now=now)
            last = i == len(days) - 1
            pending = core_rules.pending_discharges(db)
            for admission_id, pid, missing_on in pending[['admission_id', 'patient_id', 'missing_on']].itertuples(index=False):
                answer = core_rules.recorded_answer(db, pid, core_rules._as_date(missing_on))
                if answer == 'still_admitted':
                    core_rules.decline_discharge(db, admission_id, actor, now=now)
                elif answer == 'discharged' or not last:   # the history is known: missing the next day = discharged
                    core_rules.confirm_discharge(db, admission_id, actor, now=now)
        core_rules.check_invariants(db)
        return results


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
    days = []
    if args.seed:   # read before opening the core (on DuckDB it may be the same file)
        import daily_inputs
        with daily_inputs.connect(read_only=True) as con:
            run = latest_released_run(con) if con.has_table('pipeline_runs') else None
            if not run:
                sys.exit('No GREEN or YELLOW pipeline run yet: run the pipeline first. The core only takes rows a '
                         'released run let through.')
            days = released_days(run, con)
    db = dbmod.connect(args.backend)
    if args.reset and not args.yes and input(f'Drop the core schema on {db.backend}? [y/N] ').lower() != 'y':
        sys.exit('cancelled')
    if args.seed:
        results = build(db, days, reset=args.reset)
        held = sum(r.counts.get('held', 0) for r in results.values())
        print(f'replayed {len(days)} days: {held} rows held, '
              f'{sum(r.reviews for r in results.values())} review items')
    else:
        init(db, reset=args.reset)
    counts = {t: db.one(f'SELECT count(*) FROM core.{t}') for t in ('facilities', 'patients', 'admissions', 'daily_rows')}
    print(f'core schema ready on {db.backend}: {counts}')
    print(db.df('SELECT * FROM core.facility_census ORDER BY facility_id').to_string(index=False))


if __name__ == '__main__':
    main()
