# The page before sign-in (app/welcome.py): its figures, and that it never gives away a patient.
from pathlib import Path
import re

import pandas as pd
import pytest

import daily_inputs
import welcome

APP = str(Path(__file__).resolve().parents[1] / 'app/streamlit_app.py')


# P001 leaves North and is back at Central 4 days later, then is moved to North (a transfer, not a return); P002 comes
# back to North after 40 days; P003 is in hospital; P004 is missing from the last day, so the discharge is unconfirmed.
def raw(**changes):
    stays = pd.DataFrame([
        ('A001', 'P001', 'F001', '2026-10-01', '2026-10-03', 'Urgent'),
        ('A002', 'P001', 'F002', '2026-10-07', '2026-10-09', 'Urgent'),
        ('A003', 'P001', 'F001', '2026-10-10', '2026-10-12', 'Urgent'),
        ('A004', 'P002', 'F001', '2026-10-01', '2026-10-11', 'Elective'),
        ('A005', 'P002', 'F001', '2026-11-20', '2026-11-22', 'Elective'),
        ('A006', 'P003', 'F002', '2026-11-25', None, 'Emergency'),
        ('A007', 'P004', 'F002', '2026-11-26', None, 'Emergency')],
        columns=['admission_id', 'patient_id', 'facility_id', 'admit_date', 'discharge_date', 'admission_type'])
    cover = dict(A001='Commercial', A002='Commercial', A003='Commercial', A004='Medicare', A005='Medicare', A006='Medicaid',
                 A007='Medicaid')
    days = [(a, d, cover[a]) for a, d in zip(stays['admission_id'], stays['admit_date'])]
    days += [('A003', '2026-10-11', 'Medicare'), ('A006', '2026-11-30', 'Medicaid')]     # A003's coverage changed in the stay
    out = {
        'facilities': pd.DataFrame([('F001', 'North Public Medical Center'), ('F002', 'Central Public Medical Center')],
                                   columns=['facility_id', 'facility_name']),
        'patients': pd.DataFrame([('P001', '2000-11-30', 'F'), ('P002', '2000-12-01', 'M'), ('P003', '1950-01-01', 'F'),
                                  ('P004', '1980-01-01', 'F')], columns=['patient_id', 'birth_date', 'sex']),
        'stays': stays,
        'coverage': pd.DataFrame(days, columns=['admission_id', 'extract_date', 'coverage_type']),
        'moved': pd.DataFrame({'admission_id': ['A003']}),
        'pending': pd.DataFrame([('A007', 'F002', '2026-11-30')], columns=['admission_id', 'facility_id', 'missing_on']),
        'core_reviews': 0, 'duplicates': 0,
        'flags': pd.DataFrame([('P001', '2026-10-01', 'sex_changed', True, 'open'),
                               ('P001', '2026-10-01', 'birth_date_changed', True, 'open'),
                               ('P002', '2026-10-02', 'duplicate_patient_id', True, 'resolved')],
                              columns=['patient_id', 'batch_date', 'rule', 'held', 'status'])}
    return {**out, **changes}


def test_totals_leave_out_an_unconfirmed_discharge():
    f = welcome.summarise(raw())
    assert (f['patients'], f['admissions'], f['men'], f['women']) == (4, 7, 1, 3)
    assert f['inside'] == 1
    assert (f['youngest'], f['oldest']) == (25, 76)      # P002 turns 26 the day after the last stored day


def test_a_transfer_is_not_a_return():
    f = welcome.summarise(raw())
    north, central = f['hospitals']
    assert (f['returns'], f['returned'], f['returns_soon']) == (2, 2, 1)
    assert north['away'] == [40] and central['away'] == [4]
    assert welcome.summarise(raw(moved=pd.DataFrame({'admission_id': []})))['returns'] == 3
    assert f['many_hospitals'] == 1 and f['returned_lately'] == 1


def test_hospital_figures_and_coverage_on_admission():
    north, central = welcome.summarise(raw())['hospitals']
    assert (north['name'], central['name']) == ('North', 'Central')
    assert north['avg_stay'] == 4 and north['longest'] == 10 and north['months'] == [3, 1]
    assert north['coverage'] == {'Commercial': 2, 'Medicaid': 0, 'Medicare': 2}


def test_insurance_rate_counts_only_stays_followed_for_30_days():
    f = welcome.summarise(raw())
    assert f['followed'] == 4      # A005 ended 8 days before the last stored day
    assert {i['name']: (i['back'], i['stays']) for i in f['insurance']} == {
        'Commercial': (1, 3), 'Medicare': (0, 1), 'Medicaid': (0, 0)}


