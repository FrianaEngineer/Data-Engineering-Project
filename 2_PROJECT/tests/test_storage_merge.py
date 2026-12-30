# The merged tables (engineering/storage_merge.py): a database made before the merge keeps everything it should, the
# merge runs once and undoes itself when something doesn't add up, and the steps that write to the merged tables work.
# Usage:  uv run pytest 2_PROJECT/tests/test_storage_merge.py   (from the repo root)
from datetime import datetime
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import store, daily_inputs, flags, coverage_cases, coverage_forms, storage_merge
import db as dbmod

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
PDF = b'%PDF-1.4\n%test\n'
REC = {'username': 'reception', 'name': 'Demo Receptionist', 'role': 'receptionist'}
VER = {'username': 'verifier', 'name': 'Demo Verifier', 'role': 'verifier'}
CHANGE = {'patient_id': 'P001', 'old_value': 'Medicare', 'new_value': 'Medicaid', 'old_value_last_seen': '2026-01-01',
          'changed_on': '2026-01-02'}
CASE = 'CASE_P001_2026-01-02'
REASON = coverage_cases.REASONS[0]

# The tables as the app made them before the merge.
OLD_SCHEMA = """
CREATE TABLE day_files(file_name VARCHAR PRIMARY KEY, day_number INTEGER, batch_date VARCHAR, row_count INTEGER,
    sha256 VARCHAR, raw_csv VARCHAR, source VARCHAR, ingested_at TIMESTAMP);
CREATE TABLE day_file_versions(file_name VARCHAR, day_number INTEGER, batch_date VARCHAR, sha256 VARCHAR, raw_csv VARCHAR,
    source VARCHAR, ingested_at TIMESTAMP, superseded_at TIMESTAMP, superseded_by VARCHAR);
CREATE TABLE archived_days(archive_id VARCHAR PRIMARY KEY, file_name VARCHAR, day_number INTEGER, batch_date VARCHAR,
    row_count INTEGER, sha256 VARCHAR, raw_csv VARCHAR, source VARCHAR, ingested_at TIMESTAMP, archived_at TIMESTAMP, reason VARCHAR);
CREATE TABLE coverage_cases(case_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, new_value VARCHAR,
    changed_on VARCHAR, status VARCHAR, multiple_changes BOOLEAN, change_count INTEGER, created_by VARCHAR, created_name VARCHAR,
    created_role VARCHAR, created_at TIMESTAMP, updated_at TIMESTAMP, request_id VARCHAR);
CREATE TABLE coverage_case_events(case_id VARCHAR, event_at TIMESTAMP, actor VARCHAR, actor_name VARCHAR, actor_role VARCHAR,
    event VARCHAR, status VARCHAR, reason VARCHAR, detail VARCHAR, form_id VARCHAR);
CREATE TABLE coverage_forms(form_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, new_value VARCHAR,
    old_value_last_seen VARCHAR, changed_on VARCHAR, file_name VARCHAR, size_bytes INTEGER, sha256 VARCHAR,
    note VARCHAR, uploaded_at TIMESTAMP, pdf BLOB, source VARCHAR);
CREATE TABLE pipeline_runs(run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, status VARCHAR, released BOOLEAN, record VARCHAR);
CREATE TABLE flags(flag_id VARCHAR PRIMARY KEY, patient_id VARCHAR, batch_date VARCHAR, rule VARCHAR, file_name VARCHAR,
    held BOOLEAN, detail VARCHAR, status VARCHAR, first_flagged_at TIMESTAMP, first_flagged_run VARCHAR, opened_at TIMESTAMP,
    last_seen_at TIMESTAMP, last_seen_run VARCHAR, correction_saved_at TIMESTAMP, resolved_at TIMESTAMP, resolved_run VARCHAR,
    resolution VARCHAR, source VARCHAR, verified_at TIMESTAMP, resolution_method VARCHAR, review_note VARCHAR);
CREATE TABLE flag_events(flag_id VARCHAR, event_at TIMESTAMP, run_id VARCHAR, event VARCHAR, detail VARCHAR);
CREATE TABLE flag_syncs(run_id VARCHAR PRIMARY KEY, synced_at TIMESTAMP, complete BOOLEAN, detected INTEGER, opened INTEGER,
    resolved INTEGER, checked VARCHAR, needs_review INTEGER);
"""


