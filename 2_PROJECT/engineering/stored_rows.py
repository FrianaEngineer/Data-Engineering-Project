# Where each row of the stored days is kept, exactly as it was entered:
#   core.daily_rows   accepted: a released run let it through and the core's own checks took it
#   held_rows         everything else, with why it is there (reason) and since when (held_since):
#       unchecked     its day was added or changed, and no released run has checked it since
#       held          the pipeline or the core held it for a person
#       copy          the same as, or replaced by, another row that was accepted; or the row as it was entered, when the core
#                     accepted it with other values (a reviewer kept the ones from before)
# stored_rows is a view that puts the two together: every row of every current day, whatever its state. A day changed after it was accepted is read from held_rows only, until a released run
# checks it: the core keeps the version it accepted, but that is no longer what is stored.
#   save        hold_day() puts a day's rows in held_rows, unchecked
#   core        core_rules.ingest_day takes out each row it accepts and says why for the others
#   rebuild     db_init.rebuild first brings every accepted row back (return_all), so emptying the core can't lose one, and
#               afterwards compares the rows with the ones from before (after_rebuild)
# from_texts() gives the same rows straight from each day's stored text: what stored_rows always has to equal.
from datetime import datetime

from patient_checks import parse_text

DAY_COLUMNS = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type', 'extract_date']
# city is optional: a day saved before it existed, or a CSV without it, counts as blank. ENTERED_COLUMNS is a row as a person
# fills it in. In the tables city comes last, where an older database gets it.
ENTERED_COLUMNS = [*DAY_COLUMNS[:4], 'city', *DAY_COLUMNS[4:]]
ROW_COLUMNS = DAY_COLUMNS + ['run_date', 'city']
NOT_CHECKED = 'not checked yet'

TABLE = f"""
CREATE TABLE IF NOT EXISTS held_rows(
    file_name VARCHAR NOT NULL, row_num INTEGER NOT NULL, {', '.join(f'{c} VARCHAR' for c in DAY_COLUMNS + ['run_date'])},
    upload_id INTEGER, status VARCHAR NOT NULL CHECK (status IN ('unchecked', 'held', 'copy')), reason VARCHAR,
    held_since TIMESTAMP, city VARCHAR DEFAULT '')"""

# r.birth_date and r.extract_date are dates in the core and text here, as in the days' CSVs.
_ACCEPTED = """
    FROM core.daily_rows r
    JOIN core.day_uploads u ON u.upload_id = r.upload_id
    JOIN day_files f ON f.file_name = u.file_name AND f.batch_date = CAST(r.extract_date AS VARCHAR)
    WHERE NOT EXISTS (SELECT 1 FROM held_rows h WHERE h.file_name = f.file_name
                      AND (h.status = 'unchecked' OR h.row_num = r.row_num))"""
_AS_TEXT = ', '.join(f'CAST(r.{c} AS VARCHAR) AS {c}' if c in ('birth_date', 'extract_date') else f'r.{c}' for c in ROW_COLUMNS)

VIEW = f"""
CREATE OR REPLACE VIEW stored_rows AS
SELECT f.file_name, f.day_number, f.batch_date, r.row_num, {_AS_TEXT} {_ACCEPTED}
UNION ALL
SELECT f.file_name, f.day_number, f.batch_date, r.row_num, {', '.join(f'r.{c}' for c in ROW_COLUMNS)}
    FROM held_rows r JOIN day_files f ON f.file_name = r.file_name"""


# Saving a day and rebuilding the core both move rows between the two tables, so only one of them runs at a time
# (core_rules.ingest_day takes the same lock). On DuckDB the database file already has a single writer.
def lock(con):
    if con.backend == 'postgres':
        con.execute('SELECT pg_advisory_xact_lock(4242)')


def make_table(con):
    con.execute(TABLE)
    if con.backend == 'postgres':
        con.execute('CREATE INDEX IF NOT EXISTS held_rows_day ON held_rows (file_name, row_num)')
        con.execute('CREATE INDEX IF NOT EXISTS held_rows_patient ON held_rows (patient_id)')


# The view needs the app's day_files; a core on its own (tests, db_init on an empty database) has none.
def make_view(con):
    if con.has_table('day_files'):
        con.execute(VIEW)


def _insert(con, rows):
    marks = ', '.join('?' * (len(ROW_COLUMNS) + 6))
    con.executemany(f'INSERT INTO held_rows (file_name, row_num, {", ".join(ROW_COLUMNS)}, upload_id, status, reason, '
                    f'held_since) VALUES ({marks})', rows)


def hold_day(con, file_name, rows, now=None):
    """A saved day's rows ([ROW_COLUMNS values], in file order), in place of the ones held for it before."""
    drop_day(con, file_name)
    _insert(con, [[file_name, n, *r, None, 'unchecked', NOT_CHECKED, now or datetime.now()] for n, r in enumerate(rows, 1)])


def drop_day(con, file_name):
    con.execute('DELETE FROM held_rows WHERE file_name = ?', [file_name])


