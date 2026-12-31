# The worked-out columns of core.patient_master (one row per patient, db/*_schema.sql). The trusted details (birth_date,
# sex, region, coverage_type) are written only by core_rules.py; this file fills in the rest from where each fact is kept:
#   stays()   the last city entered, coverage periods, current stay and facility, admission totals: core.daily_rows and core.admissions
#   work()    open flags and the latest coverage case: the app's flags and coverage_cases
# The core calls refresh() when it changes a patient; flags.py and coverage_cases.py call work() when they do. Only rows
# whose values changed are written, and updated_at says when.
from datetime import datetime
import json

STAYS = ['city', 'coverage_since', 'coverage_history', 'in_hospital', 'current_facility_id', 'current_admission_id',
         'first_admit_date', 'last_admit_date', 'last_discharge_date', 'total_admissions', 'total_days_in_hospital',
         'last_seen_on']
WORK = ['open_flags', 'last_coverage_case']


def _day(v):
    return v.date() if isinstance(v, datetime) else v


def _only(ids, column='patient_id'):
    """A condition for some patients, or for all of them (ids None)."""
    return ('', []) if ids is None else (f' AND {column} IN ({", ".join("?" * len(ids))})', list(ids))


def _write(con, columns, found, ids, now):
    where, params = _only(ids)
    rows = con.rows(f'SELECT patient_id, {", ".join(columns)} FROM core.patient_master WHERE true{where}', params)
    changed = [[*new, now or datetime.now(), pid] for pid, *old in rows
               if (new := [found[pid][c] for c in columns]) != [_day(v) for v in old]]
    con.executemany(f'UPDATE core.patient_master SET {", ".join(f"{c} = ?" for c in columns)}, updated_at = ? '
                    'WHERE patient_id = ?', changed)


def _periods(seen):
    """[(date, coverage)] in date order as the periods of the same coverage."""
    out = []
    for day, cov in seen:
        if out and out[-1]['coverage_type'] == cov:
            out[-1]['to'] = str(day)
        else:
            out.append({'coverage_type': cov, 'from': str(day), 'to': str(day)})
    return out


def stays(con, ids=None, now=None):
    where, params = _only(ids)
    trusted = dict(con.rows(f'SELECT patient_id, coverage_type FROM core.patient_master WHERE true{where}', params))
    seen, visits, city = {p: [] for p in trusted}, {p: [] for p in trusted}, {}
    for pid, day, cov, lives_in in con.rows('SELECT patient_id, extract_date, coverage_type, city FROM core.daily_rows '
                                  f'WHERE true{where} ORDER BY extract_date', params):
        seen[pid].append((_day(day), cov))
        city[pid] = lives_in or city.get(pid)
    for pid, *a in con.rows('SELECT patient_id, admission_id, facility_id, admit_date, discharge_date, length_of_stay '
                            f'FROM core.admissions WHERE true{where} ORDER BY admit_date, length(admission_id), admission_id', params):
        visits[pid].append(a)
    found = {}
    for pid, coverage in trusted.items():
        periods, mine = _periods(seen[pid]), visits[pid]
        last_seen = seen[pid][-1][0] if seen[pid] else None
        now_in = next((a for a in mine if a[3] is None), None)
        since = next((p['from'] for p in reversed(periods) if p['coverage_type'] == coverage), None)
        left = [_day(a[3]) for a in mine if a[3] is not None]
        found[pid] = {
            'city': city.get(pid),
            'coverage_since': datetime.strptime(since, '%Y-%m-%d').date() if since else None,
            'coverage_history': json.dumps(periods), 'in_hospital': now_in is not None,
            'current_facility_id': now_in[1] if now_in else None, 'current_admission_id': now_in[0] if now_in else None,
            'first_admit_date': _day(mine[0][2]) if mine else None, 'last_admit_date': _day(mine[-1][2]) if mine else None,
            'last_discharge_date': max(left, default=None), 'total_admissions': len(mine),
            'total_days_in_hospital': sum(a[4] if a[4] is not None else max(0, (last_seen - _day(a[2])).days) if last_seen
                                          else 0 for a in mine),
            'last_seen_on': last_seen}
    _write(con, STAYS, found, ids, now)


# A core on its own (no app tables) has no flags or cases: 0 and none. Before the app's tables were merged the case columns
# had other names, so only the ones that never changed are read here.
def work(con, ids=None, now=None):
    if not con.has_table('patient_master', schema='core'):
        return
    where, params = _only(ids)
    pids = [r[0] for r in con.rows(f'SELECT patient_id FROM core.patient_master WHERE true{where}', params)]
    flags = dict(con.rows("SELECT patient_id, count(*) FROM flags WHERE status IN ('open', 'needs_review')"
                          f'{where} GROUP BY patient_id', params)) if con.has_table('flags') else {}
    cases = dict(con.rows(f'SELECT patient_id, status FROM coverage_cases WHERE true{where} ORDER BY changed_on, updated_at',
                          params)) if con.has_table('coverage_cases') else {}
    _write(con, WORK, {p: {'open_flags': flags.get(p, 0), 'last_coverage_case': cases.get(p)} for p in pids}, ids, now)


def refresh(con, ids=None, now=None):
    stays(con, ids, now)
    work(con, ids, now)


def saved(con):
    """{patient_id: (every other column, updated_at)}, for keep_times after a rebuild."""
    if not con.has_table('patient_master', schema='core'):
        return {}
    return {pid: (tuple(rest), at) for pid, at, *rest in con.rows(f'SELECT patient_id, updated_at, {_COMPARED} FROM core.patient_master')}


def keep_times(con, before):
    """A rebuild writes every patient again: one it left as it was keeps the time it last changed."""
    con.executemany('UPDATE core.patient_master SET updated_at = ? WHERE patient_id = ?',
                    [[before[p][1], p] for p, (values, _) in saved(con).items() if p in before and before[p][0] == values])


_COMPARED = ', '.join(['birth_date', 'sex', 'region', 'coverage_type', 'source_run_id', *STAYS, *WORK])