@pytest.fixture(autouse=True)
def temp_db(app_db):     # every test runs on DuckDB and on Postgres (tests/conftest.py)
    pass


def t(day, hour=9):
    return datetime(2026, 1, day, hour)


def raw():
    """A connection that creates and upgrades nothing."""
    return (dbmod.connect('postgres') if dbmod.backend() == 'postgres' else
            dbmod.connect('duckdb', duckdb_path=daily_inputs.DB_PATH))


def put(con, table, *rows):
    for r in rows:
        con.execute(f'INSERT INTO {table} VALUES ({", ".join("?" * len(r))})', list(r))


def old_database():
    with raw() as con:
        con.execute(con.ddl(OLD_SCHEMA))
        put(con, 'day_files', ('day1_patients.csv', 1, '2026-01-01', 1, 's3', HEADER + 'P003,x\n', 'app', t(3)))
        put(con, 'day_file_versions', ('day1_patients.csv', 1, '2026-01-01', 's1', HEADER + 'P050,x\n', 'app', t(1), t(2), 'edited'),
            ('day1_patients.csv', 1, '2026-01-01', 's2', HEADER + 'P004,x\n', 'app', t(2), t(3), 'replaced'))
        put(con, 'archived_days', ('A1', 'day9_patients.csv', 9, '2026-01-09', 1, 's9', HEADER + 'P007,x\n', 'app', t(1), t(4), 'not needed'))
        put(con, 'coverage_cases', (CASE, 'P001', 'Medicare', 'Medicaid', '2026-01-02', 'verified', False, 1, 'reception',
                                    'Demo Receptionist', 'receptionist', t(2), t(8), None))
        who, ver = ('reception', 'Demo Receptionist', 'receptionist'), ('verifier', 'Demo Verifier', 'verifier')
        put(con, 'coverage_case_events',
            (CASE, t(2), *who, 'submitted', 'awaiting_verification', '', 'sent', 'F1'),
            (CASE, t(3), *ver, 'correction needed', 'returned', 'first reason', 'first note', None),
            (CASE, t(4), *who, 'resubmitted', 'awaiting_verification', 'first reason', 'fixed once', None),
            (CASE, t(5), *ver, 'unable to verify', 'returned', 'second reason', 'second note', None),
            (CASE, t(6), *who, 'resubmitted', 'awaiting_verification', 'second reason', 'fixed twice', 'F2'),
            (CASE, t(7), *ver, 'verified', 'verified', '', '', 'F3'),
            (CASE, t(8), *ver, 'pipeline rerun', 'verified', '', 'pipeline finished GREEN', None))
        form = lambda fid, pid, at, body, note='': (fid, pid, 'Medicare', 'Medicaid', '2026-01-01', '2026-01-02', f'{fid}.pdf',
                                                    len(body), f'sha{fid}', note, at, body, 'filled')
        put(con, 'coverage_forms', form('F0', 'P001', t(1), PDF + b'0'), form('F1', 'P001', t(2), PDF + b'1'),
            form('F2', 'P001', t(6), PDF + b'2'), form('F3', 'P001', t(7), PDF + b'3', 'Section 5: Verified, by Demo Verifier'),
            form('F9', 'P009', t(3), PDF + b'9'))         # its change never became a case
        put(con, 'pipeline_runs', ('R1', t(1), 'GREEN', True, '{"run_id": "R1", "day_files": {"2026-01-01": "s1"}}'),
            ('R2', t(2), 'FAILED', False, '{"run_id": "R2"}'))
        put(con, 'flag_syncs', ('R1', t(1, 10), True, 3, 2, 1, 'intake, scd', 1))
        for fid in ('P001|2026-01-01|sex_changed', 'P002|2026-01-01|sex_changed'):
            con.execute("INSERT INTO flags (flag_id, patient_id, batch_date, rule, status, source, first_flagged_at, opened_at) "
                        "VALUES (?, ?, '2026-01-01', 'sex_changed', 'open', 'intake', ?, ?)", [fid, fid[:4], t(1), t(5)])
        put(con, 'flag_events', *[('P001|2026-01-01|sex_changed', t(d), 'R1', e, '') for d, e in
                                  enumerate(['flagged', 'needs_review', 'resolved', 'reopened', 'needs_review', 'resolved', 'reopened'], 1)])
    dbmod.forget_schemas()


