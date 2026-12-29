# The last 7 days in Redis (engineering/recent_cache.py): which days are held, the daily reset, staying in step with
# changes, and falling back to the database. Redis is fakeredis, in memory; the database is each backend in turn.
import json
from datetime import date, timedelta

import fakeredis
import pandas as pd
import pytest

import daily_inputs, recent_cache, store

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
TODAY = '2026-12-29'


def day(n):
    return (date.fromisoformat(TODAY) - timedelta(days=n)).isoformat()


def csv(d, *patients, region='South'):
    return HEADER + ''.join(f'{p},1958-04-02,F,{region},Medicare,F001,Emergency,{d}\n' for p in patients)


def add(*dates):
    for d in dates:
        daily_inputs.save_day(csv(d, 'P001', 'P002'), d, 'test', renumber=True)


@pytest.fixture(autouse=True)
def server(app_db, monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    monkeypatch.setenv('REDIS_URL', 'redis://fake')
    monkeypatch.setattr(recent_cache, '_clients', {'redis://fake': client})
    monkeypatch.setattr(recent_cache, '_down_until', 0.0)
    monkeypatch.setattr(recent_cache, '_fresh', set())
    monkeypatch.setattr(recent_cache, 'today', lambda: TODAY)
    server.client = client
    return server


@pytest.fixture
def no_database(monkeypatch):
    """Call it to make any later database read fail."""
    def refuse(*a, **k):
        raise AssertionError('read the database')
    return lambda: monkeypatch.setattr(daily_inputs, 'connect', refuse)


def in_redis(server):
    return sorted(f for f in server.client.hkeys(recent_cache._key()) if f != 'meta')


def test_the_last_7_calendar_days_when_all_have_data(server):
    add(*[day(n) for n in range(9, -1, -1)])
    assert in_redis(server) == [day(n) for n in range(6, -1, -1)]
    assert len(daily_inputs.days()) == 10           # nothing left the database


def test_dates_without_data_are_replaced_by_older_ones(server):
    stored = [day(n) for n in (40, 30, 20, 12, 11, 10, 9, 3, 1)]
    add(*stored)
    assert in_redis(server) == stored[-7:]


def test_nothing_added_lately_keeps_the_last_7_with_data(server, monkeypatch):
    add(*[day(n) for n in range(8, -1, -1)])
    monkeypatch.setattr(recent_cache, 'today', lambda: '2027-03-01')
    assert recent_cache.dates() == [day(n) for n in range(6, -1, -1)]


def test_resets_on_a_new_day(server, monkeypatch):
    add(*[day(n) for n in range(7, -2, -1)])        # up to tomorrow, which isn't held yet
    assert in_redis(server) == [day(n) for n in range(6, -1, -1)]
    monkeypatch.setattr(recent_cache, 'today', lambda: day(-1))
    store.day_rows(day(0), day(0))
    assert in_redis(server) == [day(n) for n in range(5, -2, -1)]
    assert json.loads(server.client.hget(recent_cache._key(), 'meta'))['built_on'] == day(-1)


def test_recent_days_are_read_without_the_database_and_match_it(no_database):
    add(*[day(n) for n in range(9, -1, -1)])
    name = daily_inputs.files_by_date()[day(2)][0]
    rows = store.query('SELECT * FROM daily_patients WHERE batch_date BETWEEN ? AND ? ORDER BY batch_date, row_num',
                       [day(6), day(0)])
    raw = daily_inputs.text(name)
    no_database()
    cached = store.day_rows(day(6), day(0))
    pd.testing.assert_frame_equal(cached, rows, check_dtype=False)     # DuckDB's own integers are 32-bit
    assert store.day_text(name) == raw


def test_older_days_come_from_the_database():
    add(*[day(n) for n in range(9, -1, -1)])
    assert recent_cache.rows(day(9), day(0)) is None and recent_cache.rows(day(0), day(-1)) is None
    assert sorted(set(store.day_rows(day(9), day(0))['batch_date'])) == [day(n) for n in range(9, -1, -1)]
    old = daily_inputs.files_by_date()[day(9)][0]
    assert recent_cache.text(old) is None and store.day_text(old) == daily_inputs.text(old)


def test_every_kind_of_change_shows_at_once(server):
    add(*[day(n) for n in range(8, -1, -1)])
    name = daily_inputs.files_by_date()[day(0)][0]
    daily_inputs.write_day(name, csv(day(0), 'P001', region='West'), 'edit')
    assert store.day_rows(day(0), day(0))[['patient_id', 'region']].values.tolist() == [['P001', 'West']]
    archive_id = daily_inputs.archive_day(name, 'test')
    assert in_redis(server) == [day(n) for n in range(7, 0, -1)]
    daily_inputs.restore_day(archive_id)
    assert in_redis(server) == [day(n) for n in range(6, -1, -1)]
    add(day(20))                                    # before day 1: every day is renamed
    new = daily_inputs.files_by_date()[day(0)][0]
    assert new != name and recent_cache.text(new) and recent_cache.text(name) is None


def test_a_rebuild_overtaken_by_a_change_is_discarded(server, monkeypatch):
    add(day(1), day(0))
    load = recent_cache._load

    def overtaken(con):
        fields = load(con)
        fakeredis.FakeRedis(server=server).incr(recent_cache._key() + ':version')   # another process changed a day
        return fields
    monkeypatch.setattr(recent_cache, '_load', overtaken)
    recent_cache.clear()
    assert recent_cache.refresh() is None and in_redis(server) == []


def test_redis_down_falls_back_and_never_serves_what_it_missed(server, monkeypatch):
    add(*[day(n) for n in range(6, -1, -1)])
    name = daily_inputs.files_by_date()[day(0)][0]
    server.connected = False
    daily_inputs.write_day(name, csv(day(0), 'P009'), 'edit')          # Redis still holds P001 and P002
    assert store.day_rows(day(0), day(0))['patient_id'].tolist() == ['P009']
    server.connected = True
    monkeypatch.setattr(recent_cache, '_down_until', 0.0)              # the wait is over
    assert store.day_rows(day(0), day(0))['patient_id'].tolist() == ['P009']
    assert recent_cache.rows(day(0), day(0))['patient_id'].tolist() == ['P009']


def test_a_restart_rebuilds_instead_of_trusting_redis(server, monkeypatch):
    add(day(0))
    with daily_inputs.connect() as con:                                # changed behind the cache's back
        con.execute("UPDATE daily_patients SET region = 'West'")
    monkeypatch.setattr(recent_cache, '_fresh', set())
    assert set(store.day_rows(day(0), day(0))['region']) == {'West'}


def test_off_without_a_url(server, monkeypatch):
    monkeypatch.setenv('REDIS_URL', '')
    add(day(0))
    assert recent_cache.dates() == [] and server.client.keys() == []
    assert len(store.day_rows(day(0), day(0))) == 2


def test_an_empty_database():
    assert recent_cache.dates() == [] and store.day_rows(day(6), day(0)).empty


def test_a_failed_rebuild_does_not_fail_the_save(server, monkeypatch):
    add(day(1))
    def broken(con):
        raise daily_inputs.duckdb.Error('gone')
    monkeypatch.setattr(recent_cache, '_load', broken)
    add(day(0))
    assert daily_inputs.has_day('day2_patients.csv') and in_redis(server) == []


def test_a_saved_day_without_patients_takes_no_place(server):
    add(*[day(n) for n in range(9, -1, -1)])
    name = daily_inputs.files_by_date()[day(2)][0]
    daily_inputs.write_day(name, csv(day(2), ''), 'edit')              # one row, no patient_id
    assert in_redis(server) == [day(n) for n in (7, 6, 5, 4, 3, 1, 0)]
    assert len(store.day_rows(day(3), day(1))) == 5                    # the blank row still shows, from the database
    assert recent_cache.rows(day(3), day(1)) is None and len(recent_cache.rows(day(1), day(0))) == 4
    assert store.day_text(name) == daily_inputs.text(name)


def test_recent_dates_are_the_same_with_and_without_redis(server, monkeypatch):
    add(*[day(n) for n in (30, 20, 12, 11, 10, 9, 3, 1)])
    held = store.recent_dates()
    monkeypatch.setenv('REDIS_URL', '')
    assert held == store.recent_dates() == [day(n) for n in (20, 12, 11, 10, 9, 3, 1)]
