# The core schema rules (db/*.sql, engineering/core_rules.py) on both backends.
# DuckDB runs against a temporary file. Postgres runs against TEST_DATABASE_URL (default
# postgresql://localhost:5432/de_project_test), whose core schema is dropped and recreated for every test;
# those tests are skipped if that database can't be reached.
# Usage:  uv run pytest 2_PROJECT/tests/test_core_schema.py   (from the repo root)
from datetime import date, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engineering'))
import db as dbmod
import core_rules as cr
from db_init import init

D1, D2, D3 = date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)
HEADER = 'patient_id,admission_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
PEOPLE = {
    'P001': ('1958-04-02', 'F', 'South', 'Medicare'),
    'P002': ('1971-09-10', 'M', 'Northeast', 'Medicaid'),
    'P004': ('1949-03-22', 'M', 'Midwest', 'Medicare'),
    'P010': ('1990-01-01', 'F', 'West', 'Commercial'),
}


def _postgres_url():
    try:
        import psycopg
        url = dbmod.settings()['TEST_DATABASE_URL']
        psycopg.connect(url, connect_timeout=2).close()
        return url
    except Exception:
        return None


@pytest.fixture(params=['duckdb', 'postgres'])
def db(request, tmp_path):
    if request.param == 'postgres':
        url = _postgres_url()
        if not url:
            pytest.skip('Postgres test database not reachable')
        conn = dbmod.connect('postgres', url=url)
    else:
        conn = dbmod.connect('duckdb', duckdb_path=tmp_path / 'warehouse_test.duckdb')
    init(conn, reset=True)
    for fid, name in [('F001', 'North'), ('F002', 'Central'), ('F003', 'South')]:
        cr.add_facility(conn, fid, name, 'RUN_D1', role='admin')
    yield conn
    conn.close()


def row(pid, fac='F001', adm='Emergency', on=D1, admission_id='', **change):
    birth, sex, region, coverage = PEOPLE[pid]
    v = dict(birth_date=birth, sex=sex, region=region, coverage_type=coverage, facility_id=fac, admission_type=adm)
    v.update(change)
    return (f"{pid},{admission_id},{v['birth_date']},{v['sex']},{v['region']},{v['coverage_type']},"
            f"{v['facility_id']},{v['admission_type']},{on}\n")


def upload(db, *rows, name='day1_patients.csv', actor='rec', role='receptionist'):
    return cr.ingest_day(db, HEADER + ''.join(rows), name, actor, role)


def reviews(db):
    return [(r[0], r[1], r[2]) for r in db.rows(
        'SELECT patient_id, kind, stage FROM core.review_items ORDER BY review_id')]


def admissions(db):
    return [tuple(str(x) if isinstance(x, date) else x for x in r) for r in db.rows(
        'SELECT admission_id, patient_id, facility_id, admit_date, discharge_date, length_of_stay '
        'FROM core.admissions ORDER BY admission_id')]


def census(db):
    return dict(db.rows('SELECT facility_id, patients_now FROM core.facility_census'))


# 1. facility not in facilities -> error in the daily csv; the rest of the file still loads
def test_unknown_facility_is_an_error_and_the_rest_loads(db):
    res = upload(db, row('P001'), row('P010', fac='F009'))
    assert reviews(db) == [('P010', 'unknown_facility', 'row_check')]
    assert res.status == 'has_errors' and res.counts == {'loaded': 1, 'held': 1}
    assert db.one('SELECT count(*) FROM core.patients') == 1          # P010 not added
    assert db.one("SELECT count(*) FROM core.pending_discharges") == 0


# 2. new patient in the daily csv -> added to patients, admission opened
def test_new_patient_is_added_and_admitted(db):
    res = upload(db, row('P010', fac='F002'))
    assert res.admitted == ['A001'] and res.status == 'applied'
    assert db.rows("SELECT patient_id, sex, region, source_run_id FROM core.patients") == [('P010', 'F', 'West', 'RUN_D1')]
    assert admissions(db) == [('A001', 'P010', 'F002', '2026-11-01', None, None)]
    assert census(db) == {'F001': 0, 'F002': 1, 'F003': 0}
    assert db.rows('SELECT event FROM core.admission_events') == [('admitted',)]


