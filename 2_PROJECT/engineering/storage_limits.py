# How long the app keeps things nothing uses any more. The app calls daily() when a page opens; it does its work once a day:
#   archived days    deleted DAYS_ARCHIVED days after they were archived (not by the day's own date). One that a pending
#                    request asks to restore waits until the request is decided. The versions of edited days stay for good:
#                    they are the only record of what a row said before, and the flags use them to confirm a fix.
#   run reports      after DAYS_REPORT days a run keeps a summary (KEPT): when it ran, its result, each step's result, and
#                    the days it checked with their fingerprints, which the flags compare with. The logs, the audit trail
#                    copy, the file changes and the review rows go. The latest run and the latest released one stay whole:
#                    the pages, the quick check and the core's rebuild read them.
# What was deleted is written to ingest_log.
from datetime import datetime, timedelta
import json

import storage_merge

DAYS_ARCHIVED = 7
DAYS_REPORT = 30
KEPT = ('run_id', 'started_at', 'finished_at', 'status', 'released', 'stopped_at', 'failed', 'skipped', 'day_files', 'gold')
KEPT_STEP = ('name', 'script', 'core', 'returncode', 'seconds', 'skipped')
SHORT = 'shortened_at'          # in a report that is down to its summary

_DONE = {}


def summary(record, now):
    return {**{k: record[k] for k in KEPT if k in record},
            'steps': [{k: s[k] for k in KEPT_STEP if k in s} for s in record.get('steps', [])],
            SHORT: now.isoformat(timespec='seconds')}


def _log(con, now, action, name, detail):
    con.execute('INSERT INTO ingest_log VALUES (?, ?, ?, ?)', [now, action, name, detail])


def apply(con, now=None):
    """(archived days deleted, run reports shortened)"""
    now = now or datetime.now()
    with con.transaction():
        storage_merge._begin(con)       # one app process at a time
        asked = [p or '' for p, in con.rows("SELECT payload FROM change_requests WHERE status = 'pending'")]
        old = [r for r in con.rows("SELECT archive_id, file_name, batch_date, archived_at FROM archived_days "
                                   "WHERE kind = 'archived' AND archived_at < ? ORDER BY archived_at",
                                   [now - timedelta(days=DAYS_ARCHIVED)]) if not any(r[0] in p for p in asked)]
        for archive_id, name, date, at in old:
            con.execute('DELETE FROM archived_days WHERE archive_id = ?', [archive_id])
            _log(con, now, 'archived day deleted', name, f'{date}, archived {str(at)[:16]}; kept {DAYS_ARCHIVED} days')
        runs = con.rows('SELECT run_id, record FROM pipeline_runs WHERE started_at < ? AND record IS NOT NULL AND '
                        'strpos(record, ?) = 0 AND run_id NOT IN (SELECT run_id FROM (SELECT run_id FROM pipeline_runs '
                        'ORDER BY started_at DESC LIMIT 1) a UNION ALL SELECT run_id FROM (SELECT run_id FROM pipeline_runs '
                        'WHERE released ORDER BY started_at DESC LIMIT 1) b)', [now - timedelta(days=DAYS_REPORT), f'"{SHORT}"'])
        con.executemany('UPDATE pipeline_runs SET record = ? WHERE run_id = ?',
                        [[json.dumps(summary(json.loads(record), now)), run_id] for run_id, record in runs])
        if runs:
            _log(con, now, 'run reports shortened', '', f'{len(runs)} report(s) older than {DAYS_REPORT} days are down to '
                                                        'a summary')
    return len(old), len(runs)


def daily(con):
    """apply(), the first time this process asks on a date."""
    key, today = (con.backend, con.target), datetime.now().date()
    if _DONE.get(key) != today:
        apply(con)
        _DONE[key] = today
