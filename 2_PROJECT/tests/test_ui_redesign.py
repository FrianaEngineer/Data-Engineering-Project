# The logic behind the redesigned screens: role permissions, the before/after diff that shows an
# edited row once, Home tasks, one-click duplicate fixes, and whether a coverage form was filled in or uploaded.
# Runs on a temporary DuckDB and on the Postgres test database (tests/conftest.py), never the project's own.
# Usage:  uv run pytest 2_PROJECT/tests/test_ui_redesign.py   (from the repo root)
from pathlib import Path
import sys

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import store, daily_inputs, approvals, tasks, coverage_forms, auth
from store import DAY_COLUMNS

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
PDF = b'%PDF-1.4\n%test\n'


@pytest.fixture(autouse=True)
def temp_db(app_db):     # every test runs on DuckDB and on Postgres (tests/conftest.py)
    pass


def rows(*values):
    return pd.DataFrame([dict(zip(DAY_COLUMNS, v)) for v in values], columns=DAY_COLUMNS)


P1 = ('P001', '1950-01-01', 'M', 'South', 'Medicare', 'F001', 'Emergency', '2026-01-02')
P2 = ('P002', '1960-01-01', 'F', 'West', 'Medicaid', 'F002', 'Elective', '2026-01-02')


def stored(p, city=''):    # as approvals compares it: city sits after region
    return p[:4] + (city,) + p[4:]


# ---------------------------------------------------------------- roles
def test_only_the_verifier_records_coverage_decisions():
    assert 'cases.verify' not in auth.ROLES['admin'][1] and 'forms.verify' not in auth.ROLES['admin'][1]
    assert 'cases.verify' in auth.ROLES['verifier'][1]
    assert all('cases.verify' not in perms for role, (_, perms) in auth.ROLES.items() if role != 'verifier')


def test_receptionist_keeps_gates_and_sees_what_changed_on_a_day():
    perms = auth.ROLES['receptionist'][1]
    assert {'page.gates', 'changes.view', 'daily.view', 'page.home'} <= perms
    assert 'changes.view' in auth.ROLES['admin'][1]


def test_every_role_permission_is_defined():
    for _, perms in auth.ROLES.values():
        assert perms <= set(auth.PERMISSIONS)


# ---------------------------------------------------------------- diff
def test_an_edited_row_shows_once_with_only_the_changed_value():
    before, after = [stored(P1), stored(P2)], [stored(P1[:3] + ('North',) + P1[4:]), stored(P2)]
    diff = approvals.field_diff(approvals.row_changes(before, after))
    assert diff == [{'change': 'edited', 'patient_id': 'P001', 'field': 'region', 'old': 'South', 'new': 'North'}]
    diff = approvals.field_diff(approvals.row_changes([stored(P1)], [stored(P1, 'Atlanta')]))
    assert [(d['field'], d['new']) for d in diff] == [('city', 'Atlanta')]


def test_a_deleted_row_and_a_new_row_show_once_each():
    p3 = ('P003',) + P2[1:]
    diff = approvals.field_diff(approvals.row_changes([stored(P1), stored(P2)], [stored(P1), stored(p3)]))
    assert [(d['change'], d['patient_id']) for d in diff] == [('deleted', 'P002'), ('added', 'P003')]
    assert diff[0]['field'] == 'whole row' and 'West' in diff[0]['old']


def test_no_change_no_diff():
    assert approvals.field_diff(approvals.row_changes([stored(P1), stored(P2)], [stored(P2), stored(P1)])) == []
    assert approvals.field_diff(None) == []


def test_edit_preview_compares_with_the_stored_day():
    name = daily_inputs.save_day(HEADER + ','.join(P1) + '\n' + ','.join(P2) + '\n', '2026-01-02', 'test')
    edited = HEADER + ','.join(P1[:4] + ('Medicaid',) + P1[5:]) + '\n'
    diff = approvals.field_diff(approvals.edit_preview(name, edited))
    assert {(d['change'], d['patient_id'], d['field']) for d in diff} == {('edited', 'P001', 'coverage_type'),
                                                                          ('deleted', 'P002', 'whole row')}
    assert approvals.edit_preview('day99_patients.csv', edited) is None


