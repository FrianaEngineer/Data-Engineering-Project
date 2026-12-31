# Moves the rows of five small tables into the tables they belong to, once per database, the first time the app
# opens a database made before the merge (daily_inputs._make_schema and store.connect call this):
#   day_file_versions     -> archived_days    (kind says whether a copy was 'archived' or 'edited')
#   flag_syncs            -> pipeline_runs    (the flag counts of each run)
#   flag_events           -> flags            (needs_review_at, times_reopened)
#   coverage_case_events  -> coverage_cases   (one dated column per step, and times_sent_back)
#   coverage_forms        -> coverage_cases   (latest_pdf: only the newest form of a case)
# Each merge is one transaction: if the copied rows don't add up, that merge is undone and an error is raised.
# The old tables are only read. They stay in the database, unused, until maintenance/drop_old_tables.py is run.
import json, re

OLD_TABLES = {'day_file_versions': 'archived_days', 'flag_syncs': 'pipeline_runs', 'flag_events': 'flags',
              'coverage_case_events': 'coverage_cases', 'coverage_forms': 'coverage_cases'}
HIGHEST_ID = 'highest_patient_id'      # app_settings: the highest patient number ever stored (daily_inputs.next_patient_id)
SENT_BACK = ('correction needed', 'unable to verify')

DAY_COLUMNS = [('kind', 'VARCHAR')]
RUN_COLUMNS = [('days_checked', 'INTEGER'), ('flags_synced_at', 'TIMESTAMP'), ('checks_complete', 'BOOLEAN'),
               ('checks_rerun', 'VARCHAR'), ('flags_found', 'INTEGER'), ('flags_opened', 'INTEGER'),
               ('flags_resolved', 'INTEGER'), ('flags_need_review', 'INTEGER')]
FLAG_COLUMNS = [('needs_review_at', 'TIMESTAMP'), ('resolved_by', 'VARCHAR'), ('times_reopened', 'INTEGER')]
CASE_COLUMNS = [('old_value_last_seen', 'VARCHAR'), ('sent_back_at', 'TIMESTAMP'), ('sent_back_by', 'VARCHAR'),
                ('sent_back_name', 'VARCHAR'), ('sent_back_decision', 'VARCHAR'), ('sent_back_reason', 'VARCHAR'),
                ('sent_back_notes', 'VARCHAR'), ('times_sent_back', 'INTEGER'), ('resubmitted_at', 'TIMESTAMP'),
                ('resubmitted_note', 'VARCHAR'), ('verified_at', 'TIMESTAMP'), ('verified_by', 'VARCHAR'),
                ('verified_name', 'VARCHAR'), ('rerun_at', 'TIMESTAMP'), ('rerun_result', 'VARCHAR'),
                ('cancelled_at', 'TIMESTAMP'), ('cancelled_name', 'VARCHAR'), ('latest_pdf', 'BLOB'),
                ('pdf_uploaded_at', 'TIMESTAMP'), ('pdf_file_name', 'VARCHAR'), ('pdf_size', 'INTEGER'),
                ('pdf_sha256', 'VARCHAR'), ('pdf_note', 'VARCHAR'), ('pdf_source', 'VARCHAR')]


def columns_sql(cols):
    return ', '.join(f'{c} {kind}' for c, kind in cols)


def _begin(con):
    # Two app processes can open the database at the same moment: the second waits here, then finds it done.
    if con.backend == 'postgres':
        con.execute("SELECT pg_advisory_xact_lock(hashtext('patients_storage_merge'))")


