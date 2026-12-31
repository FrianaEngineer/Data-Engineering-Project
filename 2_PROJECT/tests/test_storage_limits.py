# The end of the storage redesign, on both backends: how long archived days and run reports are kept
# (engineering/storage_limits.py), and dropping the replaced tables (engineering/maintenance/drop_old_tables.py), which must refuse
# unless the new tables hold everything the old ones do.
# Usage:  uv run pytest 2_PROJECT/tests/test_storage_limits.py   (from the repo root)
from datetime import datetime, timedelta
import json

import pytest

from test_core_wiring import ADMIN, D1, D2, P1, P4, facilities, run
from test_stored_rows import day, make_old, rows, same
from test_storage_merge import CASE, OLD, PDF, old_database
import approvals, auth, core_sync, coverage_forms, daily_inputs, flags, store
import db as dbmod, db_init, drop_old_tables, storage_limits

NOW = datetime(2026, 12, 30, 9, 0)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def temp_db(app_db, monkeypatch):   # on DuckDB and on Postgres (tests/conftest.py)
    monkeypatch.setattr(core_sync, '_actor', lambda: ('ada', 'admin'))
    monkeypatch.setattr(auth, 'user', lambda: ADMIN)
    monkeypatch.setattr(storage_limits, '_DONE', {})


def limits(now=NOW):
    with store.connect() as con:
        return storage_limits.apply(con, now)


def archived_on(archive_id, at):
    with store.connect() as con:
        con.execute('UPDATE archived_days SET archived_at = ? WHERE archive_id = ?', [at, archive_id])


def test_an_archived_day_goes_after_7_days_and_edited_versions_stay():
    first, second = day(D1, P1), day(D2, P1, P1.replace('P001', 'P030'))
    daily_inputs.write_day(first, daily_inputs.text(first).replace('South', 'West'), 'test')
    old, new = store.archive_day(second, 'test'), store.archive_day(first, 'test')
    with store.connect() as con:
        con.execute("UPDATE archived_days SET archived_at = ? WHERE kind = 'edited'", [NOW - 400 * DAY])
    archived_on(old, NOW - 7 * DAY - timedelta(minutes=1))
    archived_on(new, NOW - 7 * DAY + timedelta(minutes=1))
    assert limits() == (1, 0)
    assert list(store.archived()['archive_id']) == [new] and len(store.versions()) == 1
    assert rows("SELECT file_name FROM ingest_log WHERE action = 'archived day deleted'") == [(second,)]
    assert store.next_patient_id() == 'P031'                    # P030 was only on the deleted day, and isn't reused
    assert limits() == (0, 0)
    assert store.restore_day(new) == first and same() == 1      # the other can still come back


def test_a_day_someone_asked_to_restore_waits_for_the_decision():
    archive_id = store.archive_day(day(D1, P1), 'test')
    archived_on(archive_id, NOW - 30 * DAY)
    with store.connect() as con:
        con.execute("INSERT INTO change_requests (request_id, kind, payload, status) VALUES ('C1', 'restore_day', ?, 'pending')",
                    [json.dumps({'archive_id': archive_id})])
    assert limits() == (0, 0) and len(store.archived()) == 1
    with store.connect() as con:
        con.execute("UPDATE change_requests SET status = 'rejected'")
    assert limits() == (1, 0) and store.archived().empty


def report(run_id, at, released=True):
    store.save_run({'run_id': run_id, 'started_at': at.isoformat(), 'finished_at': at.isoformat(), 'released': released,
                    'status': 'GREEN' if released else 'RED', 'day_files': {D1: 'sha'}, 'failed': [], 'skipped': [],
                    'stopped_at': None, 'gold': {'gold_rows': 3}, 'changes': {'tables': {}, 'values': {}},
                    'review': {'held_rows': []}, 'audit': {'scd': [{'rule': 'x' * 1000}]},
                    'steps': [{'name': 'CDC', 'script': 's.py', 'core': False, 'returncode': 0, 'seconds': 1.5, 'stdout': 'long',
                               'stderr': '', 'skipped': None, 'what': 'w'}]})


def kept(run_id):
    return json.loads(rows('SELECT record FROM pipeline_runs WHERE run_id = ?', [run_id])[0][0])


def test_an_old_report_keeps_its_summary_and_the_latest_two_stay_whole():
    report('R1', NOW - 90 * DAY)
    report('R2', NOW - 80 * DAY)                      # the latest released one
    report('R3', NOW - 60 * DAY, released=False)
    report('R4', NOW - 50 * DAY, released=False)      # the latest one
    before = {r: kept(r) for r in ('R2', 'R4')}
    assert limits() == (0, 2) and limits() == (0, 0)
    assert {r: kept(r) for r in before} == before
    r1 = kept('R1')
    assert r1['steps'] == [{'name': 'CDC', 'script': 's.py', 'core': False, 'returncode': 0, 'seconds': 1.5, 'skipped': None}]
    assert (r1['status'], r1['gold'], r1['finished_at']) == ('GREEN', {'gold_rows': 3}, (NOW - 90 * DAY).isoformat())
    assert not {'audit', 'changes', 'review'} & set(r1) and storage_limits.SHORT in kept('R3')
    with store.connect() as con:
        assert flags._run_day_files(con, 'R1') == {D1: 'sha'}                    # what a flag is compared with
        assert db_init.latest_released_run(con) == before['R2']
    assert store.runs()['run_id'].tolist() == ['R4', 'R3', 'R2', 'R1']           # the history still lists every run