# 3. P004 in F001 on day 1, F002 on day 2 -> subtract from F001, add to F002
def test_transfer_closes_old_admission_and_moves_census(db):
    upload(db, row('P004', fac='F001'), row('P001', fac='F001'))
    assert census(db) == {'F001': 2, 'F002': 0, 'F003': 0}
    res = upload(db, row('P004', fac='F002', on=D2, admission_id='A001'), row('P001', on=D2, admission_id='A002'),
                 name='day2_patients.csv')
    assert res.transferred == [('A001', 'A003')] and res.status == 'applied'
    assert admissions(db) == [('A001', 'P004', 'F001', '2026-11-01', '2026-11-01', 0),
                              ('A002', 'P001', 'F001', '2026-11-01', None, None),
                              ('A003', 'P004', 'F002', '2026-11-02', None, None)]
    assert census(db) == {'F001': 1, 'F002': 1, 'F003': 0}
    daily = {(str(d)[:10], f): n for d, f, n in db.rows(
        'SELECT extract_date, facility_id, patients FROM core.facility_daily_census')}
    assert daily[('2026-11-01', 'F001')] == 2 and daily[('2026-11-01', 'F002')] == 0
    assert daily[('2026-11-02', 'F001')] == 1 and daily[('2026-11-02', 'F002')] == 1
    assert db.rows("SELECT admission_id, event FROM core.admission_events WHERE patient_id = 'P004' "
                   "ORDER BY logged_at, event DESC") == [('A001', 'admitted'), ('A001', 'transferred_out'),
                                                         ('A003', 'transferred_in')]


# 4. same day, same info -> nothing changes
def test_same_file_twice_changes_nothing(db):
    upload(db, row('P001'), row('P004'))
    again = upload(db, row('P001'), row('P004'))
    assert again.status == 'no_change'
    assert db.one('SELECT count(*) FROM core.daily_rows') == 2 and len(admissions(db)) == 2 and reviews(db) == []


# 5. same day, different info: 1 field -> entry error, 2+ -> human review; the stored row is kept
def test_same_day_with_different_info(db):
    upload(db, row('P001'), row('P004'))
    res = upload(db, row('P001', region='North'), row('P004', sex='F', region='West'), name='day1_patients.csv',
                 actor='admin1', role='admin')
    assert res.counts == {'held': 2}
    assert sorted(reviews(db)) == [('P001', 'entry_error', 'same_day'), ('P004', 'human_review', 'same_day')]
    assert db.rows("SELECT fields_differ, stored_values, incoming_values FROM core.review_items "
                   "WHERE patient_id = 'P001'") == [('region', 'region=South', 'region=North')]
    assert db.one("SELECT region FROM core.daily_rows WHERE patient_id = 'P001'") == 'South'


# 6. receptionist adds day 1, admin adds day 1 with one more patient -> only that patient is new
def test_admin_reupload_with_one_extra_patient(db):
    upload(db, row('P001'), row('P004'))
    res = upload(db, row('P001'), row('P004'), row('P002', fac='F003'), actor='admin1', role='admin')
    assert res.counts == {'unchanged': 2, 'loaded': 1} and res.admitted == ['A003']
    assert len(admissions(db)) == 3 and reviews(db) == []
    assert census(db) == {'F001': 2, 'F002': 0, 'F003': 1}


# 3 (in one file): duplicates of the same patient
def test_duplicates_in_one_file(db):
    res = upload(db, row('P001'), row('P001'),                                   # identical: keep one
                 row('P004'), row('P004', region='West'),                         # 1 field: entry error
                 row('P002'), row('P002', sex='F', adm='Elective'))               # 2 fields: human review
    assert res.counts == {'loaded': 1, 'duplicate_copy': 1, 'held': 4}
    assert sorted(reviews(db)) == [('P002', 'human_review', 'in_file'), ('P004', 'entry_error', 'in_file')]
    assert [a[1] for a in admissions(db)] == ['P001']


# 7. patient missing from the next day -> pop-up; yes = discharged on the last day seen
def test_missing_patient_confirm_discharge(db):
    upload(db, row('P001'), row('P004'))
    upload(db, row('P001', on=D2, admission_id='A001'), name='day2_patients.csv')
    pending = cr.pending_discharges(db)
    assert list(pending['admission_id']) == ['A002'] and str(pending['last_seen'][0])[:10] == '2026-11-01'
    assert cr.confirm_discharge(db, 'A002', actor='rec') == D1
    assert admissions(db)[1] == ('A002', 'P004', 'F001', '2026-11-01', '2026-11-01', 0)
    assert cr.pending_discharges(db).empty
    prefill = db.df('SELECT * FROM core.daily_prefill')
    assert list(prefill['patient_id']) == ['P001'] and list(prefill['admission_id']) == ['A001']
    assert str(prefill['extract_date'][0])[:10] == '2026-11-03'
    assert census(db) == {'F001': 1, 'F002': 0, 'F003': 0}