def test_issues_are_named_and_rows_counted_once():
    f = welcome.summarise(raw(duplicates=2))
    assert dict(f['waiting']) == {'Sex changed': 1, 'Birth date changed': 1, 'Discharge not confirmed': 1,
                                  'Possible duplicate patient': 2}
    assert f['held_now'] == 1 and f['fixed'] == [('Duplicate patient ID', 1)]


def test_a_row_held_by_the_core_counts_as_held():
    f = welcome.summarise(raw(core_reviews=1, flags=raw()['flags'].iloc[:0], pending=raw()['pending'].iloc[:0]))
    assert f['waiting'] == [("Row held by the core database's checks", 1)]
    assert welcome.headings(f)['issues'] == '1 row is held, and 1 type of issue needs a person'


def test_headings_follow_the_figures_and_show_ties():
    f = welcome.summarise(raw())
    h = welcome.headings(f)
    assert h['returns'] == '2 patients came back, 1 of 2 times within 30 days of leaving'
    assert h['issues'] == '1 row is held, and 3 types of issue need a person'
    assert h['admissions'] == 'North admits the most patients'
    f['hospitals'][1]['admissions'] = 4
    assert welcome.headings(f)['admissions'] == 'North and Central admit the most patients'
    assert welcome.headings({**f, 'waiting': []})['issues'] == 'No issues are waiting for review'


def test_short_names_keep_at_least_one_word():
    assert welcome._short_names(['North Clinic', 'South Clinic']) == ['North', 'South']
    assert welcome._short_names(['Clinic', 'South Clinic']) == ['Clinic', 'South Clinic']
    assert welcome._short_names(['Only Clinic']) == ['Only Clinic']


def opened(monkeypatch, app_db):
    from streamlit.testing.v1 import AppTest
    if app_db == 'duckdb':
        monkeypatch.setenv('DUCKDB_PATH', str(daily_inputs.DB_PATH))
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets['demo_users'] = {'someone': {'name': 'Someone', 'role': 'admin', 'password_hash': ''}}   # so the form shows
    return at.run()


def drawn(at):
    return ' '.join(h.proto.body for h in at.get('html'))


def test_the_page_comes_before_sign_in_and_back(app_db, monkeypatch):
    at = opened(monkeypatch, app_db)
    assert not at.exception, at.exception
    assert 'No figures to show yet' in drawn(at) and not at.text_input      # a new, empty database
    at.button(key='wp_sign_in').click().run()
    assert not at.exception and len(at.text_input) == 2
    at.button(key='to_welcome').click().run()
    assert 'See who is in hospital' in drawn(at) and not at.text_input


def test_what_is_drawn_names_no_patient_or_admission(monkeypatch):
    from streamlit.testing.v1 import AppTest
    figures = welcome.summarise(raw())
    monkeypatch.setattr(welcome, 'figures', lambda: figures)

    def script():
        import welcome
        welcome.page(lambda: None)
    at = AppTest.from_function(script).run()
    assert not at.exception, at.exception
    text = drawn(at)
    assert 'North admits the most patients' in text and 'Discharge not confirmed' in text
    assert not re.search(r'\b[PA]\d{3}\b', text)


def test_the_page_opens_when_the_database_cannot_be_reached(monkeypatch):
    def broken():
        raise RuntimeError('no database')
    monkeypatch.setattr(welcome, '_read', broken)
    assert welcome.figures() is None


# The welcome page sends people to Rows to review, so an unconfirmed discharge has to be there, with a way to answer it.
def test_an_unconfirmed_discharge_is_on_rows_to_review(app_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import approvals, auth, core_sync, store
    import test_core_wiring as days
    user = {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'}
    monkeypatch.setattr(approvals, 'today', lambda: days.D1)
    monkeypatch.setattr(auth, 'user', lambda: user)
    if app_db == 'duckdb':
        monkeypatch.setenv('DUCKDB_PATH', str(daily_inputs.DB_PATH))
    days.facilities()
    days.save(days.D1, days.P1, days.P4)
    days.save(days.D2, days.P1)
    days.run('R1')
    assert dict(welcome.figures()['waiting']) == {'Discharge not confirmed': 1}
    with core_sync.session() as c:
        assert c.one('SELECT count(*) FROM core.pending_discharges') == 1
    with store.connect() as con:
        con.execute('DELETE FROM pipeline_runs')      # made by hand, without the details the page shows of a run
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state['auth_user'], at.session_state['goto'], at.session_state['period_kept'] = user, 'issues', 'All dates'
    at.run()
    assert not at.exception, at.exception
    assert any('Discharge not confirmed (1)' in m.value for m in at.markdown)
    assert 'issues_discharges' in [b.key for b in at.button]