# ---------------------------------------------------------------- duplicate fixes
def test_duplicate_that_differs_in_one_column_offers_keep_each_or_new_id():
    df = rows(P1, P1[:3] + ('West',) + P1[4:], P2)
    opts = tasks.duplicate_options(df, 'P001', 'P010')
    assert [label for label, _, _ in opts] == ['Keep the South row', 'Keep the West row', 'They\'re different people: new ID']
    kept = opts[1][1]
    assert list(kept['patient_id']) == ['P001', 'P002'] and kept.iloc[0]['region'] == 'West'
    renamed = opts[2][1]
    assert list(renamed['patient_id']) == ['P001', 'P010', 'P002']


def test_identical_duplicates_are_merged():
    opts = tasks.duplicate_options(rows(P1, P1, P2), 'P001', 'P010')
    assert len(opts) == 1 and list(opts[0][1]['patient_id']) == ['P001', 'P002']
    assert tasks.duplicate_options(rows(P1, P2), 'P001', 'P010') == []


# ---------------------------------------------------------------- home tasks
def frames(cases=(), reqs=(), flagged=()):
    return (pd.DataFrame(list(flagged), columns=['status', 'patient_id', 'rule']),
            pd.DataFrame(list(reqs), columns=['request_id', 'requested_by', 'requested_name', 'status']),
            pd.DataFrame(list(cases), columns=['case_id', 'status', 'submitted_by']))


def home(role, found=(), status='GREEN', days=('2026-11-15',), decidable=(), **kw):
    fl, rq, cs = frames(**kw)
    return tasks.home_tasks({'username': role, 'role': role}, lambda p: p in auth.ROLES[role][1], status, list(found),
                            fl, rq, list(decidable), cs, list(days), '2026-11-15')


def test_admin_tasks_most_urgent_first():
    found = [{'rule': 'duplicate_patient_id', 'file': 'day7.csv', 'patient_id': 'P014', 'date': '2026-11-07'},
             {'rule': 're-added', 'file': 'day6.csv', 'patient_id': 'P005', 'date': '2026-11-06'}]
    out = home('admin', found, status='RED', decidable=['CR_1'],
               reqs=[('CR_1', 'reception', 'Demo Receptionist', 'pending')],
               flagged=[('needs_review', 'P009', 'age')])
    assert [(t['kind'], t['label'], t['target']) for t in out] == [
        ('fix', 'Blocking gold', 'issues'), ('wait', 'Waiting for you', 'approvals'),
        ('wait', 'Waiting for you', 'issues'), ('info', 'Needs a check', 'flags')]
    assert out[0]['title'] == 'Duplicate patient P014 on 2026-11-07' and out[1]['pick'] == 'CR_1'


def test_receptionist_tasks():
    out = home('receptionist', days=['2026-11-14'], cases=[('CASE_1', 'returned', 'receptionist'),
                                                           ('CASE_2', 'returned', 'someone else')],
               reqs=[('CR_2', 'receptionist', 'Demo Receptionist', 'pending')])
    assert [(t['kind'], t['target'], t['pick']) for t in out] == [
        ('fix', 'cases', 'CASE_1'), ('wait', 'daily', None), ('info', 'requests', 'CR_2')]
    assert out[1]['title'] == 'Enter today\'s roster (2026-11-15)'
    assert 'Admin' in out[2]['title']


def test_no_roster_task_once_today_is_stored_and_verifier_has_no_home_tasks():
    assert home('receptionist') == []
    assert home('verifier', cases=[('CASE_1', 'awaiting_verification', 'reception')]) == []


# ---------------------------------------------------------------- coverage forms source
CHANGE = {'patient_id': 'P001', 'old_value': 'Medicare', 'new_value': 'Medicaid', 'old_value_last_seen': '2026-01-01',
          'changed_on': '2026-01-02'}


def test_form_source_is_stored():
    stored = lambda: coverage_forms.all_forms()[['file_name', 'source']].values.tolist()
    cid = coverage_cases.submit(CHANGE, coverage_forms.check(CHANGE, 'a.pdf', PDF + b'1', source='filled'), REC)
    assert stored() == [['a.pdf', 'filled']] and coverage_forms.pdf(cid) == PDF + b'1'
    coverage_cases.submit(CHANGE, coverage_forms.check(CHANGE, 'b.pdf', PDF + b'2'), REC)
    assert stored() == [['b.pdf', 'uploaded']] and coverage_forms.pdf(cid) == PDF + b'2'    # only the newest is kept
    with pytest.raises(ValueError):
        coverage_forms.check(CHANGE, 'c.pdf', PDF + b'3', source='scanned')
    with pytest.raises(ValueError, match='already attached'):
        coverage_forms.check(CHANGE, 'b again.pdf', PDF + b'2')


