# Every page of every role opens, and Home lists each issue on one line with its patients.
import pandas as pd
import pytest

import auth, daily_inputs, entry_checks, sessions, store, tasks
from test_core_wiring import HEADER
from test_quick_check import D, PROJECT, day, line, project, start   # noqa: F401 (project is a fixture)
import pipeline

PAGES = [(role, page) for role, pages in {
    'admin': 'home summary ask daily cases approvals issues gates runlogs flags audit report ingest query',
    'receptionist': 'home daily cases requests issues gates', 'verifier': 'cases report',
    'auditor': 'approvals audit flags'}.items() for page in pages.split()]


def opened(role, page, search=''):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(PROJECT / 'app/streamlit_app.py'), default_timeout=60)
    at.session_state['auth_user'] = {'username': role, 'name': role.title(), 'role': role}
    at.session_state['goto'], at.session_state['period_kept'], at.session_state['search'] = page, 'All dates', search
    at.run()
    assert not at.exception, (role, page, at.exception)
    return at


def test_every_page_opens_for_its_role():
    start()
    day(D[4], line('P001', D[4]), line('P002', D[4], sex='F'))            # P002 held, P003 missing from the list
    pipeline.run()
    for role, page in PAGES:
        at = opened(role, page)
        menu = {p for r, p in PAGES if r == role}
        assert not [e for e in at.error if 'Not allowed' in e.value], (role, page)
        assert page in menu
    home = opened('receptionist', 'home')
    lines = [h for h in (str(m.proto.body) for m in home.get('html')) if 'pp-title' in h]
    assert any(f'Sex changed: P002 ({D[4]})' in h for h in lines), lines
    assert any('Discharge not confirmed: P003' in h for h in lines), lines
    assert not any('Edit day' in t.label for t in home.toggle)         # nothing is corrected on Home
    daily = opened('receptionist', 'daily')
    assert any('Still admitted but missing from 11/05/2026' in w.value and 'P003' in w.value for w in daily.warning)
    assert any('Patient P002' in m.value for m in opened('receptionist', 'daily', 'p2').markdown)


def test_a_role_cannot_open_another_roles_page():
    start()
    for role, page in (('receptionist', 'query'), ('verifier', 'daily'), ('auditor', 'issues')):
        at = opened(role, page)
        assert page not in str([m.value for m in at.markdown if m.value.startswith('# ')]).lower()


def test_home_says_each_issue_once_with_every_patient():
    empty = pd.DataFrame(columns=['status', 'patient_id', 'rule']), pd.DataFrame(columns=['status', 'requested_by'])
    found = [dict(rule='sex_changed', patient_id=f'P{n:03d}', date=D[0], file='day1.csv', held=True) for n in range(1, 9)]
    out = tasks.home_tasks({'username': 'r', 'role': 'receptionist'}, lambda p: p in auth.ROLES['receptionist'][1], 'YELLOW', found,
                           *empty, [], pd.DataFrame(), [D[0]], D[0], (), [('P020', D[0]), ('P021', D[0])], ['P030'])
    assert [t['title'] for t in out] == [
        f'Sex changed: P001, P002, P003, P004, P005, P006 +2 more ({D[0]})',
        f'Discharge not confirmed: P020, P021 (not on the {D[0]} list)', 'Caught by the core database: P030']


def test_a_missing_form_is_one_line_on_home():
    empty = pd.DataFrame(columns=['status', 'patient_id', 'rule']), pd.DataFrame(columns=['status', 'requested_by'])
    found = [dict(rule='coverage_unverified', patient_id=p, date=D[0], file='day1.csv', held=True) for p in ('P001', 'P002')]
    cases = pd.DataFrame([dict(status='form_needed', patient_id='P001', old_value='Medicaid', new_value='Medicare', changed_on=D[0],
                               case_id='C1', submitted_by='r')])
    out = tasks.home_tasks({'username': 'r', 'role': 'receptionist'}, lambda p: p in auth.ROLES['receptionist'][1], 'YELLOW', found,
                           *empty, [], cases, [D[0]], D[0])
    assert [t['title'] for t in out] == [f'Insurance form needed: P001 Medicaid → Medicare ({D[0]})',
                                         f'Coverage change unverified: P002 ({D[0]})']


def test_a_file_with_many_days_keeps_every_row():
    text = HEADER + line('P001', D[0]) + line('P002', '') + line('P001', D[1]) + 'P003,too,short\n'
    days, moved = entry_checks.split_days(text)
    assert moved == 2 and {d: n for d, (_, n) in days.items()} == {D[0]: 2, D[1]: 2}
    assert daily_inputs.parse_text(days[D[1]][0])[1] == [['P003', 'too', 'short']]


def test_unsaved_changes_to_a_day_are_shown_again_even_after_a_cut_off_page(monkeypatch):
    start()
    name = store.files_by_date()[D[3]][0]
    stored = store.day_text(name)
    draft = {'raw': stored.replace('1971-02-03,M', '1971-02-03,F'), 'base': stored, 'of': stored}
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(PROJECT / 'app/streamlit_app.py'), default_timeout=60)
    s = at.session_state
    s['auth_user'], s['goto'] = {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'}, 'daily'
    s['daily_tab'], s['view_day'], s['view_day_opened'] = 'View / edit a day', name, name
    monkeypatch.setattr(sessions, '_left', {'rec': {'rows': {f'edit:{name}': draft}}})      # as left by an earlier session
    for _ in range(3):
        at.run()
        assert not at.exception, at.exception
        assert any('unsaved changes to this day' in i.value for i in at.info)
        kept = sessions.get(at.session_state['auth_token'])['drafts']['rows'][f'edit:{name}']
        assert '1971-02-03,F' in kept['raw'] and '1971-02-03,F' in kept['base'] and kept['of'] == stored
    assert store.day_text(name) == stored          # nothing saved by itself


def test_a_patient_id_typed_in_a_new_row_stays_when_the_row_fills_in(monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    start()
    real, calls = st.data_editor, []

    def drawn(df, **kw):
        if kw.get('on_change') and not calls:
            calls.extend([kw['key'], df, kw])
        return real(df, **{k: v for k, v in kw.items() if k not in ('on_change', 'args')})

    def typed_in(*a, **k):           # before the second drawing, as Streamlit does: P003 typed in the empty row
        if len(calls) == 3:
            _, df, kw = calls
            calls.append('typed')
            monkeypatch.setitem(kw['on_change'].__globals__, '_current_rows', lambda skey, ekey: (
                df.to_dict('records') + [dict.fromkeys(df.columns, '') | {'patient_id': 'P003'}], {len(df)}, {len(df): {'patient_id'}}, set()))
            kw['on_change'].__globals__['typed']()[kw['args'][0]] = df.copy()      # something was typed before this
            kw['on_change'](*kw['args'])
        return config(*a, **k)
    config = st.set_page_config
    monkeypatch.setattr(st, 'data_editor', drawn)
    monkeypatch.setattr(st, 'set_page_config', typed_in)
    at = AppTest.from_file(str(PROJECT / 'app/streamlit_app.py'), default_timeout=60)
    at.session_state['auth_user'] = {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'}
    at.session_state['goto'], at.session_state['daily_tab'] = 'daily', 'Add a day'
    at.run()
    at.run()
    assert not at.exception, at.exception
    base = at.session_state[calls[0].rsplit('_v', 1)[0] + '_base']
    row = base[base['patient_id'] == 'P003'].iloc[-1]
    assert len(calls) == 4 and row['birth_date'] and row['sex']
    assert not any('still here' in i.value for i in at.info)
