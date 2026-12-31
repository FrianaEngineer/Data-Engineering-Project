# Imports daily CSVs into the DuckDB daily inputs (see daily_inputs.py): data/fixtures/dayN_patients.csv
# become current days, data/app_archive/*_dayN_patients.csv become archived days. Each imported day is
# read back and compared byte for byte, then the CSV is moved to data/migration_backup_<time>/ (nothing
# is deleted). A CSV that differs from the day already in the database is a conflict: it is left in place
# until you choose, with --keep dayN_patients.csv=file (use the CSV; the database version goes to history)
# or --keep dayN_patients.csv=database (keep the database; the CSV goes to history).
# Usage:  python engineering/maintenance/migrate_daily_inputs.py [--dry-run] [--keep NAME=file|database ...]   (from inside 2_PROJECT)
import argparse, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # engineering/
import daily_inputs

daily_inputs.READ_ONLY = False
parser = argparse.ArgumentParser()
parser.add_argument('--dry-run', action='store_true', help='only list what would happen')
parser.add_argument('--keep', action='append', default=[], metavar='NAME=file|database')
args = parser.parse_args()

keep = {}
for k in args.keep:
    name, _, choice = k.partition('=')
    if choice not in ('file', 'database'):
        sys.exit(f'--keep {k}: choose file or database')
    keep[name] = choice

found = daily_inputs.legacy_files()
if not found:
    print('No daily CSVs to import.')
    sys.exit(0)
if args.dry_run:
    for f in found:
        print(f'{f["status"]:13} {f["path"].relative_to(daily_inputs.ROOT)}' + (f'  -> keep {keep[f["name"]]}' if f['name'] in keep else ''))
    sys.exit(0)
report = daily_inputs.migrate(keep)
for r in report:
    print(f'{r["file"]}: {r["result"]}' + (f' (moved to {r["moved to"]})' if r.get('moved to') else ''))
sys.exit(1 if any(r['result'].startswith('CONFLICT') for r in report) else 0)