def test_forms_stored_before_the_source_column_get_one(app_db):
    if app_db == 'postgres':
        pytest.skip('databases from before the source column are DuckDB files')
    path = daily_inputs.DB_PATH
    con = duckdb.connect(str(path))
    con.execute('''CREATE TABLE coverage_forms(form_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR,
                   new_value VARCHAR, old_value_last_seen VARCHAR, changed_on VARCHAR, file_name VARCHAR,
                   size_bytes INTEGER, sha256 VARCHAR, note VARCHAR, uploaded_at TIMESTAMP, pdf BLOB)''')
    con.execute("INSERT INTO coverage_forms VALUES ('F1', 'P001', 'a', 'b', '', '', 'P001_a_to_b_filled_1.pdf', 1, 'x', '', now(), 'x'),"
                "('F2', 'P002', 'a', 'b', '', '', 'scan.pdf', 1, 'y', '', now(), 'y')")
    con.close()
    got = coverage_forms.all_forms().sort_values('patient_id')[['patient_id', 'source']]
    assert got.values.tolist() == [['P001', 'filled'], ['P002', 'uploaded']]


# ---------------------------------------------------------------- case IDs
import coverage_cases

REC = {'username': 'reception', 'name': 'Demo Receptionist', 'role': 'receptionist'}


def test_case_id_is_patient_and_date_of_the_change():
    first = coverage_cases.submit(CHANGE, None, REC)
    assert first == 'CASE_P001_2026-01-02'
    # Another form for the same open change goes to the same case.
    assert coverage_cases.submit(CHANGE, None, REC) == first
    # Once verified, the same change sent again opens a second case for that date.
    with store.connect() as con:
        con.execute("UPDATE coverage_cases SET status = 'verified'")
    assert coverage_cases.submit(CHANGE, None, REC) == 'CASE_P001_2026-01-02_2'


def test_old_timestamp_case_ids_are_renamed_everywhere():
    coverage_cases.submit(CHANGE, None, REC)
    old = 'CASE_20261107_105446_249171'
    with store.connect() as con:
        con.execute('UPDATE coverage_cases SET case_id = ?', [old])
        con.execute('UPDATE coverage_cases SET pdf_note = ?', [f'about {old}'])
        con.execute('UPDATE notifications SET case_id = ?, message = ?', [old, f'Coverage change to verify ({old})'])
    daily_inputs.dbmod.forget_schemas()   # a new app process: upgrades run on its first connection
    with store.connect() as con:   # the rename runs on connect
        assert con.execute('SELECT case_id FROM coverage_cases').fetchall() == [('CASE_P001_2026-01-02',)]
        assert con.execute('SELECT case_id, pdf_note FROM coverage_cases').fetchall() == \
            [('CASE_P001_2026-01-02', 'about CASE_P001_2026-01-02')]
        assert con.execute('SELECT case_id, message FROM notifications').fetchall() == \
            [('CASE_P001_2026-01-02', 'Coverage change to verify (CASE_P001_2026-01-02)')]


# ---------------------------------------------------------------- deleting a duplicate copy
LOCKED = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date,run_date\n'
ADMIN = {'username': 'admin', 'name': 'Demo Admin', 'role': 'admin'}


def locked_day(date, lines):
    # Rows entered on an earlier day (run_date before today), so changing them normally needs approval.
    return daily_inputs.save_day(LOCKED + ''.join(f'{l},{date}\n' for l in lines), date, 'test')


def keep_first_copy(name):
    df, _ = store.read_day(name)
    return df.drop(index=df.index[df['patient_id'] == 'P014'][1:]).to_csv(index=False)


NEW_A = 'P014,1990-01-01,F,South,Commercial,F001,Urgent,2026-01-05'
NEW_B = 'P014,1990-01-01,F,South,Medicaid,F001,Urgent,2026-01-05'


