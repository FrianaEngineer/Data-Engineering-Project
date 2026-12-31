# Shared test setup. Tests never touch the project's own databases, whatever 2_PROJECT/.env says:
#   every test starts on DuckDB with DATABASE_URL pointed at the test database (TEST_DATABASE_URL), and
#   app_db runs a test once per backend: a temporary DuckDB file, then de_project_test on Postgres (its app and
#   core schemas dropped first; skipped when it can't be reached).
from pathlib import Path
import sys

import pytest

for folder in ('evaluation', 'engineering/maintenance', 'engineering', 'app'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / folder))
import db as dbmod

TEST_URL = dbmod.settings()['TEST_DATABASE_URL']


def postgres_reachable():
    try:
        import psycopg
        psycopg.connect(TEST_URL, connect_timeout=2).close()
        return True
    except Exception:
        return False


@pytest.fixture(autouse=True)
def _never_the_real_databases(monkeypatch):
    monkeypatch.setenv('DB_BACKEND', 'duckdb')
    monkeypatch.setenv('DATABASE_URL', TEST_URL)
    monkeypatch.setenv('REDIS_URL', '')     # tests/test_recent_cache.py sets its own
    monkeypatch.setenv('DUCKDB_PATH', '/nonexistent/use-app_db-or-a-tmp_path.duckdb')


@pytest.fixture(params=['duckdb', 'postgres'])
def app_db(request, tmp_path, monkeypatch):
    import daily_inputs
    dbmod.forget_schemas()
    if request.param == 'postgres':
        if not postgres_reachable():
            pytest.skip('Postgres test database not reachable')
        monkeypatch.setenv('DB_BACKEND', 'postgres')
        with dbmod.connect('postgres', url=TEST_URL) as con:
            con.execute('DROP SCHEMA IF EXISTS app CASCADE; DROP SCHEMA IF EXISTS core CASCADE')
        dbmod.forget_schemas()
    else:
        monkeypatch.setattr(daily_inputs, 'DB_PATH', tmp_path / 'warehouse.duckdb')
    yield request.param
    dbmod.forget_schemas()