OLD = list(storage_merge.OLD_TABLES)


def contents(tables):
    with raw() as con:
        return {n: sorted(map(repr, con.rows(f'SELECT * FROM {n}'))) for n in tables}


def test_an_old_database_is_merged_once_and_its_old_tables_are_left_alone():
    old_database()
    before = contents(OLD)
    store.connect().close()
    # days: the edited versions sit beside the archived day, told apart by kind
    assert list(store.archived()['archive_id']) == ['A1']
    v = store.versions('day1_patients.csv')
    assert list(v['sha256']) == ['s2', 's1'] and list(v['reason']) == ['replaced', 'edited'] and v['replaced_at'][0] == t(3)
    assert store.next_patient_id() == 'P051'
    # the case: newest step of each kind, both times it was sent back, and the newest form
    c = coverage_cases.get(CASE)
    assert (c['old_value'], c['new_value'], c['status']) == ('Medicare', 'Medicaid', 'verified')
    assert (c['submitted_by'], c['submitted_at'], c['verified_by'], c['verified_at']) == ('reception', t(2), 'verifier', t(7))
    assert (c['times_sent_back'], c['sent_back_at'], c['sent_back_reason'], c['sent_back_notes']) == (2, t(5), 'second reason', 'second note')
    assert (c['resubmitted_at'], c['resubmitted_note'], c['rerun_at'], c['rerun_result']) == (t(6), 'fixed twice', t(8), 'pipeline finished GREEN')
    assert coverage_forms.pdf(CASE) == PDF + b'3' and c['pdf_sha256'] == 'shaF2' and c['old_value_last_seen'] == '2026-01-01'
    assert list(coverage_cases.log(CASE)['event']) == ['submitted', 'unable to verify', 'resubmitted', 'verified', 'pipeline rerun']
    # a form without a case is kept as a draft that waits for nobody and holds no rows
    d = coverage_cases.get('CASE_P009_2026-01-02')
    assert d['status'] == 'draft' and coverage_forms.pdf('CASE_P009_2026-01-02') == PDF + b'9'
    assert len(coverage_cases.cases()) == 2 and not daily_inputs.unverified_coverage_rows()
    # runs and flags
    r = store.query('SELECT * FROM pipeline_runs ORDER BY run_id').to_dict('records')
    assert [r[0][k] for k in ('days_checked', 'flags_found', 'flags_opened', 'flags_resolved', 'flags_need_review', 'checks_rerun')] \
        == [1, 3, 2, 1, 1, 'intake, scd']
    assert pd.isna(r[1]['flags_synced_at']) and flags.last_sync()['run_id'] == 'R1'
    f = flags.by_key()
    assert (f['P001|2026-01-01|sex_changed']['times_reopened'], f['P001|2026-01-01|sex_changed']['needs_review_at']) == (2, t(5))
    assert f['P002|2026-01-01|sex_changed']['times_reopened'] == 0
    # nothing is copied twice, and the old tables are untouched
    new = ['archived_days', 'coverage_cases', 'pipeline_runs', 'flags', 'app_settings']
    after = contents(new)
    dbmod.forget_schemas()
    store.connect().close()
    assert contents(new) == after and contents(OLD) == before


