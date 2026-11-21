# Create the core schema on the backend chosen by DB_BACKEND (see engineering/db.py and .env.example).
# Usage (from the repo root):
#   uv run python 2_PROJECT/engineering/db_init.py            create tables and views (safe to rerun)
#   uv run python 2_PROJECT/engineering/db_init.py --seed     also load data/bronze/facilities|patients|admissions.csv
#   uv run python 2_PROJECT/engineering/db_init.py --reset    drop the core schema first (asks to confirm)
#   add --backend duckdb|postgres to override DB_BACKEND for one run
# Only the core schema is touched; the app's own DuckDB tables are never dropped or changed.
from pathlib import Path
import argparse, csv, sys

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


def seed(db):
    """Load the bronze CSVs into empty core tables. Blank discharge_date / length_of_stay become NULL."""
    if db.one('SELECT count(*) FROM core.facilities') or db.one('SELECT count(*) FROM core.admissions'):
        sys.exit('core tables already have rows; use --reset to start again')
    with db.transaction():
        db.executemany('INSERT INTO core.facilities VALUES (?, ?, ?)',
                       [(r['facility_id'], r['facility_name'], r['source_run_id']) for r in _rows('facilities')])
        db.executemany('INSERT INTO core.patients VALUES (?, ?, ?, ?, ?, ?)',
                       [(r['patient_id'], r['birth_date'], r['sex'], r['region'], r['coverage_type'],
                         r['source_run_id']) for r in _rows('patients')])
        db.executemany('INSERT INTO core.admissions VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                       [(r['admission_id'], r['patient_id'], r['facility_id'], r['admit_date'], r['discharge_date'],
                         r['admission_type'], int(r['length_of_stay']) if r['length_of_stay'] else None,
                         r['source_run_id']) for r in _rows('admissions')])
        core_rules.check_invariants(db)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--backend', choices=dbmod.BACKENDS)
    ap.add_argument('--seed', action='store_true')
    ap.add_argument('--reset', action='store_true')
    ap.add_argument('--yes', action='store_true', help='skip the --reset confirmation')
    args = ap.parse_args()
    db = dbmod.connect(args.backend)
    if args.reset and not args.yes and input(f'Drop the core schema on {db.backend}? [y/N] ').lower() != 'y':
        sys.exit('cancelled')
    init(db, reset=args.reset)
    if args.seed:
        seed(db)
    counts = {t: db.one(f'SELECT count(*) FROM core.{t}') for t in ('facilities', 'patients', 'admissions', 'daily_rows')}
    print(f'core schema ready on {db.backend}: {counts}')
    print(db.df('SELECT * FROM core.facility_census ORDER BY facility_id').to_string(index=False))


if __name__ == '__main__':
    main()
