# The time period at the top of every page (app/period.py), and how the change report and Ask the data keep to it.
# Usage:  uv run pytest 2_PROJECT/tests/test_period.py   (from the repo root)
from datetime import date
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import ask_rules, ask_ai, changes, daily_inputs, period, store

STORED = ['2026-11-28', '2026-11-30', '2026-12-01', '2026-12-09']


@pytest.mark.parametrize('choice, first, last, day', [
    ('Today', '2026-12-10', '2026-12-10', '2026-12-10'),          # nothing stored today: the date itself
    ('Last 7 days', '2026-12-04', '2026-12-10', '2026-12-09'),
    ('This month', '2026-12-01', '2026-12-10', '2026-12-09'),
    (period.ALL, '2026-11-28', '2026-12-09', '2026-12-09'),
])
def test_each_choice(choice, first, last, day):
    p = period.make(choice, STORED, '2026-12-10')
    assert (p.first, p.last, p.day) == (first, last, day)


def test_picked_dates_and_no_stored_days():
    p = period.make(period.CUSTOM, STORED, '2026-12-10', (date(2026, 11, 29), date(2026, 12, 1)))
    assert (p.first, p.last, p.days) == ('2026-11-29', '2026-12-01', ('2026-11-30', '2026-12-01'))
    assert period.make(period.ALL, [], '2026-12-10').day == '2026-12-10'


def test_last_7_days_reaches_back_past_empty_days():
    recent = ['2026-11-20', '2026-11-28', '2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-05']
    p = period.make('Last 7 days', ['2026-11-01'] + recent + ['2026-12-09'], '2026-12-10', recent=recent)
    assert (p.first, p.last, p.day, list(p.days)) == ('2026-11-20', '2026-12-10', '2026-12-05', recent)
    few = period.make('Last 7 days', ['2026-12-09'], '2026-12-10', recent=['2026-12-09'])
    assert (few.first, few.days) == ('2026-12-04', ('2026-12-09',))


def test_rows_keep_both_ends_times_and_values_that_are_not_dates():
    p = period.make('Last 7 days', STORED, '2026-12-10')
    df = pd.DataFrame({'d': ['2026-12-03', '2026-12-04', '2026-12-10 23:59:00', '2026-12-11', 'all days', '', None]})
    assert p.rows(df, 'd').index.tolist() == [1, 2, 4, 5, 6]
    assert len(period.make(period.ALL, STORED, '2026-12-10').rows(df, 'd')) == 7


HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'


def test_change_report_finds_the_change_on_the_first_day_of_the_period(app_db):
    for d, cov in [('2026-12-01', 'Medicare'), ('2026-12-02', 'Medicaid'), ('2026-12-03', 'Commercial')]:
        daily_inputs.save_day(f'{HEADER}P001,1950-01-01,M,South,{cov},F001,Emergency,{d}\n', d, 'test')
    p = period.make('Today', ['2026-12-02'], '2026-12-02')
    df = changes.build(None, ['coverage_type'], trusted_only=False, period=p)
    assert df[['old_value', 'new_value', 'field_changes']].values.tolist() == [['Medicare', 'Medicaid', 1]]
    assert len(changes.build(None, ['coverage_type'], trusted_only=False)) == 2


def test_latest_run_in_a_period(app_db):
    with store.connect() as con:
        for rid, at in [('A', '2026-12-01 23:30:00'), ('B', '2026-12-05 08:00:00')]:
            con.execute('INSERT INTO pipeline_runs (run_id, started_at, status, released, record) VALUES (?, ?, ?, ?, ?)',
                        [rid, at, 'GREEN', True, f'{{"run_id": "{rid}"}}'])
    assert store.latest_run()['run_id'] == 'B'
    assert store.latest_run('2026-12-01', '2026-12-01')['run_id'] == 'A'
    assert store.latest_run('2026-12-02', '2026-12-04') is None


@pytest.fixture
def core(app_db):
    with store.connect() as con:
        for pid, cov in (('P001', 'Medicare'), ('P002', 'Medicaid')):
            con.execute("INSERT INTO core.patient_master (patient_id, birth_date, sex, region, coverage_type, source_run_id) "
                        "VALUES (?, DATE '1980-01-01', 'F', 'South', ?, 'R')", [pid, cov])
        con.execute("INSERT INTO core.facilities VALUES ('F001', 'North', 'R')")
        for aid, pid, admit, left in (('A001', 'P001', '2026-11-28', '2026-11-29'), ('A002', 'P001', '2026-12-05', None),
                                      ('A003', 'P002', '2026-11-30', None)):
            con.execute("INSERT INTO core.admissions (admission_id, patient_id, facility_id, admit_date, discharge_date, "
                        "admission_type, source_run_id) VALUES (?, ?, 'F001', ?, ?, 'Elective', 'R')", [aid, pid, admit, left])


@pytest.mark.parametrize('sql, everything, week', [
    ('SELECT COUNT(*) FROM core.admissions', 3, 1),
    ('SELECT COUNT(*) FROM admissions;', 3, 1),
    ('SELECT COUNT(*) FROM core.patient_master', 2, 1),
    ('SELECT COUNT(DISTINCT core.patient_master.patient_id) FROM core.patient_master JOIN core.admissions a '
     'ON a.patient_id = core.patient_master.patient_id', 2, 1),
    ('WITH t AS (SELECT patient_id FROM Core.Admissions) SELECT COUNT(*) FROM t', 3, 1),
])
def test_the_models_query_keeps_to_the_period(core, app_db, sql, everything, week):
    p = period.make('Last 7 days', STORED, '2026-12-10')
    if app_db == 'duckdb' and 'core.' not in sql.lower():
        pytest.skip('only Postgres finds a core table without "core."')
    assert ask_ai.run_sql(sql).iloc[0, 0] == everything
    assert ask_ai.run_sql(sql, period.make(period.ALL, STORED, '2026-12-10')).iloc[0, 0] == everything
    assert ask_ai.run_sql(sql, p).iloc[0, 0] == week


def test_an_answer_runs_again_on_a_new_period(core):
    out = {'sql': 'SELECT COUNT(*) FROM core.admissions', 'status': 'ok', 'error': '', 'rows': None}
    assert ask_ai.run_answer(out, period.make('Today', STORED, '2026-12-05'))['rows'].iloc[0, 0] == 1
    assert ask_ai.run_answer({**out, 'sql': 'SELECT nope FROM core.admissions'})['status'] == 'sql_error'


def test_built_in_answers_keep_to_the_period():
    adm = pd.DataFrame([['A1', 'P001', 'F001', '2026-11-28', 'Urgent', 'Medicare'],
                        ['A2', 'P002', 'F001', '2026-12-05', 'Elective', 'Medicaid']], columns=ask_rules.ADM_COLS)
    data = {'adm': adm, 'pat': pd.DataFrame({'patient_id': ['P001', 'P002'], 'coverage_type': ['Medicare', 'Medicaid']}),
            'fac': {'F001': 'North'}, 'run': {}}
    cut = ask_rules.in_period(data, period.make('Last 7 days', STORED, '2026-12-10'))
    assert ask_rules.answer('how many times has P001 been admitted', cut)['parts'][0]['fig'] == 0
    assert ask_rules.answer('how many times has P009 been admitted', cut)['kind'] == 'missing'
    assert ask_rules.answer('most common coverage type', cut)['parts'][0]['of'] == 'of 1 patients'
    nothing = ask_rules.in_period(data, period.make('Today', STORED, '2026-12-10'))
    assert all(ask_rules.answer(q, nothing)['kind'] in ('answer', 'missing') for q in ask_rules.SUGGESTED)