def _add(con, table, cols):
    for c, kind in cols:
        con.execute(con.ddl(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {c} {kind}'))


def _dicts(con, sql, params=()):
    cur = con.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _check(ok, what):
    if not ok:
        raise RuntimeError(f'Merging the tables stopped: {what}. Nothing was changed.')


def _update(con, table, key, value, changes):
    con.execute(f'UPDATE {table} SET {", ".join(f"{c} = ?" for c in changes)} WHERE {key} = ?', [*changes.values(), value])


def patient_numbers(text):
    return [int(n) for n in re.findall(r'(?m)^\s*P(\d+)\s*,', text or '')]


# Remember the highest patient number these texts hold, so it is never given out again, even after the day it was
# on is gone.
def remember_ids(con, texts):
    top = max((n for t in texts for n in patient_numbers(t)), default=0)
    if top > highest_id(con):
        con.execute('INSERT INTO app_settings (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET '
                    'value = excluded.value', [HIGHEST_ID, str(top)])


def highest_id(con):
    row = con.execute('SELECT value FROM app_settings WHERE name = ?', [HIGHEST_ID]).fetchone()
    return int(row[0]) if row else 0


# Forms were stored before cases existed. A database from then has no coverage_cases, so make it as it was before the
# merge: merge_cases then moves the forms in, as for any other old database.
def before_schema(con):
    if con.has_table('coverage_forms') and not con.has_table('coverage_cases'):
        con.execute('CREATE TABLE coverage_cases(case_id VARCHAR PRIMARY KEY, patient_id VARCHAR, old_value VARCHAR, '
                    'new_value VARCHAR, changed_on VARCHAR, status VARCHAR, multiple_changes BOOLEAN, change_count INTEGER, '
                    'created_by VARCHAR, created_name VARCHAR, created_role VARCHAR, created_at TIMESTAMP, '
                    'updated_at TIMESTAMP, request_id VARCHAR)')


def merge_days(con):
    with con.transaction():
        _begin(con)
        if con.has_column('archived_days', 'kind'):
            return
        before = con.one('SELECT count(*) FROM archived_days')
        _add(con, 'archived_days', DAY_COLUMNS)
        con.execute("UPDATE archived_days SET kind = 'archived'")
        old = _dicts(con, 'SELECT * FROM day_file_versions ORDER BY superseded_at') if con.has_table('day_file_versions') else []
        for n, v in enumerate(old, 1):
            con.execute('INSERT INTO archived_days (archive_id, file_name, day_number, batch_date, sha256, raw_csv, source, '
                        "ingested_at, archived_at, reason, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'edited')",
                        [f'version_{n}_{v["file_name"].removesuffix(".csv")}', v['file_name'], v['day_number'], v['batch_date'],
                         v['sha256'], v['raw_csv'], v['source'], v['ingested_at'], v['superseded_at'], v['superseded_by']])
        _check(con.one('SELECT count(*) FROM archived_days') == before + len(old), 'the number of kept days differs')
        remember_ids(con, [r[0] for t in ('day_files', 'archived_days') for r in con.rows(f'SELECT raw_csv FROM {t}')])


def merge_runs(con):
    with con.transaction():
        _begin(con)
        if con.has_column('pipeline_runs', 'flags_synced_at'):
            return
        _add(con, 'pipeline_runs', RUN_COLUMNS)
        for run_id, record in con.rows('SELECT run_id, record FROM pipeline_runs'):
            days = json.loads(record or '{}').get('day_files')
            if days is not None:
                _update(con, 'pipeline_runs', 'run_id', run_id, {'days_checked': len(days)})
        if not con.has_table('flag_syncs'):
            return
        for s in _dicts(con, 'SELECT s.* FROM flag_syncs s JOIN pipeline_runs r ON r.run_id = s.run_id'):
            _update(con, 'pipeline_runs', 'run_id', s['run_id'], {
                'flags_synced_at': s['synced_at'], 'checks_complete': s['complete'], 'checks_rerun': s.get('checked'),
                'flags_found': s['detected'], 'flags_opened': s['opened'], 'flags_resolved': s['resolved'],
                'flags_need_review': s.get('needs_review')})
        _check(con.one('SELECT count(*) FROM pipeline_runs WHERE flags_synced_at IS NOT NULL') ==
               con.one('SELECT count(*) FROM flag_syncs s JOIN pipeline_runs r ON r.run_id = s.run_id '
                       'WHERE s.synced_at IS NOT NULL'), 'the number of runs compared with the flags differs')


def merge_flags(con):
    with con.transaction():
        _begin(con)
        if con.has_column('flags', 'times_reopened'):
            return
        _add(con, 'flags', FLAG_COLUMNS)
        con.execute('UPDATE flags SET times_reopened = 0')
        if not con.has_table('flag_events'):
            return
        for fid, n in con.rows("SELECT flag_id, count(*) FROM flag_events WHERE event = 'reopened' GROUP BY flag_id"):
            _update(con, 'flags', 'flag_id', fid, {'times_reopened': n})
        for fid, at in con.rows("SELECT flag_id, max(event_at) FROM flag_events WHERE event = 'needs_review' GROUP BY flag_id"):
            _update(con, 'flags', 'flag_id', fid, {'needs_review_at': at})


# new_case_id: store.new_case_id. A form whose change never became a case gets a 'draft' case of its own, so its PDF
# is kept; a draft is not waiting for anyone and holds no rows.
def merge_cases(con, new_case_id):
    with con.transaction():
        _begin(con)
        if con.has_column('coverage_cases', 'submitted_by'):
            return
        for c in ('by', 'name', 'role', 'at'):
            con.execute(f'ALTER TABLE coverage_cases RENAME COLUMN created_{c} TO submitted_{c}')
        _add(con, 'coverage_cases', CASE_COLUMNS)
        con.execute('UPDATE coverage_cases SET times_sent_back = 0')
        events = _dicts(con, 'SELECT * FROM coverage_case_events ORDER BY event_at') if con.has_table('coverage_case_events') else []
        by_case = {}
        for e in events:
            by_case.setdefault(e['case_id'], []).append(e)
        for case_id, log in by_case.items():
            last = lambda *names: next((e for e in reversed(log) if e['event'] in names), None)
            back, again, ok = last(*SENT_BACK), last('resubmitted'), last('verified')
            rerun, gone = last('pipeline rerun', 'pipeline not rerun'), last('cancelled')
            new = {'times_sent_back': sum(e['event'] in SENT_BACK for e in log)}
            if back:
                new |= {'sent_back_at': back['event_at'], 'sent_back_by': back['actor'], 'sent_back_name': back['actor_name'],
                        'sent_back_decision': back['event'], 'sent_back_reason': back['reason'], 'sent_back_notes': back['detail']}
            if again:
                new |= {'resubmitted_at': again['event_at'], 'resubmitted_note': again['detail']}
            if ok:
                new |= {'verified_at': ok['event_at'], 'verified_by': ok['actor'], 'verified_name': ok['actor_name']}
            if rerun:
                new |= {'rerun_at': rerun['event_at'], 'rerun_result': rerun['detail']}
            if gone:
                new |= {'cancelled_at': gone['event_at'], 'cancelled_name': gone['actor_name']}
            _update(con, 'coverage_cases', 'case_id', case_id, new)
        if not con.has_table('coverage_forms'):
            return
        key = lambda r: (r['patient_id'], r['old_value'], r['new_value'], r['changed_on'])
        of_change = {key(c): c['case_id'] for c in _dicts(con, 'SELECT * FROM coverage_cases ORDER BY submitted_at')}
        of_form = {e['form_id']: e['case_id'] for e in events if e['form_id']}
        forms = _dicts(con, 'SELECT * FROM coverage_forms ORDER BY uploaded_at')
        for f in forms:                              # oldest first, so the newest is the one that stays
            case_id = of_form.get(f['form_id']) or of_change.get(key(f))
            if not case_id:
                case_id = of_change[key(f)] = new_case_id(con, f['patient_id'], f['changed_on'])
                con.execute("INSERT INTO coverage_cases (case_id, patient_id, old_value, new_value, changed_on, status, "
                            "multiple_changes, change_count, submitted_at, updated_at, times_sent_back) "
                            "VALUES (?, ?, ?, ?, ?, 'draft', false, 1, ?, ?, 0)", [case_id, *key(f), f['uploaded_at'], f['uploaded_at']])
            new = {'latest_pdf': f['pdf'], 'pdf_uploaded_at': f['uploaded_at'], 'pdf_file_name': f['file_name'],
                   'pdf_size': f['size_bytes'], 'pdf_note': f['note'], 'pdf_source': f['source'],
                   'old_value_last_seen': f['old_value_last_seen']}
            if not (f['note'] or '').startswith('Section 5:'):       # the last file sent, not a verifier's copy of it
                new['pdf_sha256'] = f['sha256']
            _update(con, 'coverage_cases', 'case_id', case_id, new)
        newest = {}
        for f in forms:
            newest[of_form.get(f['form_id']) or of_change[key(f)]] = bytes(f['pdf'] or b'')
        stored = {c: bytes(p or b'') for c, p in con.rows('SELECT case_id, latest_pdf FROM coverage_cases WHERE pdf_uploaded_at IS NOT NULL')}
        _check(stored == newest, 'a stored form differs')


def merge_app(con, new_case_id):
    merge_runs(con)
    merge_flags(con)
    merge_cases(con, new_case_id)
