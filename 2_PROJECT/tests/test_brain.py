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
    "SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE patient_id = 'P004';",
    'WITH t AS (SELECT patient_id FROM gold_patients) SELECT COUNT(*) FROM t',
    'SELECT a.facility_id, f.facility_name FROM gold_decision_ready_admissions a '
    'JOIN gold_facilities f ON f.facility_id = a.facility_id',
    'SELECT EXTRACT(MONTH FROM CAST(admit_date AS DATE)) FROM gold_decision_ready_admissions',
])
def test_allowed_queries(sql):
    assert brain.check_sql(sql) == ''


@pytest.mark.parametrize('sql, why', [
    ('', 'no SQL'),
    ('DELETE FROM gold_patients', 'Only SELECT'),
    ('SELECT 1; DROP TABLE gold_patients', 'one statement'),
    ('WITH x AS (DELETE FROM gold_patients RETURNING *) SELECT * FROM x', 'change data'),
    ('SELECT * FROM daily_patients', 'outside the released gold'),
    ('SELECT * FROM core.patients', 'outside the released gold'),
    ('SELECT * FROM gold_patients JOIN pipeline_runs ON true', 'outside the released gold'),
    ("SELECT pg_read_file('/etc/passwd')", 'system tables or files'),
    ("SELECT * FROM '/etc/passwd'", 'system tables or files'),
    ("SELECT * FROM read_csv('x.csv')", 'system tables or files'),
    ("SELECT * FROM query('SELECT * FROM daily_patients')", 'system tables or files'),
    ('SELECT * FROM information_schema.tables', 'system tables or files'),
])
def test_refused_queries(sql, why):
    assert why in brain.check_sql(sql)