def test_new_patients_duplicate_copy_is_deleted_without_form_or_approval():
    name = locked_day('2026-01-05', [NEW_B, NEW_A])        # keep Medicaid, delete Commercial
    raw = keep_first_copy(name)
    assert coverage_cases.detect([('write_day', {'name': name, 'raw': raw})]) == []
    assert approvals.needs_approval('write_day', {'name': name, 'raw': raw}) is False


def test_existing_patients_duplicate_still_needs_form_and_approval():
    locked_day('2026-01-04', ['P014,1990-01-01,F,South,Commercial,F001,Urgent,2026-01-04'])
    name = locked_day('2026-01-05', [NEW_B, NEW_A])        # keeping Medicaid changes their coverage
    raw = keep_first_copy(name)
    found = coverage_cases.detect([('write_day', {'name': name, 'raw': raw})])
    assert [(c['old_value'], c['new_value']) for _, c in found] == [('Commercial', 'Medicaid')]
    assert approvals.needs_approval('write_day', {'name': name, 'raw': raw}) is True


def test_keeping_the_copy_that_matches_earlier_coverage_needs_no_form():
    locked_day('2026-01-04', ['P014,1990-01-01,F,South,Commercial,F001,Urgent,2026-01-04'])
    name = locked_day('2026-01-05', [NEW_A, NEW_B])        # keep Commercial, as before
    assert coverage_cases.detect([('write_day', {'name': name, 'raw': keep_first_copy(name)})]) == []


def test_editing_a_new_patients_kept_copy_still_needs_approval():
    name = locked_day('2026-01-05', [NEW_A, NEW_B])
    df, _ = store.read_day(name)
    df = df.drop(index=df.index[1])
    df.loc[df.index[0], 'region'] = 'West'
    assert approvals.needs_approval('write_day', {'name': name, 'raw': df.to_csv(index=False)}) is True


# ---------------------------------------------------------------- editing one patient's rows
def test_put_back_keeps_the_other_rows_in_place():
    p3 = ('P003',) + P2[1:]
    day = rows(P2, P1, p3)
    edited = rows(P1[:3] + ('West',) + P1[4:])
    out = tasks.put_back(day, [False, True, False], edited)
    assert list(out['patient_id']) == ['P002', 'P001', 'P003'] and out.iloc[1]['region'] == 'West'
    assert list(tasks.put_back(day, [False, True, False], edited.iloc[0:0])['patient_id']) == ['P002', 'P003']
    assert list(tasks.put_back(day, [False, True, False], rows(P1, P1))['patient_id']) == ['P002', 'P001', 'P001', 'P003']


# ---------------------------------------------------------------- request IDs say whose request it is
RECEPTION = {'username': 'reception', 'name': 'Demo Receptionist', 'role': 'receptionist'}
L1, L2 = ','.join(P1), ','.join(P2)
L3 = ','.join(('P003',) + P2[1:])


def request_for(name, edit):
    df, _ = store.read_day(name)
    return approvals.change('write_day', {'name': name, 'raw': edit(df).to_csv(index=False), 'source': 'test'},
                            'test', RECEPTION)


def test_request_id_names_the_patient_and_the_day():
    name = locked_day('2026-01-02', [L1, L2])
    out = request_for(name, lambda df: df.assign(region=df['region'].where(df['patient_id'] != 'P002', 'North')))
    assert out == ('requested', 'CASE_P002_2026-01-02')


def test_request_changing_several_patients_names_the_first_and_counts_the_rest():
    name = locked_day('2026-01-02', [L1, L2, L3])
    assert request_for(name, lambda df: df.assign(region='North')) == ('requested', 'CASE_P001+2_2026-01-02')


def test_request_with_no_patient_change_is_named_for_the_day():
    with store.connect() as con:
        assert store.new_case_id(con, approvals.request_patients([], []), '2026-01-02') == 'CASE_DAY_2026-01-02'


