# Keeps the core schema (db/*.sql, engineering/core_rules.py) in step with the days the app saves, in the same
# database as the app's tables (engineering/db.py: Postgres or DuckDB, by DB_BACKEND).
# The order is: a day is saved as submitted -> the pipeline checks it and holds rows that need a person (Rows to
# review) -> after a GREEN or YELLOW run, the core takes the rows that run let through, through its own checks.
#   preview_day   what the checks would do with a file, shown before Save (nothing is kept)
#   after_run     called by pipeline.run(): rebuild the core from the run's released rows (db_init.released_days),
#                 with review decisions, discharge answers and facilities re-applied; a RED or FAILED run changes
#                 nothing
# A core step that fails never undoes a save or a run; a warning is shown. Connections are opened per call and closed straight away, so the pipeline
# steps (separate processes) can always open a DuckDB file.
from contextlib import contextmanager
from pathlib import Path
import csv, io, sys

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'engineering'))
import importlib
import db as coredb, core_rules, db_init, daily_inputs
for _m in (core_rules, db_init):   # db.py is not reloaded: it holds the connection caches (restart the app)
    importlib.reload(_m)
import auth

PREFILL_COLUMNS = ['patient_id', 'admission_id', 'birth_date', 'sex', 'region', 'coverage_type', 'facility_id',
                   'admission_type', 'extract_date']


def backend():
    return coredb.settings()['DB_BACKEND']


@contextmanager
def session():
    b = backend()
    c = coredb.connect(b, duckdb_path=daily_inputs.DB_PATH if b == 'duckdb' else None)
    try:
        if coredb.first_time(c, 'core'):
            db_init.init(c)
        yield c
    finally:
        c.close()


def ready(c):
    return bool(c.one('SELECT count(*) FROM core.facilities'))


def _note(kind, msg):
    try:
        st.session_state.setdefault('flash', []).append((kind, msg))
    except Exception:   # outside a Streamlit session (scripts, tests)
        pass


def _actor():
    u = auth.user() or {}
    return u.get('username', 'app'), u.get('role', 'unknown')


def summary(res):
    if res.status == 'no_change':
        return f'the same file was already loaded for {res.extract_date}, so nothing changed'
    c = res.counts
    parts = [f'{c[k]} {k.replace("_", " ")}' for k in ('loaded', 'unchanged', 'held', 'duplicate_copy') if c.get(k)]
    if res.admitted:
        parts.append(f'{len(res.admitted)} admitted')
    if res.transferred:
        parts.append(f'{len(res.transferred)} transferred (' + ', '.join(f'{a}→{b}' for a, b in res.transferred) + ')')
    if res.reviews:
        parts.append(f'{res.reviews} to review')
    return ', '.join(parts) or 'no rows'


# ---- read side for the page ---------------------------------------------------------------------------------

def status():
    """Everything the upload page shows. {'error': text} when the core database can't be reached."""
    try:
        with session() as c:
            if not ready(c):
                return {'ready': False, 'backend': backend()}
            return {
                'ready': True, 'backend': backend(),
                'census': c.df('SELECT facility_id, facility_name, patients_now FROM core.facility_census '
                               'ORDER BY facility_id'),
                'pending': core_rules.pending_discharges(c),
                'reviews': c.df('SELECT * FROM core.open_reviews ORDER BY review_id DESC'),
                'prefill': c.df('SELECT * FROM core.daily_prefill ORDER BY patient_id'),
                'latest': c.one('SELECT max(extract_date) FROM core.daily_rows'),
            }
    except Exception as e:
        return {'error': str(e), 'backend': backend()}


# The next day's file: core.daily_prefill, dated the app's next day (the view dates it from the core's own rows,
# which are empty right after set-up).
def prefill_csv(prefill, extract_date):
    df = prefill.reindex(columns=PREFILL_COLUMNS).copy()
    df['birth_date'] = df['birth_date'].astype(str).str[:10]
    df['extract_date'] = str(extract_date)
    return df.to_csv(index=False)


# ---- actions ------------------------------------------------------------------------------------------------

def _verified():
    import coverage_cases
    return [(r.patient_id, r.new_value) for r in coverage_cases.cases("WHERE status = 'verified'").itertuples()]


def _build(days, actor):
    """Replay these days into the core (decisions, discharge answers and facilities are kept), then accept the
    coverage changes already verified. Returns (results, settled, pending discharges)."""
    verified = _verified()      # read from the app before the core connection opens
    accepted = daily_inputs.accepted_rows()
    with session() as c:
        with c.transaction():
            results = db_init.build(c, days, actor=actor, reset=True)
            settled = sum(len(core_rules.accept_coverage_change(c, pid, new, actor)) for pid, new in verified)
            settled += sum(len(core_rules.accept_detail_change(c, pid, d, actor)) for pid, d, _ in accepted)
        pending = len(core_rules.pending_discharges(c))
    if pending:
        try:
            st.session_state['core_ask_discharge'] = True
        except Exception:
            pass
    return results, settled, pending