def test_a_report_within_30_days_is_left_alone():
    report('R1', NOW - 30 * DAY + timedelta(minutes=1))
    report('R2', NOW)
    assert limits() == (0, 0)


def test_it_runs_once_a_day_and_an_error_does_not_stop_the_page(monkeypatch):
    calls = []
    monkeypatch.setattr(storage_limits, 'apply', lambda con: calls.append(1))
    store.keep_limits()
    store.keep_limits()
    assert calls == [1]

    def broken(con):
        raise daily_inputs.duckdb.Error('no')
    monkeypatch.setattr(storage_limits, '_DONE', {})
    monkeypatch.setattr(storage_limits, 'apply', broken)
    store.keep_limits()
    monkeypatch.setattr(storage_limits, 'apply', lambda con: calls.append(2))
    store.keep_limits()                               # tried again
    assert calls == [1, 2]


def test_the_run_logs_page_shows_a_shortened_run(app_db, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    import period
    if app_db == 'duckdb':
        monkeypatch.setenv('DUCKDB_PATH', str(daily_inputs.DB_PATH))     # the page loads its modules again
    now = datetime.now()
    report('R1', now - 60 * DAY)
    report('R2', now)
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app/streamlit_app.py'), default_timeout=60)
    s = at.session_state
    s['auth_user'], s['goto'], s['period_kept'] = ADMIN, 'runlogs', period.CUSTOM
    s['period_dates'] = ((now - 61 * DAY).date(), (now - 59 * DAY).date())
    at.run()                                          # opening a page is what shortens R1
    assert not at.exception, at.exception
    assert storage_limits.SHORT in kept('R1') and storage_limits.SHORT not in kept('R2')
    said = ' '.join(c.value for c in at.caption)
    assert 'R1' in said and 'only this summary is left' in said and 'No longer kept for this run' in said


def test_dropping_the_old_tables_loses_nothing():
    old_database()
    store.connect().close()
    with store.connect() as con:
        assert len(drop_old_tables.old_tables(con)) == len(OLD)
        gone = drop_old_tables.drop(con)
        assert len(gone) == len(OLD) and drop_old_tables.old_tables(con) == [] and drop_old_tables.drop(con) == []
    assert coverage_forms.pdf(CASE) == PDF + b'3'
    dbmod.forget_schemas()
    with store.connect() as con:                      # opening the app again doesn't bring them back
        assert drop_old_tables.old_tables(con) == [] and not con.has_table('daily_patients')


LOSSES = {
    'archived_days': "DELETE FROM archived_days WHERE kind = 'edited' AND sha256 = 's1'",
    'coverage_cases': "UPDATE coverage_cases SET latest_pdf = NULL WHERE patient_id = 'P001'",
    'coverage_case_events': 'UPDATE coverage_cases SET times_sent_back = 1, verified_at = NULL',
    'flag_events': 'UPDATE flags SET times_reopened = 0',
    'flag counts': 'UPDATE pipeline_runs SET flags_found = 99',
}


@pytest.mark.parametrize('what', LOSSES)
def test_nothing_is_dropped_when_the_new_tables_miss_something(what):
    old_database()
    with store.connect() as con:
        con.execute(LOSSES[what])
        with pytest.raises(RuntimeError, match=what):
            drop_old_tables.drop(con)
        assert len(drop_old_tables.old_tables(con)) == len(OLD)


def test_the_old_core_tables_and_daily_patients_go_too():
    facilities()
    day(D1, P1, P4)
    run('R1')
    make_old()
    assert same() == 2
    with store.connect() as con:
        n = len(drop_old_tables.old_tables(con))
        assert n == (2 if con.backend == 'postgres' else 1)       # daily_patients, and core.patients on Postgres
        con.execute("UPDATE core.daily_rows SET region = 'West' WHERE patient_id = 'P001'")
        with pytest.raises(RuntimeError, match='stored_rows differs'):
            drop_old_tables.drop(con)
        con.execute("UPDATE core.daily_rows SET region = 'South' WHERE patient_id = 'P001'")
        assert len(drop_old_tables.drop(con)) == n
    run('R12')                                        # saving, editing and rebuilding work without them
    daily_inputs.write_day(daily_inputs.files_by_date()[D1][0], daily_inputs.text(daily_inputs.files_by_date()[D1][0]), 'x')
    assert day(D2, P1) and same() == 3
