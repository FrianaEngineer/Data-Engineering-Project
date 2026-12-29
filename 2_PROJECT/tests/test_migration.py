# engineering/migrate_to_postgres.py: a small DuckDB warehouse, made with the app's own functions, is copied to
# the Postgres test database (TEST_DATABASE_URL) exactly, and the core schema is built there from its days.
# Usage:  uv run pytest 2_PROJECT/tests/test_migration.py   (from the repo root)
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import store, daily_inputs, coverage_forms, coverage_cases
import db as dbmod
import migrate_to_postgres
from conftest import TEST_URL, postgres_reachable

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
PDF = b'%PDF-1.4\n%test form\n'
REC = {'username': 'reception', 'name': 'Demo Receptionist', 'role': 'receptionist'}


def snapshot():
    """Everything the app reads, from whichever backend is active."""
    with store.connect() as con:
        return {t: sorted(map(repr, con.rows(f'SELECT * FROM {t}')))
                for t in ('day_files', 'daily_patients', 'stored_rows', 'ingest_log', 'pipeline_runs', 'archived_days',
                          'app_settings', 'notifications')} | {
            'cases': con.rows(f'SELECT {coverage_cases.COLUMNS} FROM coverage_cases'), 'pdf': coverage_forms.pdf('CASE_P001_2026-11-02'), 'gold': con.df('SELECT * FROM gold_patients').to_dict('list')}


def test_migration_copies_every_table_and_builds_the_core(tmp_path, monkeypatch):
    if not postgres_reachable():
        pytest.skip('Postgres test database not reachable')
    monkeypatch.setattr(daily_inputs, 'DB_PATH', tmp_path / 'warehouse.duckdb')
    with dbmod.connect('postgres', url=TEST_URL) as con:
        con.execute('DROP SCHEMA IF EXISTS app CASCADE; DROP SCHEMA IF EXISTS core CASCADE')
    dbmod.forget_schemas()
    # A DuckDB warehouse, as the app makes it.
    store.save_day(HEADER + 'P001,1958-04-02,F,South,Medicare,F001,Emergency,2026-11-01\n', '2026-11-01', 'test')
    store.save_day(HEADER + 'P001,1958-04-02,F,South,Commercial,F001,Emergency,2026-11-02\n', '2026-11-02', 'test')
    change = {'patient_id': 'P001', 'old_value': 'Medicare', 'new_value': 'Commercial', 'old_value_last_seen': '2026-11-01',
              'changed_on': '2026-11-02'}
    coverage_cases.submit(change, coverage_forms.check(change, 'form.pdf', PDF), REC)
    store.save_run({'run_id': 'R1', 'started_at': '2026-11-02T08:00:00', 'status': 'GREEN', 'released': True,
                    'day_files': dict(store.query('SELECT batch_date, sha256 FROM day_files').values.tolist()),
                    'review': {'held_rows': []}})   # the core takes what this released run let through
    store.publish('R1', {'patients': pd.DataFrame({'patient_id': ['P001'], 'age': [68], 'score': [0.5]})})
    before = snapshot()

    monkeypatch.setattr(sys, 'argv', ['migrate_to_postgres.py', '--source', str(daily_inputs.DB_PATH)])
    migrate_to_postgres.main()
    monkeypatch.setenv('DB_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', TEST_URL)
    dbmod.forget_schemas()
    assert snapshot() == before
    with dbmod.connect('postgres', url=TEST_URL) as con:
        assert con.one('SELECT count(*) FROM core.daily_rows') == 2
        assert con.rows("SELECT kind, stage FROM core.review_items") == [('entry_error', 'identity')]   # not verified yet

    with pytest.raises(SystemExit, match='already have rows'):   # a second run refuses without --replace
        migrate_to_postgres.main()