def build_from_app_days():
    """Admin: build the core from the latest released (GREEN or YELLOW) pipeline run: the days it checked, without
    the rows it held."""
    if (auth.user() or {}).get('role') != core_rules.ADMIN:
        raise PermissionError('only an admin can build the core database')
    with daily_inputs.connect(read_only=True) as con:
        record = db_init.latest_released_run(con) if con.has_table('pipeline_runs') else None
        days = db_init.released_days(record, con) if record else []
    if not record:
        raise ValueError('There is no GREEN or YELLOW pipeline run yet. The core only takes rows a released run let '
                         'through: run the pipeline first (Gates & pipeline run).')
    actor, _ = _actor()
    results, settled, _ = _build(days, f'{actor} (build)')
    return _summary(record, days, results, settled)


def _summary(record, days, results, settled):
    held = len(record.get('review', {}).get('held_rows', []))
    caught = sum(r.reviews for r in results.values())
    return (f'{len(days)} days from {record["run_id"]} ({record["status"]}); {held} row(s) the pipeline held stay on Rows '
            f'to review; {caught} caught by the core\'s own checks; {settled} settled by verified coverage changes')


# Called by pipeline.run() after every run: the core follows the pipeline's verdict. A released (GREEN or YELLOW)
# run rebuilds it from the days that run checked, without the rows it held; any other run leaves it as it was.
def after_run(record):
    try:
        with session() as c:
            built = ready(c)
        if not built:
            return None
        if not record.get('released'):
            _note('info', f'Core database ({backend()}) not updated: it only takes rows from a GREEN or YELLOW run, and '
                          f'this run is {record.get("status")}. It keeps the rows of the last released run.')
            return None
        days = db_init.released_days(record)
        actor, _ = _actor()
        results, settled, _ = _build(days, f'{actor} (pipeline {record["run_id"]})')
    except Exception as e:
        _note('warning', f'The pipeline ran, but the core database ({backend()}) was not updated: {e}')
        return None
    _note('success', f'Core database ({backend()}) updated: {_summary(record, days, results, settled)}.')
    return results


# Called when the Insurance Verifier verifies a coverage change (coverage_cases.decide).
def coverage_verified(patient_id, new_value):
    actor, _ = _actor()
    try:
        with session() as c:
            if ready(c):
                return core_rules.accept_coverage_change(c, patient_id, new_value, actor)
    except Exception as e:
        _note('warning', f'The coverage change was verified, but the core database ({backend()}) was not updated: {e}')
    return []


def answer_discharge(admission_id, discharged):
    actor, _ = _actor()
    with session() as c:
        return core_rules.answer_discharge(c, admission_id, discharged, actor)


def preview_day(raw, file_name):
    """core_rules.preview for the upload page: None when the core isn't built, {'error': text} when the file
    can't be read."""
    actor, role = _actor()
    try:
        with session() as c:
            if not ready(c):
                return None
            return core_rules.preview(c, raw, file_name, actor, role)
    except ValueError as e:
        return {'error': str(e)}


def audit():
    with session() as c:
        return core_rules.audit(c) if ready(c) else None


def resolve(review_id, accept, use_row=None):
    actor, _ = _actor()
    with session() as c:
        return core_rules.resolve_review(c, review_id, accept, actor, use_row=use_row)


def held_copies(upload_id, patient_id):
    """The held rows of an upload for a patient (the copies an in-file duplicate review chooses between)."""
    with session() as c:
        return c.df('SELECT row_num, birth_date, sex, region, coverage_type, facility_id, admission_type '
                    "FROM core.daily_staging WHERE upload_id = ? AND patient_id = ? AND disposition = 'held' "
                    'ORDER BY row_num', (upload_id, patient_id))


# The app's day files keep their 8 columns (the pipeline outputs are fixed), so a prefilled CSV's admission_id
# column is taken out of the copy the app saves. Rows are otherwise kept exactly as uploaded, malformed ones too.
def without_admission_id(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or 'admission_id' not in rows[0]:
        return text
    i = rows[0].index('admission_id')
    out = io.StringIO()
    w = csv.writer(out, lineterminator='\n')
    for r in rows:
        w.writerow(r[:i] + r[i + 1:] if len(r) > i else r)
    return out.getvalue()
