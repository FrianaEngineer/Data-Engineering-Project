# Persistent flag tracking (app/flags.py) against a temporary DuckDB and the Postgres test database. Run records are built by hand, so no
# pipeline script runs and the project's own data/warehouse.duckdb is never opened.
# Usage:  uv run pytest 2_PROJECT/tests/test_flags.py   (from the repo root)
from pathlib import Path
import io, sys

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import store, flags, daily_inputs

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'


@pytest.fixture(autouse=True)
def temp_db(app_db):     # every test runs on DuckDB and on Postgres (tests/conftest.py)
    pass


def day(date, p1_sex='M', p2_region='South', p1_coverage='Medicare'):
    return (HEADER + f'P1,1950-01-01,{p1_sex},South,{p1_coverage},F001,Emergency,{date}\n'
            f'P2,1960-01-01,F,{p2_region},Medicare,F001,Emergency,{date}\n')


def edit(name, text):
    store.write_day(name, pd.read_csv(io.StringIO(text), dtype=str), 'test edit')
    return store.query('SELECT ingested_at FROM day_files WHERE file_name = ?', [name])['ingested_at'][0]


def shas():
    return dict(store.query('SELECT batch_date, sha256 FROM day_files').values.tolist())


# A run record as pipeline.run() saves it. flagged: intake issues (patient_id, date, rule); scd: patients
# coverage_history.py quarantined for coverage_changed_multiple_times.
def run(run_id, started, flagged=(), scd=(), bronze_ok=True, scd_ok=True):
    record = {'run_id': run_id, 'started_at': started, 'status': 'GREEN' if bronze_ok else 'FAILED',
              'released': bronze_ok,
              'steps': [{'name': 'Build bronze', 'returncode': 0 if bronze_ok else 1},
                        {'name': 'SCD1 / SCD2', 'returncode': 0 if scd_ok else 1}],
              'intake': {'up_to': '2026-10-19'} if bronze_ok else {}, 'day_files': shas(),
              'audit': {'scd': [{'record_key': p, 'dataset': 'all days', 'rule': 'coverage_changed_multiple_times',
                                 'detail': 'coverage changed 2 times: Medicare (2026-10-18) -> Medicaid (2026-10-19)'}
                                for p in scd]} if scd_ok else {},
              'review': {'held_rows': [], 'human_review': [
                  {'patient_id': p, 'extract_date': d, 'event': r, 'detail': f'{r} for {p}'} for p, d, r in flagged]}}
    store.save_run(record)
    flags.sync(record)
    return record


def flag(fid):
    return flags.by_key()[fid]


SEX = ('P1', '2026-10-19', 'sex_changed')
FID = 'P1|2026-10-19|sex_changed'
COV = 'P1|all days|coverage_changed_multiple_times'


def run_row(run_id):
    return store.query('SELECT * FROM pipeline_runs WHERE run_id = ?', [run_id]).iloc[0]


def test_repeat_detection_keeps_first_flagged():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    run('R2', '2026-10-22T08:00:00', [SEX])
    run('R2', '2026-10-22T08:00:00', [SEX])   # the same run synced twice
    f = flag(FID)
    assert f['status'] == 'open' and f['source'] == 'intake'
    assert f['first_flagged_at'] == pd.Timestamp('2026-10-19 08:00') and f['last_seen_run'] == 'R2'
    assert len(flags.all_flags()) == 1 and f['times_reopened'] == 0
    assert (run_row('R1')['flags_found'], run_row('R1')['flags_opened'], run_row('R2')['flags_opened']) == (1, 1, 0)


def test_failed_run_changes_nothing():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    edit('day1_patients.csv', day('2026-10-19'))
    run('R2', '2026-10-20T08:00:00', bronze_ok=False)
    assert flag(FID)['status'] == 'open' and run_row('R2')['checks_rerun'] == 'scd'


def test_correction_resolves_with_save_and_verify_times():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    fixed = edit('day1_patients.csv', day('2026-10-19'))                       # P1's sex corrected
    later = edit('day1_patients.csv', day('2026-10-19', p2_region='West'))   # an unrelated later save
    assert later > fixed
    run('R2', '2026-10-25T08:00:00')
    f = flag(FID)
    assert f['status'] == 'resolved' and f['resolution_method'] == 'correction'
    assert f['correction_saved_at'] == fixed          # the save holding the correction, not the last save
    assert f['verified_at'] == pd.Timestamp('2026-10-25 08:00') == f['resolved_at']
    assert f['first_flagged_at'] == pd.Timestamp('2026-10-19 08:00')
    assert run_row('R2')['flags_resolved'] == 1 and run_row('R2')['days_checked'] == 1