# 7. ... no = stays admitted and is logged as missing from the day
def test_missing_patient_decline_discharge(db):
    upload(db, row('P001'), row('P004'))
    upload(db, row('P001', on=D2), name='day2_patients.csv')
    cr.decline_discharge(db, 'A002', actor='rec')
    assert reviews(db) == [('P004', 'missing_from_day', 'discharge')]
    assert cr.pending_discharges(db).empty                    # not asked again for that day
    assert admissions(db)[1][4] is None                       # still open
    assert set(db.df('SELECT patient_id FROM core.daily_prefill')['patient_id']) == {'P001', 'P004'}
    # back on day 3: same admission continues
    upload(db, row('P001', on=D3), row('P004', on=D3), name='day3_patients.csv')
    assert len(admissions(db)) == 2


# identity details differ from the patients table on a later day: reviewed, never overwritten automatically
def test_identity_change_is_reviewed_and_can_be_accepted(db):
    upload(db, row('P004'))
    res = upload(db, row('P004', on=D2, coverage_type='Medicaid'), name='day2_patients.csv')
    assert res.counts == {'loaded': 1}
    assert reviews(db) == [('P004', 'entry_error', 'identity')]
    assert db.one("SELECT coverage_type FROM core.patients") == 'Medicare'
    review_id = db.one('SELECT review_id FROM core.review_items')
    cr.resolve_review(db, review_id, accept=True, actor='admin1')
    assert db.one("SELECT coverage_type FROM core.patients") == 'Medicaid'
    assert db.one('SELECT status FROM core.review_items') == 'accepted'


def test_new_patient_on_a_past_day_needs_review(db):
    upload(db, row('P001', on=D2), name='day2_patients.csv')
    upload(db, row('P004', on=D1), name='day1_patients.csv')
    assert reviews(db) == [('P004', 'human_review', 'past_day')]
    assert len(admissions(db)) == 1


def test_bad_rows_are_reviewed(db):
    upload(db, row('P001', sex='X'), row('P004', birth_date='1949-02-30'), row('P002'))
    assert [(p, k) for p, k, _ in reviews(db)] == [('P001', 'invalid_row'), ('P004', 'invalid_row')]
    assert len(admissions(db)) == 1


def test_wrong_prefilled_admission_id_is_flagged(db):
    upload(db, row('P001'), row('P004'))
    upload(db, row('P001', on=D2, admission_id='A002'), row('P004', on=D2, admission_id='A002'),
           name='day2_patients.csv')
    assert reviews(db) == [('P001', 'entry_error', 'admission_id')]
    assert db.one("SELECT admission_id FROM core.daily_rows WHERE patient_id = 'P001' AND extract_date = ?",
                  (D2,)) == 'A001'


# 8. constraints: one open admission, no overlapping stays
def test_second_open_admission_is_rejected(db):
    upload(db, row('P001'))
    with pytest.raises(Exception):
        with db.transaction():
            db.execute("INSERT INTO core.admissions VALUES ('A099', 'P001', 'F002', ?, NULL, 'Urgent', NULL, 'X')",
                       (D2,))
            cr.check_invariants(db)
    assert len(admissions(db)) == 1


def test_length_of_stay_must_match_dates(db):
    upload(db, row('P001'))
    with pytest.raises(Exception):
        db.execute("UPDATE core.admissions SET discharge_date = ?, length_of_stay = 5", (D2,))


# 9. facilities: admin only, and a facility in use can't be removed
def test_facility_rules(db):
    upload(db, row('P001'))
    with pytest.raises(PermissionError):
        cr.add_facility(db, 'F004', 'East', 'RUN_D2', role='receptionist')
    cr.add_facility(db, 'F004', 'East', 'RUN_D2', role='admin')
    cr.rename_facility(db, 'F004', 'East Wing', role='admin')
    cr.remove_facility(db, 'F004', role='admin')                     # unused: fine
    with pytest.raises(Exception):
        cr.remove_facility(db, 'F001', role='admin')                 # used by A001
    assert db.one("SELECT count(*) FROM core.facilities WHERE facility_id = 'F001'") == 1
