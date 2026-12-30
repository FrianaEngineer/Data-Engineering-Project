# The most recent 7 days of daily patient data, kept in Redis so the app reads them without a database query.
#   Which days   the 7 latest stored dates up to today. When every one of the last 7 calendar days has data that is
#                exactly those; a date with no data is skipped and an older one takes its place, so there are always 7.
#                No data means no file for that date, or a saved file in which no row names a patient
#                (fewer only while the database holds fewer). A day dated ahead of the clock joins on its own date.
#   Reset        the whole set is replaced once a day: the first read on a new date rebuilds it, and the day that
#                dropped out leaves Redis. `python engineering/recent_cache.py` does the same on demand or from cron.
#   Database     stays the only authoritative copy and keeps every day, these 7 included. Older days are only there.
#   Writes       daily_inputs.py clears the set before it changes a day and rebuilds it afterwards (writing(), below).
#   Off / down   with no REDIS_URL, or when Redis can't be reached, every read goes to the database as before.
# The full run, gates, approvals and core never read from here: they decide what is trusted, so they use the database. The
# quick check (quick_check.py) reads one thing from here: who was there on the day before a new one.
#
# In Redis, per database (<id> is a hash of the database's address, so a test never shares a set with the app):
#   patients:recent:<id>          hash: 'meta' -> {built_on, dates, empty, columns}, and one field per date -> {files, rows}
#   patients:recent:<id>:version  counts changes, so a rebuild that read the database before a change is thrown away
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import hashlib, json, sys, time

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db as dbmod

DAYS = 7
RETRY_SECONDS = 30       # after a failure Redis is left alone this long, so an outage doesn't slow every read
TIMEOUT_SECONDS = 1

_clients = {}            # REDIS_URL -> client
_down_until = 0.0
_fresh = set()           # keys this process knows are safe to read. Empty at start, so a restart always rebuilds:
                         # a change made while Redis was unreachable can't be served from it afterwards


def today():
    return datetime.now().date().isoformat()


def _client():
    url = dbmod.settings()['REDIS_URL']
    if not url or time.monotonic() < _down_until:
        return None
    if url not in _clients:
        import redis
        _clients[url] = redis.Redis.from_url(url, decode_responses=True, socket_timeout=TIMEOUT_SECONDS,
                                             socket_connect_timeout=TIMEOUT_SECONDS)
    return _clients[url]


def _failed():
    global _down_until
    _down_until = time.monotonic() + RETRY_SECONDS
    _fresh.clear()


def _key():
    import daily_inputs
    target = dbmod.settings()['DATABASE_URL'] if dbmod.backend() == 'postgres' else str(daily_inputs.DB_PATH)
    return 'patients:recent:' + hashlib.sha256(target.encode()).hexdigest()[:12]


def _errors():
    import redis
    return (redis.RedisError, OSError)


def clear():
    """Drop the set: what it holds may no longer match the database. A rebuild already under way is discarded."""
    client, key = _client(), _key()
    _fresh.discard(key)
    if client is None:
        return
    try:
        with client.pipeline() as p:
            p.incr(key + ':version')
            p.delete(key)
            p.execute()
    except _errors():
        _failed()


def latest_dates(con):
    """The 7 latest dates up to today with a patient in them, oldest first, from the database."""
    return sorted(r[0] for r in con.execute("SELECT DISTINCT batch_date FROM stored_rows WHERE batch_date <> 'MISSING' "
                                            "AND trim(patient_id) <> '' AND batch_date <= ? "
                                            f'ORDER BY batch_date DESC LIMIT {DAYS}', [today()]).fetchall())