def test_correction_on_an_earlier_day_counts():
    store.save_day(day('2026-10-18', 'F'), '2026-10-18', 'test')
    store.save_day(day('2026-10-19'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    edit('day1_patients.csv', day('2026-10-18'))   # the day before was the wrong one
    run('R2', '2026-10-20T08:00:00')
    f = flag(FID)
    assert f['status'] == 'resolved' and '2026-10-18' in f['resolution']


def test_unrelated_edit_or_no_change_needs_review():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    edit('day1_patients.csv', day('2026-10-19', 'F', p2_region='West'))   # only P2 changed
    run('R2', '2026-10-20T08:00:00')
    f = flag(FID)
    assert f['status'] == 'needs_review' and pd.isna(f['resolved_at']) and pd.isna(f['correction_saved_at'])
    assert 'no saved change' in f['review_note']
    # a later edit doesn't resolve it: the issue had already gone
    edit('day1_patients.csv', day('2026-10-19'))
    run('R3', '2026-10-21T08:00:00')
    assert flag(FID)['status'] == 'needs_review'


def test_archived_day_needs_review():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    store.archive_day('day1_patients.csv', 'test')
    run('R2', '2026-10-20T08:00:00')
    f = flag(FID)
    assert f['status'] == 'needs_review' and 'archived or re-dated' in f['review_note']


def test_manual_resolution_needs_a_note():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    with pytest.raises(ValueError):
        flags.resolve_manually(FID, 'still raised')     # open flags can't be resolved by hand
    run('R2', '2026-10-20T08:00:00')
    with pytest.raises(ValueError):
        flags.resolve_manually(FID, '  ')
    flags.resolve_manually(FID, 'checked the source record; F is right', 'Demo Admin')
    f = flag(FID)
    assert f['status'] == 'resolved' and f['resolution_method'] == 'manual'
    assert pd.isna(f['verified_at']) and pd.isna(f['correction_saved_at']) and not pd.isna(f['resolved_at'])
    assert f['needs_review_at'] == pd.Timestamp('2026-10-20 08:00') and f['resolved_by'] == 'Demo Admin'
    assert len(store.query("SELECT * FROM ingest_log WHERE action = 'flag resolved manually'")) == 1


def test_confirmed_readmission_resolves():
    store.save_day(day('2026-10-19'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [('P1', '2026-10-19', 're-added')])
    store.confirm_readmission('P1', '2026-10-19')
    run('R2', '2026-10-20T08:00:00')
    f = flag('P1|2026-10-19|re-added')
    assert f['resolution_method'] == 'readmission_confirmed' and not pd.isna(f['correction_saved_at'])
    assert f['verified_at'] == pd.Timestamp('2026-10-20 08:00')


def test_reopen_keeps_history_and_first_flagged():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    edit('day1_patients.csv', day('2026-10-19'))
    run('R2', '2026-10-20T08:00:00')
    run('R3', '2026-10-21T08:00:00', [SEX])
    f = flag(FID)
    assert f['status'] == 'open' and f['first_flagged_at'] == pd.Timestamp('2026-10-19 08:00')
    assert f['opened_at'] == pd.Timestamp('2026-10-21 08:00') and pd.isna(f['correction_saved_at'])
    assert f['times_reopened'] == 1


def test_needs_review_raised_again_is_open():
    store.save_day(day('2026-10-19', 'F'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', [SEX])
    run('R2', '2026-10-20T08:00:00')
    run('R3', '2026-10-21T08:00:00', [SEX])
    f = flag(FID)
    assert f['status'] == 'open' and f['review_note'] is None and f['opened_at'] == pd.Timestamp('2026-10-19 08:00')


def test_scd_coverage_issue_is_tracked_and_needs_its_own_check():
    store.save_day(day('2026-10-19', p1_coverage='Medicaid'), '2026-10-19', 'test')
    run('R1', '2026-10-19T08:00:00', scd=['P1'])
    f = flag(COV)
    assert f['status'] == 'open' and f['source'] == 'scd' and f['batch_date'] == 'all days'
    edit('day1_patients.csv', day('2026-10-19'))
    run('R2', '2026-10-20T08:00:00', scd_ok=False)       # intake re-ran, SCD didn't: not re-checked
    assert flag(COV)['status'] == 'open'
    run('R3', '2026-10-21T08:00:00')
    f = flag(COV)
    assert f['status'] == 'resolved' and f['resolution_method'] == 'correction'


def test_upgrade_from_first_flag_schema(app_db):
    if app_db == 'postgres':
        pytest.skip('databases from the first flag schema are DuckDB files')
    con = duckdb.connect(str(daily_inputs.DB_PATH))
    con.execute('''CREATE TABLE flags(
        flag_id VARCHAR PRIMARY KEY, patient_id VARCHAR, batch_date VARCHAR, rule VARCHAR, file_name VARCHAR,
        held BOOLEAN, detail VARCHAR, status VARCHAR, first_flagged_at TIMESTAMP, first_flagged_run VARCHAR,
        opened_at TIMESTAMP, last_seen_at TIMESTAMP, last_seen_run VARCHAR,
        fixed_at TIMESTAMP, resolved_at TIMESTAMP, resolved_run VARCHAR, resolution VARCHAR)''')
    con.execute('CREATE TABLE flag_events(flag_id VARCHAR, event_at TIMESTAMP, run_id VARCHAR, event VARCHAR, detail VARCHAR)')
    con.execute('''CREATE TABLE flag_syncs(run_id VARCHAR PRIMARY KEY, synced_at TIMESTAMP, complete BOOLEAN,
                   detected INTEGER, opened INTEGER, resolved INTEGER)''')
    t = '2026-10-19 08:00:00'
    for fid, text in [('A|2026-10-19|sex_changed', 'Corrected: the day 2026-10-19 was edited'),
                      ('B|2026-10-19|sex_changed', 'No longer raised; no correction or confirmation was recorded'),
                      ('C|2026-10-19|sex_changed', 'The day 2026-10-19 was archived or re-dated')]:
        con.execute(f"INSERT INTO flags VALUES (?, ?, '2026-10-19', 'sex_changed', '', true, '', 'resolved', "
                    f"'{t}', 'R1', '{t}', '{t}', 'R1', '2026-10-25 09:00', '2026-10-26 08:00', 'R2', ?)",
                    [fid, fid[0], text])
        con.execute(f"INSERT INTO flag_events VALUES (?, '{t}', 'R1', 'flagged', '')", [fid])
    con.close()
    f = flags.by_key()
    a, b, c = f['A|2026-10-19|sex_changed'], f['B|2026-10-19|sex_changed'], f['C|2026-10-19|sex_changed']
    assert a['status'] == 'resolved' and a['correction_saved_at'] == pd.Timestamp('2026-10-25 09:00')
    assert a['verified_at'] == pd.Timestamp('2026-10-26 08:00') and a['source'] == 'intake'
    assert b['status'] == c['status'] == 'needs_review' and pd.isna(b['resolved_at'])
    assert 'no correction' in b['review_note'] and b['first_flagged_at'] == pd.Timestamp(t)
    assert pd.notna(b['needs_review_at']) and pd.isna(a['needs_review_at']) and a['times_reopened'] == 0


def test_open_for_rounds_to_the_nearest_hour():
    hours = lambda end: flags.hours_open('2026-11-01 09:00', end)
    assert hours('2026-11-01 09:29:59') == 0      # under 30 minutes
    assert hours('2026-11-01 09:30') == 1         # 30 minutes rounds up
    assert hours('2026-11-01 10:29:59') == 1
    assert hours('2026-11-01 10:30') == 2         # 1 h 30 min rounds up
    assert flags.hours_open('2026-10-19 23:00', '2026-10-25 01:00') == 122
    assert flags.open_for_text('2026-11-01 09:54:14', '2026-11-01 09:54:48') == '0 hours'
    assert flags.open_for_text('2026-11-01 09:00', '2026-11-01 09:45') == '1 hour'
    assert flags.open_for_text('2026-10-19 23:00', '2026-10-25 01:00') == '122 hours'
    assert flags.open_for_text(pd.Timestamp.now()) == '0 hours'