def rename_day(con, old, new):
    con.execute('UPDATE held_rows SET file_name = ? WHERE file_name = ?', [new, old])
    con.execute('UPDATE core.day_uploads SET file_name = ? WHERE file_name = ?', [new, old])


def fill(con, rows):
    """Every stored row as unchecked, given as (file_name, row_num, ROW_COLUMNS values): a database from before
    held_rows existed, or one just copied from another."""
    con.execute('DELETE FROM held_rows')
    saved = dict(con.rows('SELECT file_name, ingested_at FROM day_files'))
    _insert(con, [[*r, None, 'unchecked', NOT_CHECKED, saved.get(r[0])] for r in rows])


def return_all(con):
    """Bring every accepted row back to held_rows and mark all of them unchecked, before the core is emptied."""
    # Rows of a file that isn't one of the stored days were held for the core alone, and go with it: upload numbers start
    # again, so they would look like a new upload's.
    con.execute('DELETE FROM held_rows' + (' WHERE file_name NOT IN (SELECT file_name FROM day_files)'
                                           if con.has_table('day_files') else ''))
    if not con.has_table('stored_rows'):
        return
    # Read first, written after: marking one row unchecked would already hide its day's accepted rows from the view.
    accepted = con.rows(f'SELECT f.file_name, r.row_num, {_AS_TEXT}, f.ingested_at {_ACCEPTED}')
    con.execute("UPDATE held_rows SET upload_id = NULL, status = 'unchecked', reason = ?, held_since = (SELECT f.ingested_at "
                'FROM day_files f WHERE f.file_name = held_rows.file_name)', [NOT_CHECKED])
    _insert(con, [[*r[:-1], None, 'unchecked', NOT_CHECKED, r[-1]] for r in accepted])


def _waiting(con):
    """{(date, values, reason): since} of the rows held for a person now, so a rebuild keeps how long they have waited."""
    return {tuple(r[:-1]): r[-1] for r in con.rows(
        f'SELECT f.batch_date, {", ".join("h." + c for c in ROW_COLUMNS)}, h.reason, h.held_since FROM held_rows h '
        "JOIN day_files f ON f.file_name = h.file_name WHERE h.status <> 'unchecked'")}


def every_row(con, table='stored_rows'):
    return sorted(con.rows(f'SELECT file_name, row_num, {", ".join(ROW_COLUMNS)} FROM {table}'), key=repr)


def from_texts(con):
    """every_row() as the stored days' texts give it. A text without run_date is an imported or restored day's: its rows
    count as entered on their own date (daily_inputs._run_dates)."""
    out = []
    for name, raw in con.rows('SELECT file_name, raw_csv FROM day_files'):
        df, _ = parse_text(raw)
        rows = df.reindex(columns=ROW_COLUMNS).fillna('').astype(str)
        rows['run_date'] = [r or d for r, d in zip(rows['run_date'], rows['extract_date'])]
        out += [(name, n, *r) for n, r in enumerate(rows.values.tolist(), 1)]
    return sorted(out, key=repr)


def before_rebuild(con):
    return {'waiting': _waiting(con), 'rows': every_row(con)}


def after_rebuild(con, record, before, now=None):
    """Give each row of a day the run checked, and the core didn't take, the run's reason for holding it. Then check that
    the rebuild kept every row; an error here undoes it."""
    now, record = now or datetime.now(), record or {}
    checked, why = record.get('day_files') or {}, {}
    for r in (record.get('review') or {}).get('held_rows', []):
        why.setdefault((r.get('batch_date', ''), (r.get('patient_id') or '').strip()), []).append(r.get('reason') or 'held')
    left = con.rows('SELECT h.file_name, h.row_num, h.patient_id, f.batch_date, f.sha256 FROM held_rows h JOIN day_files f '
                    "ON f.file_name = h.file_name WHERE h.status = 'unchecked'")
    con.executemany("UPDATE held_rows SET status = 'held', reason = ?, held_since = ? WHERE file_name = ? AND row_num = ?",
                    [['; '.join(dict.fromkeys(why.get((d, (p or '').strip()), ['not let through by the last released run']))),
                      now, name, n] for name, n, p, d, sha in left if checked.get(d) == sha])
    since = before['waiting']
    cols = ', '.join('h.' + c for c in ROW_COLUMNS)
    con.executemany('UPDATE held_rows SET held_since = ? WHERE file_name = ? AND row_num = ?',
                    [[since[tuple(k)], name, n] for name, n, *k in con.rows(
                        f'SELECT h.file_name, h.row_num, f.batch_date, {cols}, h.reason FROM held_rows h JOIN day_files f '
                        "ON f.file_name = h.file_name WHERE h.status <> 'unchecked'") if tuple(k) in since])
    after = every_row(con)
    if after != before['rows']:
        lost, extra = [r for r in before['rows'] if r not in after], [r for r in after if r not in before['rows']]
        raise RuntimeError(f'Rebuilding the core would not have kept every stored row, so nothing was changed. Missing: '
                           f'{lost[:5]}; not expected: {extra[:5]}')
