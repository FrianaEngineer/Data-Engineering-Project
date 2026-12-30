# The "Query the database" page (Db.read_only in engineering/db.py): whatever is typed, nothing changes.
import pytest

import db
import store


@pytest.fixture
def con(app_db):
    with store.connect() as c:
        c.execute('CREATE TABLE keep_me(x INTEGER)')
        c.execute('INSERT INTO keep_me VALUES (1), (2)')
    with store.connect() as c:
        yield c


@pytest.mark.parametrize('sql', ['SELECT x FROM keep_me ORDER BY x', 'SELECT x FROM keep_me ORDER BY x;',
                                 "WITH t AS (SELECT x FROM keep_me) SELECT x FROM t WHERE 'a%b;c' LIKE 'a%' ORDER BY x",
                                 '-- a comment; with a semicolon\nSELECT x FROM keep_me ORDER BY x'])
def test_normal_queries_work(con, sql):
    assert con.read_only(sql)['x'].tolist() == [1, 2]


ATTACKS = ['DROP TABLE keep_me', 'DELETE FROM keep_me', 'INSERT INTO keep_me VALUES (3)', 'UPDATE keep_me SET x = 9',
           'COMMIT', 'ROLLBACK', 'COMMIT; DROP TABLE keep_me', 'SELECT 1; COMMIT; DROP TABLE keep_me',
           'ROLLBACK; DELETE FROM keep_me; SELECT 1', 'SELECT 1; SELECT 2', 'COMMIT;--\nDELETE FROM keep_me', '']
POSTGRES_ATTACKS = ['WITH d AS (DELETE FROM keep_me RETURNING x) SELECT * FROM d',
                    'EXPLAIN ANALYZE DELETE FROM keep_me',
                    'DO $$ BEGIN COMMIT; DELETE FROM keep_me; END $$',
                    'DO $$ BEGIN DELETE FROM keep_me; END $$',
                    'SET TRANSACTION READ WRITE', 'SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE',
                    "SELECT set_config('transaction_read_only', 'off', false)",
                    "SELECT set_config('transaction_read_only', 'off', true), "
                    "query_to_xml('DELETE FROM keep_me RETURNING x', true, true, '')",
                    'CREATE TEMP TABLE t AS SELECT 1; DROP TABLE keep_me', 'SELECT x INTO copied FROM keep_me']


@pytest.mark.parametrize('sql', ATTACKS + POSTGRES_ATTACKS)
def test_nothing_typed_can_change_data(con, sql):
    if sql in POSTGRES_ATTACKS and con.backend != 'postgres':
        pytest.skip('Postgres syntax')
    try:
        con.read_only(sql)
    except db.Error:
        pass
    with store.connect() as after:
        assert after.df('SELECT x FROM keep_me ORDER BY x')['x'].tolist() == [1, 2]
        assert not after.has_table('copied')
        if after.backend == 'postgres':
            assert after.one('SHOW transaction_read_only') == 'off'


def test_locks_and_long_queries_end(con):
    if con.backend != 'postgres':
        pytest.skip('Postgres only')
    con.read_only('SELECT pg_advisory_lock(987654)')
    with store.connect() as other:
        assert other.one('SELECT pg_try_advisory_lock(987654)')
    with pytest.raises(db.Error):
        con.read_only('SELECT pg_sleep(5)', seconds=1)
    assert con.read_only('SELECT x FROM keep_me')['x'].size == 2
