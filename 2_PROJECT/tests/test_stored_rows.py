# Where the stored rows are kept (engineering/stored_rows.py) and the master patient table (engineering/patient_master.py).
# The rule every test checks: stored_rows, made from core.daily_rows and held_rows, always equals the rows in the stored
# days' own texts. So whatever happens to a day, no row is lost, doubled or altered.
# Usage:  uv run pytest 2_PROJECT/tests/test_stored_rows.py   (from the repo root)
from datetime import date
import json

import pytest

from test_core_wiring import ADMIN, HEADER, P1, P4, D1, D2, facilities, run
import approvals, auth, core_sync, coverage_cases, daily_inputs, flags, store
import core_rules, db as dbmod, db_init, stored_rows

D3 = '2026-11-03'
REC = {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'}
VER = {'username': 'ver', 'name': 'Ver', 'role': 'verifier'}


@pytest.fixture(autouse=True)
def temp_db(app_db, monkeypatch):   # on DuckDB and on Postgres (tests/conftest.py)
    monkeypatch.setattr(core_sync, '_actor', lambda: ('rec', 'receptionist'))
    monkeypatch.setattr(auth, 'user', lambda: ADMIN)


def day(d, *rows, **kw):
    return daily_inputs.save_day(HEADER + ''.join(r.format(d=d) for r in rows), d, 'test', **kw)


def rows(sql, params=()):
    with store.connect() as con:
        return con.rows(sql, params)


def same():
    """stored_rows equals the days' texts, column by column."""
    with store.connect() as con:
        assert con.columns('stored_rows') == ['file_name', 'day_number', 'batch_date', 'row_num', *stored_rows.ROW_COLUMNS]
        new, old = stored_rows.every_row(con), stored_rows.from_texts(con)
        assert not con.rows('SELECT 1 FROM stored_rows r JOIN day_files f ON f.file_name = r.file_name '
                            'WHERE r.day_number <> f.day_number OR r.batch_date <> f.batch_date')
        assert not con.has_table('daily_patients') or stored_rows.every_row(con, 'daily_patients') == old
    assert new == old
    return len(new)


def held():
    return rows('SELECT patient_id, status, reason FROM held_rows ORDER BY file_name, row_num')


def accepted():
    return [r[0] for r in rows('SELECT patient_id FROM core.daily_rows ORDER BY extract_date, patient_id')]


def test_a_saved_day_waits_and_a_released_run_accepts_it():
    facilities()
    day(D1, P1, P4)
    assert [h[1] for h in held()] == ['unchecked', 'unchecked'] and accepted() == [] and same() == 2
    run('R1', 'RED')
    assert len(held()) == 2 and same() == 2
    run('R12')
    assert held() == [] and accepted() == ['P001', 'P004'] and same() == 2


def test_rows_the_run_or_the_core_hold_stay_with_the_reason_and_the_time():
    facilities()
    day(D1, P1, P4, P1.replace('P001', 'P002').replace('F001', 'F099'))
    run('R1', 'YELLOW', held=[(D1, 'P004')])
    assert accepted() == ['P001'] and same() == 3
    (p4, p4_state, p4_why), (p2, p2_state, p2_why) = held()
    assert (p4, p4_state, p2, p2_state, p2_why) == ('P004', 'held', 'P002', 'held', 'unknown_facility') and p4_why
    since = rows('SELECT patient_id, held_since FROM held_rows ORDER BY 1')
    run('R12', 'YELLOW', held=[(D1, 'P004')])
    assert rows('SELECT patient_id, held_since FROM held_rows ORDER BY 1') == since      # still the same wait


def test_values_that_cannot_be_typed_are_kept_as_entered():
    facilities()
    day(D1, P1, 'P004,not a date,?,Mars,None,F001,Walk-in,{d}\n', ',,,,,F001,,{d}\n')
    run('R1', 'YELLOW', held=[(D1, 'P004'), (D1, '')])
    assert same() == 3 and accepted() == ['P001']
    assert rows("SELECT birth_date, region FROM held_rows WHERE patient_id = 'P004'") == [('not a date', 'Mars')]


def test_editing_an_accepted_day_shows_the_edit_until_and_after_the_next_run():
    facilities()
    name = day(D1, P1, P4)
    run('R1')
    daily_inputs.write_day(name, HEADER + P1.format(d=D1).replace('South', 'West'), 'edit')      # P004 taken out
    assert same() == 1 and accepted() == ['P001', 'P004']         # the core keeps what it accepted until a run
    run('R12', 'RED')
    assert same() == 1 and accepted() == ['P001', 'P004']
    run('R123')
    assert same() == 1 and accepted() == ['P001'] and held() == []


def test_archive_restore_replace_and_renumber_keep_every_row():
    facilities()
    name = day(D2, P1, P4)
    run('R1')
    archive = daily_inputs.archive_day(name, 'test')
    assert same() == 0
    daily_inputs.restore_day(archive)
    assert same() == 2
    run('R12')
    day(D1, P1, renumber=True)                                     # before day 1: the accepted day is renamed
    assert same() == 3 and accepted() == ['P001', 'P004']
    assert rows('SELECT DISTINCT file_name FROM stored_rows ORDER BY 1') == [('day1_patients.csv',), ('day2_patients.csv',)]
    run('R123')
    day(D2, P4, replace=True)
    assert same() == 2
    run('R1234')
    assert same() == 2 and held() == []


def test_a_rebuild_that_would_lose_a_row_changes_nothing(monkeypatch):
    facilities()
    day(D1, P1, P4)
    record = run('R1')
    before = rows('SELECT * FROM core.daily_rows ORDER BY patient_id'), rows('SELECT * FROM core.patient_master ORDER BY 1')
    fill = stored_rows.return_all

    def lossy(con):
        fill(con)
        con.execute("DELETE FROM held_rows WHERE patient_id = 'P004'")
    monkeypatch.setattr(stored_rows, 'return_all', lossy)
    with core_sync.session() as c, pytest.raises(RuntimeError, match='every stored row'):
        db_init.rebuild(c, record, 'test')
    assert before == (rows('SELECT * FROM core.daily_rows ORDER BY patient_id'),
                      rows('SELECT * FROM core.patient_master ORDER BY 1')) and same() == 2


def test_resetting_the_core_keeps_every_row():
    facilities()
    day(D1, P1, P4)
    run('R1')
    with core_sync.session() as c:
        db_init.init(c, reset=True)
    assert accepted() == [] and same() == 2 and {h[1] for h in held()} == {'unchecked'}


def test_an_accepted_review_moves_the_row_out_of_held():
    facilities()
    day(D1, P1, P4, P4.replace('Midwest', 'West'))
    run('R1')
    assert accepted() == ['P001'] and [h[2] for h in held()] == ['entry_error (in_file)'] * 2 and same() == 3
    review, upload = rows("SELECT review_id, upload_id FROM core.review_items WHERE status = 'open'")[0]
    assert core_sync.held_copies(upload, 'P004')['row_num'].tolist() == [2, 3]
    core_sync.resolve(review, True, use_row=3)
    assert accepted() == ['P001', 'P004'] and len(held()) == 1 and same() == 3
    assert rows("SELECT region, in_hospital FROM core.patient_master WHERE patient_id = 'P004'") == [('West', True)]
    run('R12')                                                    # the decision survives, and so do the rows
    assert accepted() == ['P001', 'P004'] and same() == 3


def test_values_a_reviewer_kept_do_not_replace_what_was_entered():
    facilities()
    name = day(D1, P1)
    run('R1')
    changed = HEADER + P1.format(d=D1).replace('South', 'West')
    with core_sync.session() as c:
        core_rules.ingest_day(c, changed, name, 'admin1', 'admin')
    review = rows("SELECT review_id FROM core.review_items WHERE status = 'open'")[0][0]
    core_sync.resolve(review, False)
    daily_inputs.write_day(name, changed, 'edit')
    run('R12')
    assert rows('SELECT region FROM core.daily_rows') == [('South',)]          # what the reviewer kept
    assert rows('SELECT region FROM stored_rows') == [('West',)] and same() == 1   # what is stored


def test_a_failed_save_leaves_the_day_as_it_was(monkeypatch):
    if dbmod.backend() == 'duckdb':
        pytest.skip('saving is one transaction on Postgres only')
    name = day(D1, P1)
    monkeypatch.setattr(stored_rows, 'hold_day', lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        daily_inputs.write_day(name, HEADER + P4.format(d=D1), 'edit')
    assert same() == 1 and rows('SELECT patient_id FROM stored_rows') == [('P001',)]


# ---- patient_master ------------------------------------------------------------------------------------------
def master(pid):
    with store.connect() as con:
        return con.df('SELECT * FROM core.patient_master WHERE patient_id = ?', [pid]).iloc[0].to_dict()


def on(value):
    return str(value)[:10]


def test_patient_master_sums_up_the_stays_and_the_coverage():
    facilities()
    day(D1, P1, P4)
    day(D2, P1.replace('Medicare', 'Medicaid'))
    day(D3, P1.replace('Medicare', 'Medicaid').replace('F001', 'F002'), P4)
    run('R1')
    p1, p4 = master('P001'), master('P004')
    assert (p1['total_admissions'], p1['current_facility_id'], p1['in_hospital'], p1['total_days_in_hospital']) == (2, 'F002', True, 1)
    assert json.loads(p1['coverage_history']) == [{'coverage_type': 'Medicare', 'from': D1, 'to': D1},
                                                  {'coverage_type': 'Medicaid', 'from': D2, 'to': D3}]
    assert (on(p1['first_admit_date']), on(p1['last_admit_date']), on(p1['last_discharge_date']), on(p1['last_seen_on'])) == \
        (D1, D3, D2, D3)
    assert (p4['total_admissions'], on(p4['last_discharge_date']), p4['current_admission_id']) == (2, D1, 'A004')
    assert p1['coverage_type'] == 'Medicare' and on(p1['coverage_since']) == D1      # the change isn't verified yet
    core_sync.coverage_verified('P001', 'Medicaid')
    p1 = master('P001')
    assert p1['coverage_type'] == 'Medicaid' and on(p1['coverage_since']) == D2


def test_patient_master_follows_discharges_cases_and_flags():
    facilities()
    day(D1, P1, P4)
    day(D2, P1)
    run('R1')
    assert master('P004')['in_hospital']
    core_sync.answer_discharge(master('P004')['current_admission_id'], True)
    p4 = master('P004')
    assert not p4['in_hospital'] and p4['current_facility_id'] is None and on(p4['last_discharge_date']) == D1
    case = coverage_cases.submit({'patient_id': 'P001', 'old_value': 'Medicare', 'new_value': 'Medicaid', 'changed_on': D3}, None, REC)
    assert master('P001')['last_coverage_case'] == 'awaiting_verification'
    coverage_cases.decide(case, VER, 'Correction needed', coverage_cases.REASONS[0])
    assert master('P001')['last_coverage_case'] == 'returned'
    with store.connect() as con:
        con.execute("INSERT INTO flags (flag_id, patient_id, status) VALUES ('X1', 'P001', 'needs_review')")
        store.patient_master.work(con)
    assert master('P001')['open_flags'] == 1
    flags.resolve_manually('X1', 'checked', 'Admin')
    assert master('P001')['open_flags'] == 0


def test_updated_at_moves_only_for_a_patient_who_changed():
    facilities()
    day(D1, P1, P4)
    run('R1')
    first = {p: master(p)['updated_at'] for p in ('P001', 'P004')}
    name = daily_inputs.files_by_date()[D1][0]
    daily_inputs.write_day(name, HEADER + P1.format(d=D1) + P4.format(d=D1).replace('Midwest', 'West'), 'edit')
    run('R12')
    assert master('P001')['updated_at'] == first['P001'] and master('P004')['updated_at'] > first['P004']


# ---- a database from before these tables ----------------------------------------------------------------------
def make_old():
    """Undo the new storage: the tables as they were, with daily_patients the only copy of the rows."""
    with store.connect() as con:
        con.execute('CREATE TABLE daily_patients AS SELECT * FROM stored_rows')
        con.execute('DROP VIEW stored_rows')
        con.execute('DROP TABLE held_rows')
        facts = {t: con.rows(f'SELECT * FROM core.{t}') for t in ('facilities', 'review_decisions', 'discharge_answers')}
        con.execute('DROP SCHEMA core CASCADE')
        old = dbmod.schema_file(con.backend).read_text().split('-- The master patient table')[0]
        con.raw.execute(old + '''
            CREATE TABLE core.patients (patient_id VARCHAR PRIMARY KEY, region TEXT);
            CREATE TABLE core.daily_rows (patient_id VARCHAR REFERENCES core.patients (patient_id), extract_date DATE);
            CREATE TABLE core.review_decisions (signature VARCHAR PRIMARY KEY, decision VARCHAR, chosen_values VARCHAR,
                decided_by VARCHAR, decided_at TIMESTAMP);
            CREATE TABLE core.discharge_answers (patient_id VARCHAR, missing_on DATE, answer VARCHAR, answered_by VARCHAR,
                answered_at TIMESTAMP);
            INSERT INTO core.patients VALUES ('P001', 'South');''')
        for t, found in facts.items():
            con.executemany(f"INSERT INTO core.{t} VALUES ({', '.join('?' * len(found[0]))})" if found else '', found)
    dbmod.forget_schemas()


def test_an_older_database_is_brought_up_to_date_once():
    facilities()
    day(D1, P1, P4)
    day(D2, P1)
    run('R1', 'YELLOW', held=[(D1, 'P004')])
    day(D3, P1)                                                   # saved after the run: not checked
    make_old()
    assert same() == 4 and accepted() == ['P001', 'P001']
    assert held() == [('P004', 'held', held()[0][2]), ('P001', 'unchecked', stored_rows.NOT_CHECKED)]
    assert master('P001')['total_admissions'] == 1
    if dbmod.backend() == 'postgres':
        assert rows('SELECT * FROM core.patients') == [('P001', 'South')]        # kept until it is dropped on purpose
    at = rows('SELECT uploaded_at FROM core.day_uploads ORDER BY 1')
    dbmod.forget_schemas()
    assert same() == 4 and rows('SELECT uploaded_at FROM core.day_uploads ORDER BY 1') == at     # not done again


def test_an_upgrade_that_fails_changes_nothing(monkeypatch):
    facilities()
    day(D1, P1)
    run('R1')
    make_old()
    with monkeypatch.context() as m:
        m.setattr(stored_rows, 'after_rebuild', lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            store.connect()
    con = dbmod.connect('postgres') if dbmod.backend() == 'postgres' else dbmod.connect('duckdb', duckdb_path=daily_inputs.DB_PATH)
    assert not con.has_table('held_rows') and con.has_table('patients', schema='core')
    con.close()
    assert same() == 1 and accepted() == ['P001']                 # and the next connection tries again