def test_requests_and_coverage_cases_share_numbering_so_ids_never_clash():
    name = locked_day('2026-01-02', [L1, L2])
    with store.connect() as con:
        con.execute("INSERT INTO coverage_cases (case_id) VALUES ('CASE_P002_2026-01-02')")
    first = request_for(name, lambda df: df.assign(region=df['region'].where(df['patient_id'] != 'P002', 'North')))
    assert first == ('requested', 'CASE_P002_2026-01-02_2')
    approvals.withdraw(first[1], RECEPTION)
    second = request_for(name, lambda df: df.assign(region=df['region'].where(df['patient_id'] != 'P002', 'East')))
    assert second == ('requested', 'CASE_P002_2026-01-02_3')
    with store.connect() as con:
        assert store.new_case_id(con, 'P002', '2026-01-02') == 'CASE_P002_2026-01-02_4'


# ---------------------------------------------------------------- duplicates and coverage (Mehak's workflows)
COV = 'P001,1950-01-01,M,South,{},F001,Emergency,{}'
OTHER = 'P002,1960-01-01,F,West,Medicaid,F002,Elective,{}'


def keep(name, pid, cov):
    df, _ = store.read_day(name)
    return df.drop(index=df.index[(df['patient_id'] == pid) & (df['coverage_type'] != cov)]).to_csv(index=False)


def test_returning_patients_recorded_coverage_decides_which_copy_needs_a_form():
    locked_day('2026-01-01', [COV.format('Medicare', '2026-01-01'), OTHER.format('2026-01-01')])
    name = locked_day('2026-01-02', [COV.format('Medicare', '2026-01-02'), COV.format('Commercial', '2026-01-02'),
                                     OTHER.format('2026-01-02')])
    assert coverage_cases.recorded_coverage('P001', '2026-01-02') == ('Medicare', '2026-01-01')
    assert not coverage_cases.detect([('write_day', {'name': name, 'raw': keep(name, 'P001', 'Medicare')})])
    assert coverage_cases.detect([('write_day', {'name': name, 'raw': keep(name, 'P001', 'Commercial')})])


def test_a_day_with_an_unresolved_duplicate_is_not_the_recorded_coverage():
    locked_day('2026-01-01', [COV.format('Medicaid', '2026-01-01')])
    locked_day('2026-01-02', [COV.format('Medicare', '2026-01-02'), COV.format('Commercial', '2026-01-02')])
    assert coverage_cases.recorded_coverage('P001', '2026-01-03') == ('Medicaid', '2026-01-01')
    assert coverage_cases.recorded_coverage('P001', '2026-01-01') is None


def test_new_patients_extra_copy_is_removed_without_a_coverage_request():
    name = locked_day('2026-01-05', [NEW_B, NEW_A])
    assert coverage_cases.recorded_coverage('P014', '2026-01-05') is None
    raw = keep(name, 'P014', 'Commercial')
    assert not coverage_cases.detect([('write_day', {'name': name, 'raw': raw})])
    how, _ = approvals.change('write_day', {'name': name, 'raw': raw, 'source': 'test'}, 'fix', RECEPTION)
    assert how == 'saved'
    assert list(store.read_day(name)[0]['coverage_type']) == ['Commercial']
    assert coverage_cases.cases().empty and approvals.requests().empty


def edit_coverage_request(date):
    name = locked_day(date, [COV.format('Medicare', date)])
    df, _ = store.read_day(name)
    raw = df.assign(coverage_type='Commercial').to_csv(index=False)
    items = [('write_day', {'name': name, 'raw': raw, 'source': 'test'})]
    (_, change), = coverage_cases.detect(items)                    # needs the patient's earlier day
    how, rid = approvals.change('write_day', items[0][1], 'edit', RECEPTION)
    assert how == 'requested'
    return name, rid, coverage_cases.submit(change, None, RECEPTION, rid)


def stored_coverages(name):
    return list(store.read_day(name)[0]['coverage_type'])


def test_approved_edit_leaves_only_the_new_row_held_until_verified():
    locked_day('2026-01-01', [COV.format('Medicare', '2026-01-01')])
    name, rid, cid = edit_coverage_request('2026-01-02')
    assert stored_coverages(name) == ['Medicare']                  # only the stored version is active while pending
    approvals.approve(rid, ADMIN)
    assert stored_coverages(name) == ['Commercial']
    assert coverage_cases.get(cid)['status'] == 'awaiting_verification'
    assert ('P001', '2026-01-02') in daily_inputs.unverified_coverage_rows()


