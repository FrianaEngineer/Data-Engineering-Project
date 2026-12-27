# Postgres connections are kept and reused (engineering/db.py), and a reused one must behave like a new one.
import threading

import pytest

import db
from conftest import TEST_URL, postgres_reachable

pytestmark = pytest.mark.skipif(not postgres_reachable(), reason='Postgres test database not reachable')


def pid(con):
    return con.one('SELECT pg_backend_pid()')


@pytest.fixture(autouse=True)
def _start_with_none_kept():
    def empty():
        for raw, _ in db._IDLE.pop(TEST_URL, []):
            raw.close()
    empty()
    yield
    empty()


def test_a_closed_connection_is_reused():
    with db.connect('postgres', url=TEST_URL) as a:
        first = pid(a)
    with db.connect('postgres', url=TEST_URL) as b:
        assert pid(b) == first


def test_open_connections_are_never_shared():
    with db.connect('postgres', url=TEST_URL) as a, db.connect('postgres', url=TEST_URL) as b:
        assert pid(a) != pid(b)


def test_settings_and_temporary_tables_dont_carry_over():
    with db.connect('postgres', url=TEST_URL) as a:
        first, path = pid(a), a.one('SHOW search_path')
        a.execute("SET search_path = pg_catalog")
        a.execute("SET statement_timeout = '1s'")
        a.execute('CREATE TEMP TABLE left_over(x int)')
    with db.connect('postgres', url=TEST_URL) as b:
        assert pid(b) == first and b.one('SHOW search_path') == path and b.one('SHOW statement_timeout') == '0'
        assert b.one("SELECT to_regclass('pg_temp.left_over')") is None


def test_an_unfinished_transaction_is_rolled_back():
    with db.connect('postgres', url=TEST_URL) as a:
        a.execute('BEGIN')
        a.execute('CREATE TABLE public.zz_unfinished(x int)')
    with db.connect('postgres', url=TEST_URL) as b:
        assert b.one("SELECT to_regclass('public.zz_unfinished')") is None


def test_a_connection_the_server_dropped_is_replaced():
    with db.connect('postgres', url=TEST_URL) as a:
        first = pid(a)
    with db.connect('postgres', url=TEST_URL) as b, db.connect('postgres', url=TEST_URL) as c:
        assert pid(b) == first
        victim = pid(c)
        b.close()
        c.execute('SELECT pg_terminate_backend(?)', [first])
    with db.connect('postgres', url=TEST_URL) as d, db.connect('postgres', url=TEST_URL) as e:
        assert first not in (pid(d), pid(e)) and victim in (pid(d), pid(e))


def test_an_old_connection_is_replaced(monkeypatch):
    with db.connect('postgres', url=TEST_URL) as a:
        first = pid(a)
    monkeypatch.setattr(db, 'MAX_IDLE_SECONDS', -1)
    with db.connect('postgres', url=TEST_URL) as b:
        assert pid(b) != first


def test_many_users_at_once():
    wrong = []

    def visit(n):
        try:
            for _ in range(20):
                with db.connect('postgres', url=TEST_URL) as con:
                    if con.one('SELECT CAST(? AS INTEGER)', [n]) != n:
                        wrong.append(n)
        except Exception as e:
            wrong.append(e)
    threads = [threading.Thread(target=visit, args=(n,)) for n in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wrong == [] and len(db._IDLE[TEST_URL]) <= db.MAX_IDLE
