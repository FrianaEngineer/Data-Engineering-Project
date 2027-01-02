# One bad row never costs the day: it is held on its own, and every other row of the day goes through to gold.
# Runs the real pipeline in a copy of the project (the project fixture of test_quick_check.py).

import pytest

import core_sync, core_rules, coverage_cases, db_init, entry_checks, pipeline, store
from test_core_wiring import HEADER
from test_quick_check import D, agreed, day, edit, line, project, start   # noqa: F401 (project is a fixture)

AFTER = D[5]


def held(record):
    return {(r['patient_id'], rule) for r in record['review']['held_rows'] for rule in r['reason'].split('; ')
            if r['batch_date'] == D[4]}


@pytest.mark.parametrize('bad, rule', [
    (line('P002', D[4], birth_date='1950-01-01', sex='F'), 'possible_patient_id_mixup'),
    (line('P002', D[4], birth_date='02/30/1971'), 'invalid_birth_date'),
    (line('P002', D[4], facility_id='F009'), 'invalid_facility_id'),
    (line('P002', D[4], admission_type=''), 'missing_admission_type'),
    (line('P002', D[1]), 'batch_date_mismatch'),                 # a row dated another day
    (line('P002', D[4]).replace('P002', 'X2'), 'invalid_patient_id'),
    (line('P002', D[4]).strip() + ',extra\n', 'malformed_row'),
])
def test_only_the_bad_row_is_held(bad, rule):
    start()
    day(D[4], line('P001', D[4]), bad, line('P003', D[4]), line('P004', D[4]))
    record = pipeline.run(how='full')
    assert (record['status'], record['released']) == ('YELLOW', True)
    assert {r for _, r in held(record)} == {rule} and len(held(record)) == 1
    gold = store.query('SELECT * FROM gold_decision_ready_admissions').set_index('patient_id')
    assert {'P001', 'P003', 'P004'} <= set(gold.index)           # P004 is new this day
    if 'X2' not in bad:                                          # held, but still on the list: nobody is discharged
        assert gold.loc['P002', 'discharge_date'] == ''
    edit(D[4], *(line(p, D[4]) for p in ('P001', 'P002', 'P003', 'P004')))
    assert pipeline.run(how='full')['status'] == 'GREEN'         # corrected: nothing is held any more


# A row that may be another patient's needs no coverage form, but its coverage can't come in through that door.
def test_a_mixed_up_row_cannot_bring_in_a_coverage_change():
    start()
    wrong = dict(birth_date='1950-01-01', sex='F', coverage_type='Medicaid')
    raw = lambda **v: HEADER + line('P001', D[4]) + line('P002', D[4], **v) + line('P003', D[4])
    assert coverage_cases.detect([('save_day', {'raw': raw(**wrong)})]) == []
    day(D[4], *raw(**wrong).removeprefix(HEADER).splitlines(keepends=True))
    pipeline.run(how='full')
    fixed = coverage_cases.detect([('write_day', {'raw': raw(coverage_type='Medicaid')})])
    assert [(c['patient_id'], c['old_value'], c['new_value']) for _, c in fixed] == [('P002', 'Commercial', 'Medicaid')]
    assert 'Send the insurance change form' in coverage_cases.coverage_to_send('P002', D[4], 'Medicaid')
    assert coverage_cases.coverage_to_send('P002', D[4], 'Commercial') == ''


def test_an_uploaded_file_keeps_its_good_rows_and_names_the_bad_ones(app_db):
    raw = HEADER + line('P001', D[0]) + line('P002', D[0], birth_date='2/3/71') + line('P003', D[1]) + line('P004', D[0], sex='x')
    text = entry_checks.read_upload(raw)
    assert '1971-02-03' in text
    found = entry_checks.row_errors(*store.parse_csv(text))
    assert [e.split(':')[0] for e in found] == ['Row 3 (P003)', 'Row 4 (P004)']


