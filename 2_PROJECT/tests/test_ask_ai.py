# ask_ai.py without a model: reading the model's reply, and the safety checks every query must pass before it runs.
import pytest

import ask_ai


def test_reads_json_reply():
    assert ask_ai.read_reply('{"sql": "SELECT 1", "explanation": "one"}') == ('SELECT 1', 'one')


def test_reads_json_wrapped_in_text_or_fences():
    assert ask_ai.read_reply('Here you go:\n```json\n{"sql": "SELECT 2"}\n```')[0] == 'SELECT 2'


def test_reads_bare_sql_when_there_is_no_json():
    assert ask_ai.read_reply('```sql\nSELECT COUNT(*) FROM gold_patients\n```')[0] == 'SELECT COUNT(*) FROM gold_patients'
    assert ask_ai.read_reply('SELECT 3')[0] == 'SELECT 3'
    assert ask_ai.read_reply('I do not know') == ('', '')


def test_drops_sqlcoder_markers():
    assert ask_ai.read_reply(' SELECT 4; [SQL]')[0] == 'SELECT 4;'
    assert ask_ai.read_reply('SELECT 5; [QUESTION]')[0] == 'SELECT 5;'


@pytest.mark.parametrize('sql', [
    "SELECT COUNT(*) FROM core.admissions WHERE patient_id = 'P004';",
    'WITH t AS (SELECT patient_id FROM core.patient_master) SELECT COUNT(*) FROM t',
    'SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patient_master p ON p.patient_id = a.patient_id',
    'SELECT COUNT(*) FROM admissions WHERE discharge_date IS NULL',
    'SELECT EXTRACT(MONTH FROM admit_date) FROM core.admissions',
    "SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes'",
])
def test_allowed_queries(sql):
    assert ask_ai.check_sql(sql) == ''


@pytest.mark.parametrize('sql, why', [
    ('', 'no SQL'),
    ('DELETE FROM gold_patients', 'Only SELECT'),
    ('SELECT 1; DROP TABLE gold_patients', 'one statement'),
    ('WITH x AS (DELETE FROM gold_patients RETURNING *) SELECT * FROM x', 'change data'),
    ('SELECT * FROM gold_patients', 'outside the released data'),
    ('SELECT * FROM daily_patients', 'outside the released data'),
    ('SELECT * FROM core.daily_rows', 'outside the released data'),
    ('SELECT * FROM core.review_items', 'outside the released data'),
    ('SELECT * FROM core.patient_master JOIN pipeline_runs ON true', 'outside the released data'),
    ("SELECT pg_read_file('/etc/passwd')", 'system tables or files'),
    ("SELECT * FROM '/etc/passwd'", 'system tables or files'),
    ("SELECT * FROM read_csv('x.csv')", 'system tables or files'),
    ("SELECT * FROM query('SELECT * FROM daily_patients')", 'system tables or files'),
    ('SELECT EXTRACT(YEAR FROM (SELECT max(extract_date) FROM core.daily_rows))', 'outside the released data'),
    ('SELECT * FROM information_schema.tables', 'system tables or files'),
])
def test_refused_queries(sql, why):
    assert why in ask_ai.check_sql(sql)


# Birth date minus a later date runs, but gives negative ages, so it is refused however it is written.
CORE = ' FROM core.admissions a JOIN core.patient_master p ON p.patient_id = a.patient_id'


@pytest.mark.parametrize('age', [
    "AVG(EXTRACT(YEAR FROM AGE(p.birth_date, '2026-11-01'::date)))",   # what qwen3:14b wrote
    'AGE(CAST(p.birth_date AS DATE), CURRENT_DATE)',
    'EXTRACT(YEAR FROM p.birth_date) - EXTRACT(YEAR FROM a.admit_date)',
    "DATE_PART('year', p.birth_date) - DATE_PART('year', a.admit_date)",
    '(p.birth_date - a.admit_date) / 365',
    '(p.birth_date::date - CURRENT_DATE) / 365',
    'CAST(p.birth_date AS DATE) - a.admit_date',
    "DATE_DIFF('year', a.admit_date, p.birth_date)",
])
def test_refuses_reversed_age(age):
    assert 'age backwards' in ask_ai.check_sql(f'SELECT {age}{CORE}')


@pytest.mark.parametrize('age', [
    'EXTRACT(YEAR FROM AGE(a.admit_date, p.birth_date))',
    "EXTRACT(YEAR FROM AGE('2026-11-01'::date, p.birth_date))",
    'EXTRACT(YEAR FROM AGE(p.birth_date))',
    'EXTRACT(YEAR FROM a.admit_date) - EXTRACT(YEAR FROM p.birth_date)',
    'EXTRACT(YEAR FROM a.admit_date) - EXTRACT(YEAR FROM p.birth_date) - CASE WHEN true THEN 1 ELSE 0 END',
    '(a.admit_date - p.birth_date) / 365',
    "DATE_DIFF('year', p.birth_date, a.admit_date)",
    "p.birth_date - INTERVAL '1 day'",
    'p.birth_date -- the date of birth\n',
])
def test_allows_right_way_round_age(age):
    assert ask_ai.check_sql(f'SELECT {age}{CORE}') == ''


def test_both_models_get_the_age_rule():
    for style in ('chat', 'sqlcoder'):
        assert 'the later date' in ask_ai.messages('q', style)[0]['content']


# The page's rules describe the core tables; the earlier versions, in evaluation/old_prompts.json, keep their gold ones.
def test_each_prompt_names_its_own_tables():
    import compare_models
    compare_models.add_old_prompts()
    now = ask_ai.messages('q')[0]['content']
    assert 'TABLE core.admissions' in now and 'length_of_stay INTEGER' in now and 'gold_patients' not in now
    assert 'TABLE core.patient_master' in ask_ai.messages('q', 'sqlcoder')[0]['content']
    for version in ('baseline', 'revised'):
        old = ask_ai.messages('q', 'chat', version)[0]['content']
        assert 'TABLE gold_patients' in old and 'core.' not in old
    assert ask_ai.check_sql('SELECT * FROM gold_patients', ask_ai.PROMPTS['revised']['tables']) == ''


# The samples in the core rules are allowed queries, reach both models, and match the tested reference queries.
def test_samples_are_in_both_prompts():
    import json
    from pathlib import Path
    tested = {q['question']: q['reference_sql'][0]
              for q in json.loads((Path(__file__).parents[1] / 'evaluation/ask_questions_ids.json').read_text())['questions']}
    chat, coder = (ask_ai.messages('q', style, 'core')[0]['content'] for style in ('chat', 'sqlcoder'))
    for question, sql in ask_ai.EXAMPLES:
        assert ask_ai.check_sql(sql) == '' and tested[question] == sql
        assert sql in chat and sql in coder


# Both models are told which dates the data covers, so a month without a year isn't read as another year.
def test_dates_come_from_the_data(monkeypatch):
    import pandas as pd
    monkeypatch.setattr(ask_ai, 'run_sql', lambda sql: pd.DataFrame([{'first': '2026-10-01', 'last': '2027-01-16'}]))
    for style in ('chat', 'sqlcoder'):
        text = ask_ai.messages('q', style)[0]['content']
        assert 'Admissions run from 2026-10-01 to 2027-01-16' in text and 'January is 2027-01' in text


def test_no_dates_line_without_admissions(monkeypatch):
    import pandas as pd
    monkeypatch.setattr(ask_ai, 'run_sql', lambda sql: pd.DataFrame([{'first': None, 'last': None}]))
    assert ask_ai.dates_text() == ''
    assert 'Admissions run from' not in ask_ai.messages('q')[0]['content']
