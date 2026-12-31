# Drops the tables that storage_merge.py and db_init.prepare replaced, from the database in use (DB_BACKEND).
# Usage (from the repo root), after a backup that you have restored once to see that it works:
#   uv run python 2_PROJECT/engineering/maintenance/drop_old_tables.py            check only: what would go, and whether it is safe
#   uv run python 2_PROJECT/engineering/maintenance/drop_old_tables.py --drop     check, then drop them all in one transaction
# It refuses to drop anything unless everything the old tables hold is found in the tables that replaced them. Tables are
# dropped without CASCADE, so one that something still depends on stops it, and nothing is dropped.
from collections import Counter
from pathlib import Path
import argparse, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # engineering/
import daily_inputs, storage_merge, stored_rows
import db as dbmod
from db_init import OLD_CORE_TABLES

APP = ('daily_patients', *storage_merge.OLD_TABLES)


def old_tables(con):
    """The ones still there, as they are named in a query. (On DuckDB the old core tables went with the upgrade.)"""
    schema = f'{dbmod.APP_SCHEMA}.' if con.backend == 'postgres' else 'main.'
    return [schema + t for t in APP if con.has_table(t)] + \
           [f'core.{t}' for t in OLD_CORE_TABLES if con.has_table(t, schema='core')]


def problems(con):
    """What the old tables hold, or a stored day says, that the new tables don't; empty when it is safe to drop."""
    out, has = [], con.has_table
    if stored_rows.every_row(con) != stored_rows.from_texts(con):
        out.append("stored_rows differs from the stored days' texts")
    if has('day_file_versions'):
        cols = 'file_name, day_number, batch_date, sha256, raw_csv, source, ingested_at'
        left = Counter(con.rows(f'SELECT {cols}, superseded_at, superseded_by FROM day_file_versions')) - \
            Counter(con.rows(f"SELECT {cols}, archived_at, reason FROM archived_days WHERE kind = 'edited'"))
        if left:
            out.append(f'{sum(left.values())} earlier version(s) of a day are not in archived_days')
    if has('flag_syncs'):
        n = con.one('''SELECT count(*) FROM flag_syncs s JOIN pipeline_runs r ON r.run_id = s.run_id
                       WHERE (s.synced_at, s.complete, s.detected, s.opened, s.resolved) IS DISTINCT FROM
                             (r.flags_synced_at, r.checks_complete, r.flags_found, r.flags_opened, r.flags_resolved)''')
        if n:
            out.append(f'{n} run(s) have other flag counts in pipeline_runs')
    # Later steps overwrite these, so the new value may be newer or higher than the old table's, never older or lower.
    if has('flag_events'):
        n = con.one('''SELECT count(*) FROM (SELECT flag_id, sum(CASE WHEN event = 'reopened' THEN 1 ELSE 0 END) AS n,
                           max(CASE WHEN event = 'needs_review' THEN event_at END) AS at FROM flag_events GROUP BY flag_id) e
                       LEFT JOIN flags f ON f.flag_id = e.flag_id
                       WHERE f.flag_id IS NULL OR f.times_reopened < e.n
                             OR (e.at IS NOT NULL AND (f.needs_review_at IS NULL OR f.needs_review_at < e.at))''')
        if n:
            out.append(f'{n} flag(s) in flag_events are missing from flags, or have a later step there')
    if has('coverage_case_events'):
        back = ', '.join(f"'{e}'" for e in storage_merge.SENT_BACK)
        n = con.one(f'''SELECT count(*) FROM (SELECT case_id, sum(CASE WHEN event IN ({back}) THEN 1 ELSE 0 END) AS n,
                            max(CASE WHEN event = 'verified' THEN event_at END) AS verified FROM coverage_case_events
                            GROUP BY case_id) e LEFT JOIN coverage_cases c ON c.case_id = e.case_id
                        WHERE c.case_id IS NULL OR c.times_sent_back < e.n
                              OR (e.verified IS NOT NULL AND (c.verified_at IS NULL OR c.verified_at < e.verified))''')
        if n:
            out.append(f'{n} case(s) in coverage_case_events are missing from coverage_cases, or have a later step there')
    if has('coverage_forms'):
        # The newest form of each change has to be the one its case keeps, unless a newer one came since.
        kept = {}
        for *key, at, pdf in con.rows('SELECT patient_id, old_value, new_value, changed_on, pdf_uploaded_at, latest_pdf '
                                      'FROM coverage_cases WHERE pdf_uploaded_at IS NOT NULL'):
            kept.setdefault(tuple(key), []).append((at, bytes(pdf or b'')))
        newest = {}
        for *key, at, pdf in con.rows('SELECT patient_id, old_value, new_value, changed_on, uploaded_at, pdf '
                                      'FROM coverage_forms ORDER BY uploaded_at'):
            newest[tuple(key)] = (at, bytes(pdf or b''))
        n = sum(not any(k == form or k[0] > form[0] for k in kept.get(key, [])) for key, form in newest.items())
        if n:
            out.append(f'the newest form of {n} change(s) is not in coverage_cases')
    return out


def drop(con):
    """Check and drop in one transaction, so nothing can change in between. The names dropped."""
    with con.transaction():
        stored_rows.lock(con)
        found = problems(con)
        if found:
            raise RuntimeError('Nothing was dropped: ' + '; '.join(found))
        gone = old_tables(con)
        for t in gone:
            con.execute(f'DROP TABLE {t}')
        if gone:
            daily_inputs._log(con, 'old tables dropped', '', ', '.join(gone))
    return gone


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--drop', action='store_true', help='drop them (without it, only check)')
    args = ap.parse_args()
    daily_inputs.READ_ONLY = not args.drop
    with daily_inputs.connect(read_only=not args.drop) as con:
        names = old_tables(con)
        print(f'{len(names)} old table(s): ' + (', '.join(f'{t} ({con.one(f"SELECT count(*) FROM {t}")} rows)' for t in names) or 'none'))
        if not args.drop:
            found = problems(con)
            print('Not safe to drop: ' + '; '.join(found) if found else 'Safe to drop: the new tables hold everything they do.')
            sys.exit(1 if found else 0)
        print('Dropped: ' + (', '.join(drop(con)) or 'nothing'))


if __name__ == '__main__':
    main()
