# brain.py without a model: reading the model's reply, and the safety checks every query must pass before it runs.
import pytest

import brain


def test_reads_json_reply():
    assert brain.read_reply('{"sql": "SELECT 1", "explanation": "one"}') == ('SELECT 1', 'one')


def test_reads_json_wrapped_in_text_or_fences():
    assert brain.read_reply('Here you go:\n```json\n{"sql": "SELECT 2"}\n```')[0] == 'SELECT 2'


def test_reads_bare_sql_when_there_is_no_json():
    assert brain.read_reply('```sql\nSELECT COUNT(*) FROM gold_patients\n```')[0] == 'SELECT COUNT(*) FROM gold_patients'
    assert brain.read_reply('SELECT 3')[0] == 'SELECT 3'
    assert brain.read_reply('I do not know') == ('', '')


def test_drops_sqlcoder_markers():
    assert brain.read_reply(' SELECT 4; [SQL]')[0] == 'SELECT 4;'
    assert brain.read_reply('SELECT 5; [QUESTION]')[0] == 'SELECT 5;'


@pytest.mark.parametrize('sql', [
    "SELECT COUNT(*) FROM core.admissions WHERE patient_id = 'P004';",
    'WITH t AS (SELECT patient_id FROM core.patients) SELECT COUNT(*) FROM t',
    'SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id',
    'SELECT COUNT(*) FROM admissions WHERE discharge_date IS NULL',
    'SELECT EXTRACT(MONTH FROM admit_date) FROM core.admissions',
    "SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes'",
])
def test_allowed_queries(sql):
    assert brain.check_sql(sql) == ''


@pytest.mark.parametrize('sql, why', [
    ('', 'no SQL'),
    ('DELETE FROM gold_patients', 'Only SELECT'),
    ('SELECT 1; DROP TABLE gold_patients', 'one statement'),
    ('WITH x AS (DELETE FROM gold_patients RETURNING *) SELECT * FROM x', 'change data'),
    ('SELECT * FROM gold_patients', 'outside the released data'),
    ('SELECT * FROM daily_patients', 'outside the released data'),
    ('SELECT * FROM core.daily_rows', 'outside the released data'),
    ('SELECT * FROM core.review_items', 'outside the released data'),
    ('SELECT * FROM core.patients JOIN pipeline_runs ON true', 'outside the released data'),
    ("SELECT pg_read_file('/etc/passwd')", 'system tables or files'),
    ("SELECT * FROM '/etc/passwd'", 'system tables or files'),
    ("SELECT * FROM read_csv('x.csv')", 'system tables or files'),
    ("SELECT * FROM query('SELECT * FROM daily_patients')", 'system tables or files'),
    ('SELECT * FROM information_schema.tables', 'system tables or files'),
])
def test_refused_queries(sql, why):
    assert why in brain.check_sql(sql)


# The page's rules describe the core tables; the earlier versions, in old_prompts.json, keep their gold ones.
def test_each_prompt_names_its_own_tables():
    import compare_models
    compare_models.add_old_prompts()
    now = brain.messages('q')[0]['content']
    assert 'TABLE core.admissions' in now and 'length_of_stay INTEGER' in now and 'gold_patients' not in now
    assert 'TABLE core.patients' in brain.messages('q', 'sqlcoder')[0]['content']
    for version in ('baseline', 'revised'):
        old = brain.messages('q', 'chat', version)[0]['content']
        assert 'TABLE gold_patients' in old and 'core.' not in old
    assert brain.check_sql('SELECT * FROM gold_patients', brain.PROMPTS['revised']['tables']) == ''


# The samples in the core rules are allowed queries, reach both models, and match the tested reference queries.
def test_samples_are_in_both_prompts():
    import json
    from pathlib import Path
    tested = {q['question']: q['reference_sql'][0]
              for q in json.loads((Path(__file__).parent / 'ask_questions_ids.json').read_text())['questions']}
    chat, coder = (brain.messages('q', style, 'core')[0]['content'] for style in ('chat', 'sqlcoder'))
    for question, sql in brain.EXAMPLES:
        assert brain.check_sql(sql) == '' and tested[question] == sql
        assert sql in chat and sql in coder