# A receptionist's change goes to the Admin and an Admin's to the Audit Reviewer. Nobody else can decide, and never the requester.
@pytest.mark.parametrize('asked_by, decided_by', [('receptionist', 'admin'), ('admin', 'auditor')])
def test_only_the_right_role_can_approve_a_change(asked_by, decided_by):
    who = {r: {'username': r, 'name': r, 'role': r} for r in ('receptionist', 'admin', 'verifier', 'auditor')}
    name = locked_day('2026-01-01', [COV.format('Medicare', '2026-01-01')])
    raw = store.read_day(name)[0].assign(region='West').to_csv(index=False)
    how, rid = approvals.change('write_day', {'name': name, 'raw': raw, 'source': 'test'}, 'edit', who[asked_by])
    assert how == 'requested'
    for role in who:
        if role != decided_by:
            with pytest.raises(ValueError):
                approvals.approve(rid, who[role])
            with pytest.raises(ValueError):
                approvals.reject(rid, who[role], 'no')
    assert list(store.read_day(name)[0]['region']) != ['West']
    approvals.approve(rid, who[decided_by])
    assert list(store.read_day(name)[0]['region']) == ['West']


def test_rejected_or_withdrawn_edit_keeps_the_stored_row_and_cancels_its_coverage_case():
    locked_day('2026-01-01', [COV.format('Medicare', '2026-01-01')])
    name, rid, cid = edit_coverage_request('2026-01-02')
    approvals.reject(rid, ADMIN, 'wrong coverage')
    assert stored_coverages(name) == ['Medicare']
    assert coverage_cases.get(cid)['status'] == 'cancelled'
    assert not daily_inputs.unverified_coverage_rows()
    assert coverage_cases.change_count('P001') == 0

    name2, rid2, cid2 = edit_coverage_request('2026-01-03')
    approvals.withdraw(rid2, RECEPTION)
    assert stored_coverages(name2) == ['Medicare'] and coverage_cases.get(cid2)['status'] == 'cancelled'
    # Saving the same change again later opens a new case rather than reusing the cancelled one.
    assert coverage_cases.submit(coverage_cases.get(cid2) | {'old_value_last_seen': '', 'birth_date': '',
                                                             'facility_id': ''}, None, RECEPTION) != cid2


# ---------------------------------------------------------------- dates typed as month/day/year
import re
import ui


def test_tables_show_and_take_dates_as_month_day_year():
    stored = pd.DataFrame({'birth_date': ['1949-03-22', '1949-02-30', ''], 'extract_date': ['2026-11-16'] * 3})
    shown = ui.to_entry(stored)
    assert list(shown['birth_date']) == ['03/22/1949', '1949-02-30', '']      # a bad stored value is left as it is
    typed = shown.assign(birth_date=['3/22/1949', '1949-02-30', '02/30/1950'])
    saved = ui.from_entry(typed)
    assert list(saved['birth_date']) == ['1949-03-22', '1949-02-30', '02/30/1950']
    assert list(saved['extract_date']) == ['2026-11-16'] * 3
    assert ui.bad_dates(saved) == ['birth_date row 2: 1949-02-30', 'birth_date row 3: 02/30/1950']
    ok = lambda v: re.fullmatch(ui.MDY_PATTERN.replace('^$|', ''), v) is not None
    assert all(map(ok, ('03/22/1949', '3/2/1949', '3/22/49', '03-22-1949', '1949-03-22'))) and not ok('soon') and not ok('3/22')
    assert ui.from_entry(pd.DataFrame({'birth_date': ['12/16/81', '1981-12-16']}))['birth_date'].tolist() == ['1981-12-16'] * 2


@pytest.mark.parametrize('role', ['admin', 'receptionist'])
def test_home_opens_with_what_the_project_is_for(role, app_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    if app_db == 'duckdb':
        monkeypatch.setenv('DUCKDB_PATH', str(daily_inputs.DB_PATH))     # the page loads its modules again
    user = {'username': role, 'name': role.title(), 'role': role}
    monkeypatch.setattr(auth, 'user', lambda: user)
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app/streamlit_app.py'), default_timeout=60)
    at.session_state['auth_user'] = user
    at.run()
    assert not at.exception, at.exception
    said = [m.value for m in at.markdown]
    intro = next(i for i, v in enumerate(said) if '**The Problem**' in v and '**The Solution**' in v)
    assert intro < next(i for i, v in enumerate(said) if 'Your tasks' in v)