# A held patient is still on the day's list: they aren't asked about, and the next day doesn't start a second stay.
def test_a_held_row_does_not_discharge_the_patient():
    start()
    with core_sync.session() as con:
        db_init.prepare(con)
        db_init.rebuild(con, db_init.latest_released_run(con), 'test')
    day(D[4], line('P001', D[4]), line('P002', D[4], sex='F'), line('P003', D[4]))
    assert pipeline.run(how='full')['status'] == 'YELLOW'

    def stays():
        with core_sync.session() as con:
            return (con.rows("SELECT admission_id, discharge_date FROM core.admissions WHERE patient_id = 'P002'"),
                    'P002' in core_rules.pending_discharges(con)['patient_id'].tolist())
    (stay,), asked = stays()
    assert stay[1] is None and not asked
    day(AFTER, line('P001', AFTER), line('P002', AFTER), line('P003', AFTER))
    assert pipeline.run(how='full')['status'] == 'YELLOW'        # the row of the day before is still held
    assert stays() == ([stay], False)
    gold = store.query("SELECT admission_id, discharge_date FROM gold_decision_ready_admissions WHERE patient_id = 'P002'")
    assert gold.values.tolist() == [[stay[0], '']]


def test_the_quick_check_agrees_about_a_row_that_cannot_be_read():
    start()
    day(D[4], line('P001', D[4]), line('P002', D[4]).strip() + ',extra\n', line('P003', D[4]))
    agreed(3)
    day(AFTER, line('P001', AFTER), line('P002', AFTER), line('P003', AFTER))
    agreed(3)


# A malformed row is corrected in the day's table like any other row, and one that isn't touched stays as it was.
@pytest.mark.parametrize('bad', ['P002,1971-02-03,M\n', line('P002', D[4]).strip() + ',extra\n'])
def test_a_malformed_row_can_be_completed(bad, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import approvals, auth
    from test_quick_check import PROJECT
    start()
    day(D[4], line('P001', D[4]), bad, line('P003', D[4]))
    assert pipeline.run(how='full')['status'] == 'YELLOW'
    name = store.files_by_date()[D[4]][0]
    at = AppTest.from_file(str(PROJECT / 'app/streamlit_app.py'), default_timeout=60)
    at.session_state['auth_user'] = {'username': 'adm', 'name': 'Adm', 'role': 'admin'}
    at.session_state['goto'], at.session_state['daily_tab'] = 'daily', 'View / edit a day'
    at.session_state['view_day'] = at.session_state['view_day_opened'] = name
    drafts, real = lambda: auth.sessions.get(at.session_state['auth_token'])['drafts']['rows'], st.data_editor
    at.run()
    assert not at.exception, at.exception
    assert f'edit:{name}' not in drafts()                          # opening the day changes nothing
    full = dict(zip(HEADER.strip().split(','), line('P002', D[4]).strip().split(',')))

    def typed_in(df, **kw):
        real(df, **kw)
        out = df.copy()
        if 'delete' in out.columns:
            at_row = out.index[out['patient_id'] == 'P002'][0]
            for c, v in full.items():
                if c in out.columns:
                    out.loc[at_row, c] = '02/03/1971' if c == 'birth_date' else v
            out.loc[at_row, 'region'] = 'South'
        return out
    monkeypatch.setattr(st, 'data_editor', typed_in)
    at.run()
    assert not at.exception, at.exception
    raw = drafts()[f'edit:{name}']['raw']
    df, malformed = store.parse_csv(raw)
    assert not malformed and sorted(df['patient_id']) == ['P001', 'P002', 'P003']
    monkeypatch.setattr(approvals, 'today', lambda: '2099-01-01')  # entered on an earlier day: locked
    assert approvals.needs_approval('write_day', {'name': name, 'raw': raw})
    assert not approvals.needs_approval('write_day', {'name': name, 'raw': store.day_text(name)})