def _load(con):
    """The 7 days from the database, as the hash's fields."""
    dates = latest_dates(con)
    # Days saved without a patient, between those: not held, so a range that includes one is read from the database.
    empty = [r[0] for r in con.execute("SELECT DISTINCT batch_date FROM day_files WHERE batch_date BETWEEN ? AND ?",
                                       [min(dates), today()]).fetchall() if r[0] not in dates] if dates else []
    days = {d: {'files': {}, 'rows': []} for d in dates}
    columns = con.columns('stored_rows')
    if dates:
        marks = ', '.join('?' * len(dates))
        for d, name, raw in con.execute(f'SELECT batch_date, file_name, raw_csv FROM day_files WHERE batch_date IN ({marks})',
                                        dates).fetchall():
            days[d]['files'][name] = raw
        at = columns.index('batch_date')
        for row in con.execute(f'SELECT * FROM stored_rows WHERE batch_date IN ({marks}) ORDER BY batch_date, row_num',
                               dates).fetchall():
            days[row[at]]['rows'].append(list(row))
    meta = {'built_on': today(), 'dates': dates, 'empty': sorted(empty), 'columns': columns}
    return {'meta': json.dumps(meta), **{d: json.dumps(v) for d, v in days.items()}}


def refresh():
    """Replace the set with the current 7 days. Returns its fields, or None when Redis is off or can't be reached."""
    client, key = _client(), _key()
    if client is None:
        return None
    import daily_inputs, redis
    try:
        with client.pipeline() as p:
            p.watch(key + ':version')         # a change from here on makes execute() fail
            with daily_inputs.connect(read_only=True) as con:
                fields = _load(con)
            p.multi()
            p.delete(key)
            p.hset(key, mapping=fields)
            p.execute()
    except redis.WatchError:                  # a day was changed meanwhile; whoever changed it rebuilds the set
        return None
    except _errors():
        _failed()
        return None
    except dbmod.Error:                       # the change that led here is already saved: don't report it as failed
        return None
    _fresh.add(key)
    return fields


def _fields():
    client, key = _client(), _key()
    if client is None:
        return None
    if key in _fresh:
        try:
            fields = client.hgetall(key)
        except _errors():
            _failed()
            return None
        if fields and json.loads(fields['meta'])['built_on'] == today():
            return fields
    return refresh()                          # the first read of this process or of a new day, or Redis lost the set


def dates():
    """The dates in Redis, oldest first ([] when Redis is off or can't be reached)."""
    fields = _fields()
    return json.loads(fields['meta'])['dates'] if fields else []


def rows(first, last):
    """stored_rows rows from first to last (YYYY-MM-DD), as SELECT * ordered by date and row number would give
    them, or None when Redis doesn't hold that whole range and the database has to be asked."""
    fields = _fields()
    if not fields:
        return None
    meta = json.loads(fields['meta'])
    # Between the oldest date held and the day the set was built, every stored day is in it except the empty ones.
    if (not meta['dates'] or first < meta['dates'][0] or last > meta['built_on']
            or any(first <= d <= last for d in meta['empty'])):
        return None
    found = [r for d in meta['dates'] if first <= d <= last for r in json.loads(fields[d])['rows']]
    return pd.DataFrame(found, columns=meta['columns'])


def text(name):
    """One day's raw CSV by its file name, or None when it isn't one of the 7."""
    fields = _fields()
    for d in json.loads(fields['meta'])['dates'] if fields else []:
        files = json.loads(fields[d])['files']
        if name in files:
            return files[name]
    return None


@contextmanager
def writing():
    """Around every change to the stored days: cleared before, so nobody reads the old rows once the change is in the
    database, and rebuilt after, also when the change failed part way."""
    clear()
    try:
        yield
    finally:
        clear()
        refresh()


if __name__ == '__main__':
    import daily_inputs
    if not dbmod.settings()['REDIS_URL']:
        sys.exit('REDIS_URL is not set (see 2_PROJECT/.env.example), so there is no cache to refresh.')
    daily_inputs.require_database()
    if refresh() is None:
        sys.exit('Redis could not be reached; the app reads from the database until it is back.')
    held = dates()
    print(f'{len(held)} day(s) in Redis: {", ".join(held) or "none stored yet"}')
