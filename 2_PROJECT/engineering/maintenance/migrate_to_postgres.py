# Copy the app's database from DuckDB (data/warehouse.duckdb) to Postgres, then build the core schema there.
# Usage (from the repo root):
#   uv run python 2_PROJECT/engineering/maintenance/migrate_to_postgres.py --dry-run     what would be copied, nothing written
#   uv run python 2_PROJECT/engineering/maintenance/migrate_to_postgres.py               copy, check, build the core
#   add --replace to empty the Postgres app tables first (they must be empty otherwise)
#   add --url postgresql://... to copy somewhere other than DATABASE_URL
# Every table in DuckDB's main schema is copied in one Postgres transaction: days, their history and archive,
# the ingest log, flags, coverage cases and their forms (PDF bytes included), change requests, notifications,
# pipeline runs and the released gold_* tables. Then row counts and checksums (each day's raw CSV, each form's PDF)
# are compared with DuckDB, and anything different rolls the whole copy back. The DuckDB file is only read, so
# it stays as the backup: set DB_BACKEND=duckdb to go back to it.
# The core schema isn't copied: it is built again from the copied days the latest released pipeline run let
# through (db_init.released_days), checking every row on the way in. Verified coverage changes are then accepted, as in the app.
from pathlib import Path
import argparse, hashlib, os, shutil, sys, tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'engineering'))
sys.path.insert(0, str(ROOT / 'app'))
import db as dbmod
import storage_merge
import stored_rows


def source_tables(src):
    return [r[0] for r in src.rows("SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' "
                                   "AND table_type = 'BASE TABLE' ORDER BY table_name")]


def checksums(con):
    """sha256 of every day's raw CSV and every form's PDF, as {(table, key): hash}."""
    out = {('day_files', n): hashlib.sha256((t or '').encode()).hexdigest()
           for n, t in con.rows('SELECT file_name, raw_csv FROM day_files')}
    if con.has_table('coverage_cases'):
        out.update({('coverage_cases', c): hashlib.sha256(bytes(p or b'')).hexdigest()
                    for c, p in con.rows('SELECT case_id, latest_pdf FROM coverage_cases')})
    return out


def merged_copy(src, folder):
    """src, or when it is a file from before the tables were merged (storage_merge.py), a copy in folder with the
    merge done, so the file itself is still only read."""
    if src.has_table('stored_rows') and src.has_column('archived_days', 'kind') and src.has_column('coverage_cases', 'submitted_by') \
            and src.has_column('flags', 'times_reopened') and src.has_column('pipeline_runs', 'flags_synced_at'):
        return src
    import daily_inputs, store
    path = Path(src.target)
    src.close()
    copy = Path(folder) / path.name
    for ending in ('', '.wal'):
        if Path(f'{path}{ending}').exists():
            shutil.copy(f'{path}{ending}', f'{copy}{ending}')
    con = dbmod.connect('duckdb', duckdb_path=copy)
    daily_inputs._make_schema(con)
    store.prepare(con)
    return con


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--replace', action='store_true', help='empty the Postgres app tables first')
    ap.add_argument('--url', help='target Postgres database (default DATABASE_URL)')
    ap.add_argument('--source', help='DuckDB file (default DUCKDB_PATH)')
    args = ap.parse_args()
    cfg = dbmod.settings()
    url = args.url or cfg['DATABASE_URL']
    src = dbmod.connect('duckdb', duckdb_path=args.source, read_only=True)
    folder = tempfile.TemporaryDirectory()
    src = merged_copy(src, folder.name)
    tables = [t for t in source_tables(src) if t not in (*storage_merge.OLD_TABLES, 'daily_patients', 'held_rows')]
    counts = {t: src.one(f'SELECT count(*) FROM {t}') for t in tables}
    print(f'DuckDB {args.source or cfg["DUCKDB_PATH"]}: {len(tables)} tables')
    for t in tables:
        print(f'  {t:32} {counts[t]:>7} rows')

    # The app creates its own tables (store.connect) on the target, exactly as it would on first use.
    os.environ.update(DB_BACKEND='postgres', DATABASE_URL=url)
    import store
    if args.dry_run:
        print(f'\n--dry-run: nothing written. Target: {url} (schema {dbmod.APP_SCHEMA})')
        return
    store.connect().close()
    dst = dbmod.connect('postgres', url=url)
    filled = [t for t in tables if dst.has_table(t) and dst.one(f'SELECT count(*) FROM {t}')]
    if filled and not args.replace:
        sys.exit(f'The Postgres app tables already have rows ({", ".join(filled)}). Pass --replace to empty them first.')

    with dst.transaction():
        for t in tables:
            if dst.has_table(t):
                dst.execute(f'DELETE FROM {t}')
        for t in tables:
            if t.startswith('gold_'):
                dst.write_frame(t, src.df(f'SELECT * FROM {t}'))
                continue
            if not dst.has_table(t):
                raise SystemExit(f'{t} is in DuckDB but the app has no such table; nothing was copied')
            cols = src.columns(t)
            missing = [c for c in cols if c not in dst.columns(t)]
            if missing:
                raise SystemExit(f'{t}: columns {missing} are not in the Postgres table; nothing was copied')
            rows = src.rows(f'SELECT {", ".join(cols)} FROM {t}')
            dst.executemany(f'INSERT INTO {t} ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})', rows)
        # Check before committing: anything different rolls the copy back.
        wrong = {t: (counts[t], dst.one(f'SELECT count(*) FROM {t}')) for t in tables
                 if dst.one(f'SELECT count(*) FROM {t}') != counts[t]}
        if wrong:
            raise SystemExit(f'row counts differ (DuckDB, Postgres): {wrong}; nothing was copied')
        a, b = checksums(src), checksums(dst)
        if a != b:
            raise SystemExit(f'{len(set(a.items()) ^ set(b.items()))} checksum(s) differ; nothing was copied')
        # Every stored row waits in held_rows until the core below takes it: which ones are accepted is in the core, and
        # that isn't copied.
        rows = stored_rows.every_row(src)
        stored_rows.fill(dst, rows)
        if stored_rows.every_row(dst) != rows:
            raise SystemExit('the stored rows differ; nothing was copied')
        waiting = stored_rows._waiting(src)
    src.close()
    folder.cleanup()
    print(f'\nCopied {sum(counts.values())} rows in {len(tables)} tables to {url}; counts and '
          f'{len(checksums(dst))} checksums match DuckDB.')

    # The core schema, from the copied days.
    import db_init, core_rules
    run = db_init.latest_released_run(dst)
    days, results, settled = db_init.rebuild(dst, run, 'migration', waiting)
    held = sum(r.counts.get('held', 0) for r in results.values())
    print(f'Core schema built from {len(days)} days: {held} rows held, '
          f'{sum(r.reviews for r in results.values())} review items, {settled} settled by verified coverage changes. '
          f'Integrity: {core_rules.audit(dst) or "clean"}.')
    import recent_cache
    recent_cache.clear()       # the copied days replace whatever Redis held for this database
    print('Next: set DB_BACKEND=postgres in 2_PROJECT/.env and restart the app.')
    dst.close()


if __name__ == '__main__':
    main()