def test_a_merge_that_does_not_add_up_changes_nothing(monkeypatch):
    old_database()
    before = contents(['coverage_cases', *OLD])
    monkeypatch.setattr(storage_merge, '_check', lambda ok, what: (_ for _ in ()).throw(RuntimeError(what)) if 'form' in what else None)
    with pytest.raises(RuntimeError, match='a stored form differs'):
        store.connect()
    assert contents(['coverage_cases', *OLD]) == before
    monkeypatch.undo()


def test_a_new_database_has_no_old_tables():
    with store.connect() as con:
        assert not [n for n in OLD if con.has_table(n)]


def test_a_draft_becomes_a_case_when_its_change_is_sent():
    old_database()
    change = {**CHANGE, 'patient_id': 'P009'}
    cid = coverage_cases.submit(change, None, REC)
    c = coverage_cases.get(cid)
    assert cid == 'CASE_P009_2026-01-02' and c['status'] == 'awaiting_verification' and c['submitted_by'] == 'reception'
    assert coverage_forms.pdf(cid) == PDF + b'9'


def day(sex='M', date='2026-01-01', pid='P001'):
    return HEADER + f'{pid},1950-01-01,{sex},South,Medicare,F001,Emergency,{date}\n'


def test_editing_and_archiving_a_day_keep_separate_copies():
    name = store.save_day(day(), '2026-01-01', 'test')
    store.save_day(day(date='2026-01-02'), '2026-01-02', 'test')
    daily_inputs.write_day(name, day('F'), 'test edit')
    assert store.archived().empty and list(store.versions()['reason']) == ['edited']
    archive_id = store.archive_day(name, 'not needed')
    assert list(store.archived()['archive_id']) == [archive_id] and len(store.versions()) == 1
    version = store.query("SELECT archive_id FROM archived_days WHERE kind = 'edited'")['archive_id'][0]
    with pytest.raises(ValueError, match='no archived day'):
        store.restore_day(version)                       # an edited version isn't a day to restore
    assert store.restore_day(archive_id, replace=True) == name and store.archived().empty
    assert store.day_text(name).splitlines()[1].split(',')[2] == 'F'


def test_a_patient_id_is_not_given_out_again_after_its_day_is_gone():
    name = store.save_day(day(pid='P020'), '2026-01-01', 'test')
    store.archive_day(name, 'test')
    with store.connect() as con:
        con.execute('DELETE FROM archived_days')
    assert store.next_patient_id() == 'P021'


def test_a_case_sent_back_twice_keeps_the_count_and_the_newest_step():
    cid = coverage_cases.submit(CHANGE, coverage_forms.check(CHANGE, 'a.pdf', PDF + b'a'), REC)
    with pytest.raises(ValueError, match='someone else'):
        coverage_cases.decide(cid, REC, 'Verified')
    coverage_cases.decide(cid, VER, 'Correction needed', REASON, 'first', coverage_forms.check(CHANGE, 'copy.pdf', PDF + b'copy'))
    assert coverage_forms.pdf(cid) == PDF + b'copy'
    with pytest.raises(ValueError, match='already attached'):
        coverage_forms.check(CHANGE, 'a.pdf', PDF + b'a')         # the same file that was sent back
    coverage_cases.resubmit(cid, REC, 'signed it', coverage_forms.check(CHANGE, 'b.pdf', PDF + b'b'))
    coverage_cases.decide(cid, VER, 'Unable to verify', REASON, 'second')
    coverage_cases.resubmit(cid, REC, 'called them')
    coverage_cases.decide(cid, VER, 'Verified')
    coverage_cases.verified_and_rerun(cid, VER, 'GREEN')
    c = coverage_cases.get(cid)
    assert c['times_sent_back'] == 2 and c['sent_back_notes'] == 'second' and c['resubmitted_note'] == 'called them'
    assert (c['submitted_by'], c['verified_by'], c['status']) == ('reception', 'verifier', 'verified')
    assert coverage_forms.pdf(cid) == PDF + b'b' and len(coverage_forms.all_forms()) == 1
    log = coverage_cases.log(cid)
    assert list(log['event']) == ['submitted', 'unable to verify', 'resubmitted', 'verified', 'pipeline rerun']
    assert 'sent back 2 times' in log['detail'][1]
