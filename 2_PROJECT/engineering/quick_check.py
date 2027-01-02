# The quick check: checks only patients with a new or edited row, and keeps every other patient's result from the run
# before. It writes the same files, with the same columns, as the two steps that read every day (run_patient_tracking.py
# and scd/coverage_history.py) and applies the same rules, by running incremental_load.py and coverage_history.py on part of the rows.
#
# Why a patient's own rows are enough: every rule compares a row with that patient's earlier rows, or with who was there
# the day before. So these patients are checked again (plan(), below), from their own stored rows, and nobody else:
#   - anyone with a row that is new, edited or gone
#   - when a day was added or taken out: everyone on it and on the days next to it, to see who arrived, left or stayed.
#     Who was there the day before is read from Redis (recent_cache.py), or from the database while Redis is down
#   - anyone with a decision made since: a coverage change sent or verified, a readmission confirmed, a row accepted
#
# plan() refuses (NotPossible, with the reason) whenever the run before can't be built on; the pipeline then does the full
# run. The full run stays the default. While it is on, the quick check runs next to it in a folder of its own and
# compare() says what only one of them found (app/pipeline.py), so an admin can decide whether to switch.
#
# Usage (from app/pipeline.py):  python engineering/quick_check.py bronze|scd|both plan.json
from collections import Counter
from datetime import date as Date, timedelta
from pathlib import Path
import contextlib, hashlib, io, json, runpy, shutil, sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'engineering'), str(ROOT)]
import daily_inputs
from patient_checks import MISSING, as_text, parse_text
from stored_rows import DAY_COLUMNS, ENTERED_COLUMNS

BRONZE_FILES = ['outputs/quarantine.csv', 'outputs/human_review.csv', 'outputs/patient_change_history.csv',
                'outputs/decision_ready_admissions.csv', 'outputs/incremental_result.json',
                'outputs/patient_tracking_summary.json', 'data/bronze/patients.csv', 'data/bronze/admissions.csv']
SCD_FILES = ['data/gold/scd1_patient_current.csv', 'data/gold/scd2_coverage_history.csv',
             'data/gold/scd2_coverage_history_quarantine.csv']
FILES = BRONZE_FILES + SCD_FILES          # what a run leaves behind for the next quick check
AUDIT = 'data/gold/audit_trail.csv'       # medallion writes over this one, so the run record's copy is used
RULE_FILES = ['run_patient_tracking.py', 'engineering/incremental/incremental_load.py', 'engineering/scd/coverage_history.py',
              'engineering/patient_checks.py', 'engineering/dates.py', 'engineering/daily_inputs.py',
              'engineering/rows_to_check.py', 'engineering/quick_check.py', 'data/bronze/facilities.csv']
BLANK = ''                                # stands for the rows with no patient_id
AUDIT_COLUMNS = ['timestamp', 'stage', 'dataset', 'record_key', 'rule', 'status', 'detail']
EVERY_DAY = 'patient_not_in_every_day'


class NotPossible(Exception):
    """The quick check can't build on the last run; the message says why."""


def _sha(paths):
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() if (ROOT / p).exists() else None for p in paths}


def _pid(value):
    text = as_text(value)
    return BLANK if text == MISSING else text


# ---- what a run leaves for the next one ---------------------------------------------------------------------

def decisions(con):
    """What people decided in the app that changes which rows are held, as lists that can be kept as JSON."""
    return {
        'confirmed': sorted(map(list, daily_inputs.confirmed_readmissions(con))),
        'verified': sorted(map(list, daily_inputs.verified_coverage_changes(con)), key=repr),
        'unverified': sorted([p, d, *case] for (p, d), case in daily_inputs.unverified_coverage_rows(con).items()),
        'accepted': sorted([p, d, rule, sha] for (p, d, rule), sha in daily_inputs.accepted_rows(con).items())}


def started(con):
    """Read when a run starts: the days and decisions it checks."""
    return {'names': dict(con.rows('SELECT batch_date, file_name FROM day_files')), 'decisions': decisions(con),
            'rules': _sha(RULE_FILES)}


def baseline(at_start):
    """Kept in the run record when both steps finished: what the next quick check builds on."""
    return {**at_start, 'files': _sha(FILES)}


# ---- who has to be checked again ----------------------------------------------------------------------------

def _patients(text):
    """{patient_id: that patient's rows in this day}, comparable between two versions. run_date isn't checked, so it is
    left out. A row with no patient_id also has its place in the day, which its message names."""
    rows, malformed = parse_text(text)
    out = {}
    for n, r in enumerate(rows.reindex(columns=ENTERED_COLUMNS).fillna('').values.tolist()):
        pid = _pid(r[0])
        out.setdefault(pid, []).append(('row', *([n] if pid == BLANK else []), *r))
    for fields in malformed:
        out.setdefault(_pid(fields[0] if fields else ''), []).append(('malformed', *fields))
    return out


def _checkable(date, text):
    """A day the full run would hold whole, or refuse, is left to the full run."""
    rows, _ = parse_text(text)
    if not set(DAY_COLUMNS) <= set(rows.columns) or rows.empty:
        raise NotPossible(f'{date} has a missing column or no readable row')
    if any(as_text(v) not in (MISSING, date) for v in rows['extract_date']):
        raise NotPossible(f'{date} has a row dated another day')


def _old_text(con, sha):
    for table in ('day_files', 'archived_days'):
        row = con.execute(f'SELECT raw_csv FROM {table} WHERE sha256 = ? LIMIT 1', [sha]).fetchone()
        if row:
            return row[0]
    raise NotPossible('an earlier version of a changed day is no longer stored')


def _day_rows(con, date):
    """One day's rows, from Redis while it holds that day, else from the database."""
    import recent_cache
    cached = recent_cache.rows(date, date)
    if cached is not None:
        return cached[['row_num', *ENTERED_COLUMNS]].values.tolist()
    return con.rows(f'SELECT row_num, {", ".join(ENTERED_COLUMNS)} FROM stored_rows WHERE batch_date = ? ORDER BY row_num', [date])


def _rows_of(con, patients):
    """Every stored row of these patients: the ones the core accepted, and the held ones."""
    cols, out = f'file_name, row_num, {", ".join(ENTERED_COLUMNS)}', []
    named = sorted(p for p in patients if p != BLANK)
    for i in range(0, len(named), 500):
        some = named[i:i + 500]
        out += con.rows(f'SELECT {cols} FROM stored_rows WHERE patient_id IN ({", ".join("?" * len(some))})', some)
    if BLANK in patients:
        out += con.rows(f"SELECT {cols} FROM stored_rows WHERE trim(coalesce(patient_id, '')) = ''")
    return sorted([list(r) for r in out], key=lambda r: (r[0], r[1]))


def _same_place(con, last):
    """The stored days as {date: (file, sha, rows)}, once it is sure that the last run can be built on."""
    base = (last or {}).get('baseline')
    if not base:
        raise NotPossible('the last run did not finish these steps, or was made before the quick check existed')
    if base['rules'] != _sha(RULE_FILES):
        raise NotPossible('the checking rules changed since the last run')
    if base['files'] != _sha(FILES):
        raise NotPossible('the output files are not the ones the last run wrote')
    if any(r['event'] == 'batch_rejected' for r in last['review']['human_review']):
        raise NotPossible('the last run held a whole day')
    stored = con.rows('SELECT batch_date, file_name, sha256, row_count FROM day_files ORDER BY day_number')
    found = [Date.fromisoformat(d) if d != MISSING else None for d, *_ in stored]
    if len(stored) < 2 or None in found or any(b - a != timedelta(days=1) for a, b in zip(found, found[1:])):
        raise NotPossible('the stored days are not one unbroken run of dates')
    days = {d: (name, sha, n) for d, name, sha, n in stored}
    if any(d in days and days[d][0] != name for d, name in base['names'].items()):
        raise NotPossible('the days were renumbered')
    return days


def plan(con, last):
    """What the quick check has to do after the run record last. Raises NotPossible when the full run is needed."""
    now = started(con)
    days = _same_place(con, last)
    base, before, order = last['baseline'], last['day_files'], list(days)
    changed = {d for d in days if d in before and before[d] != days[d][1]}
    added, gone = set(days) - set(before), set(before) - set(days)
    new_text = {d: daily_inputs.text(days[d][0], con) for d in changed | added}
    for d, text in new_text.items():
        _checkable(d, text)
    todo, edits = set(), 0
    for d in changed:
        a, b = _patients(_old_text(con, before[d])), _patients(new_text[d])
        differ = {p for p in set(a) | set(b) if a.get(p) != b.get(p)}
        todo |= differ
        edits += sum(max(1, len(b.get(p, []))) for p in differ)
    for d in added | gone:
        theirs = _patients(new_text[d] if d in added else _old_text(con, before[d]))
        todo |= set(theirs)
        edits += sum(map(len, theirs.values()))
    # The days next to one that came or went are now compared with another day than before.
    held = last['review']['held_rows']
    unreadable = {(r['batch_date'], _pid(r['patient_id'])) for r in held if 'malformed_row' in r['reason'].split('; ')}
    near, left = set(), []
    for d in added | gone:
        earlier, later = [x for x in order if x < d], [x for x in order if x > d]
        near |= set(earlier[-1:] + later[:1]) - added
    there = {d: {_pid(r[1]) for r in _day_rows(con, d)} | {p for x, p in unreadable if x == d} for d in near}
    todo |= set().union(*there.values()) if there else set()
    latest = order[-1]
    if latest in added and len(order) > 1:      # who was there the day before the new day, and isn't now
        previous = there.get(order[-2]) or set(_patients(new_text[order[-2]]))
        left = sorted(previous - set(_patients(new_text[latest])) - {BLANK})
    for name, rows in now['decisions'].items():
        moved = {tuple(r) for r in rows} ^ {tuple(r) for r in base['decisions'][name]}
        todo |= {_pid(r[0]) for r in moved}

    # Days with a row that couldn't be read are read whole: such a row is only in the day's text.
    texts = {d: new_text.get(d) or daily_inputs.text(days[d][0], con) for d, _ in unreadable if d in days}
    texts.update(new_text)
    malformed, beside, width = {}, {}, {}
    for d, text in texts.items():
        rows, bad = parse_text(text)
        if bad:
            ids = {_pid(f[0] if f else '') for f in bad}
            malformed[days[d][0]], width[days[d][0]] = bad, len(rows.columns)
            beside[days[d][0]] = [_pid(v) for v in rows['patient_id'] if _pid(v) in ids]
    out = {
        'days': [[days[d][0], d, days[d][2]] for d in order], 'patients': sorted(todo),
        'rows': _rows_of(con, todo) if todo else [], 'last_rows': _day_rows(con, latest),
        'malformed': malformed, 'width': width, 'beside': beside, **now['decisions'], 'audit': last['audit']['scd'],
        'day_files': {d: days[d][1] for d in order}, 'started': now, 'edits': edits, 'left': left,
        'changed_days': sorted(changed | added | gone), 'since': last['run_id']}
    # A day saved while this was being read would mix two versions.
    if dict(con.rows('SELECT batch_date, sha256 FROM day_files')) != out['day_files']:
        raise NotPossible('a day was saved while the run was starting')
    return out


# ---- the two steps ------------------------------------------------------------------------------------------

def _csv(path):
    if not path.exists() or not path.read_text().strip():
        return pd.DataFrame()
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _merge(old, new, patients, sort=()):
    """The last run's rows without these patients', and their new ones."""
    kept = old[~old['patient_id'].map(_pid).isin(patients)] if len(old) else old
    if not len(kept) and not len(new):          # nothing left: only the header
        return (old if len(old.columns) else new).iloc[:0]
    both = pd.concat([f for f in (kept, new) if len(f)], ignore_index=True)
    return both.sort_values(list(sort), kind='stable', ignore_index=True) if sort else both


def _run_rules(script, p, work):
    """Run one of the two scripts on these patients' rows; its results are left in work."""
    name_date = {name: d for name, d, _ in p['days']}
    mine, bad = {}, {}
    for name, n, *values in p['rows']:
        mine.setdefault(name, []).append((n, values))
    for name, lines in p['malformed'].items():
        if (theirs := [f for f in lines if _pid(f[0] if f else '') in p['patients']]):
            bad[name] = theirs
    names = [name for name, _, _ in p['days']]
    pairs = [(a, b) for a, b in zip(names, names[1:]) if {a, b} & (set(mine) | set(bad))]
    used = [n for n in names if n in mine or n in bad or (script.name == 'incremental_load.py' and any(n in x for x in pairs))]
    if not used:
        return False
    src = daily_inputs.source_label
    work.mkdir(parents=True, exist_ok=True)
    (work / 'part.json').write_text(json.dumps({
        'out': str(work), 'pairs': [[src(a), src(b)] for a, b in pairs],
        'days': [{'source': src(n), 'date': name_date[n], 'index': [k - 1 for k, _ in mine.get(n, [])],
                  'rows': [v for _, v in mine.get(n, [])], 'malformed': bad.get(n, []),
                  'width': p['width'].get(n, len(ENTERED_COLUMNS))} for n in used],
        **{k: p[k] for k in ('confirmed', 'unverified', 'accepted', 'verified')}}))
    argv, sys.argv = sys.argv, [str(script), '--only', str(work / 'part.json')]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(script), run_name='__main__')
    finally:
        sys.argv = argv
    return True


def _day_summary(rows_in_day, held, review):
    """incremental_load.py's release summary for one day, from the rows and flags kept for it."""
    issues = {}
    for n, r in enumerate(held.itertuples()):
        for rule in r.reason.split('; '):
            who = r.patient_id if _pid(r.patient_id) != BLANK or rule == 'malformed_row' else ('row', n)
            issues[(who, rule)] = 'HIGH'
    for r in review.itertuples():
        if r.event != 'duplicated':
            issues[(r.patient_id, r.event)] = 'MEDIUM' if r.event in ('re-added', 'previous_row_quarantined') else 'HIGH'
    high = sum(v == 'HIGH' for v in issues.values())
    release = 'RED' if high else 'YELLOW' if issues else 'GREEN'
    return {'release_status': release, 'high_issues': high, 'medium_issues': len(issues) - high, 'issue_count': len(issues),
            'human_review_required': release != 'GREEN',
            'gold_rows': rows_in_day - int((held['reason'] != 'malformed_row').sum())}


def bronze(p, root, work):
    import run_patient_tracking as tracking
    todo, src = set(p['patients']), daily_inputs.source_label
    ran = _run_rules(ROOT / 'engineering/incremental/incremental_load.py', p, work)
    new = lambda name: _csv(work / name) if ran else pd.DataFrame()
    quarantine = _merge(_csv(root / 'outputs/quarantine.csv'), new('quarantine.csv'), todo, ['batch_date'])
    review = _merge(_csv(root / 'outputs/human_review.csv'), new('human_review.csv'), todo, ['extract_date'])
    history = _merge(_csv(root / 'outputs/patient_change_history.csv'), new('patient_change_history.csv'), todo, ['extract_date'])

    # The tables: these patients' rows and stays again, everyone else's from the last run.
    held = set(zip(quarantine['source_file'], quarantine['patient_id'])) if len(quarantine) else set()
    last_file, last_date, _ = p['days'][-1]
    raw = pd.DataFrame([r[2:] + [src(r[0]), daily_inputs.day_number(r[0])] for r in p['rows']],
                       columns=ENTERED_COLUMNS + ['source_file', 'day'])
    for name, d, _ in p['days']:
        theirs = [v for v in p['malformed'].get(name, []) if _pid(v[0] if v else '') in todo]
        raw = tracking.with_unreadable(raw, theirs, d, source_file=src(name), day=daily_inputs.day_number(name))
    old_patients, old_stays = (_csv(root / f'data/bronze/{n}.csv') for n in ('patients', 'admissions'))
    was = json.loads((root / 'outputs/patient_tracking_summary.json').read_text())['summary']
    patients, stays, held_stays = old_patients.iloc[:0], old_stays.iloc[:0], []
    daily = tracking.place_rows(raw, held) if len(raw) else raw
    if len(daily):
        if daily['held'].all():       # nothing of theirs was let through: whole stays held, as build_bronze says it
            held_stays = _held_stays(daily)
        else:
            patients, stays, _, held_stays = tracking.build_bronze(None, held, daily, pd.Timestamp(last_date))
    patients = _merge(old_patients, patients, todo, ['patient_id'])
    stays = _merge(old_stays, stays, todo, ['admit_date', 'patient_id'])
    stays['admission_id'] = [f'A{i + 1:03d}' for i in range(len(stays))]
    held_stays = sorted([s for s in was['held_stays'] if _pid(s['patient_id']) not in todo] + held_stays,
                        key=lambda s: (s['patient_id'], s['from']))
    open_stays = set(stays.loc[stays['discharge_date'] == '', 'patient_id'])
    here = {_pid(r[1]) for r in p['last_rows']} | {_pid(v[0] if v else '') for v in p['malformed'].get(last_file, [])}
    if not patients['patient_id'].is_unique or not open_stays <= here:
        sys.exit(f'the kept and the new results do not fit together: open stays of {sorted(open_stays - here)}')

    # The summaries, for the days that have something held or flagged, and for the latest day.
    by_day = {name: (d, n) for name, d, n in p['days']}
    noted = {src(n) for n, (d, _) in by_day.items()
             if (len(quarantine) and (quarantine['source_file'] == src(n)).any()) or (len(review) and (review['extract_date'] == d).any())}
    flagged, last = {}, None
    no_rows = pd.DataFrame(columns=['patient_id', 'reason', 'event'])
    for i, (name, d, n) in enumerate(p['days']):
        if i and (src(name) in noted or name == last_file):       # the first day has none: it is only compared with
            last = _day_summary(n, quarantine[quarantine['source_file'] == src(name)] if len(quarantine) else no_rows,
                                review[review['extract_date'] == d] if len(review) else no_rows)
            if last['release_status'] != 'GREEN':
                flagged[name] = last
    # A row that could be read, next to an unreadable one of the same patient, isn't released by the bronze build either.
    readable = Counter(quarantine.loc[quarantine['reason'] != 'malformed_row', 'source_file']) if len(quarantine) else {}
    held_apart = {(r.source_file, r.patient_id) for r in quarantine.itertuples() if r.reason != 'malformed_row'} if len(quarantine) else set()
    beside = sum(pid != BLANK and (src(name), pid) not in held_apart for name, ids in p['beside'].items() for pid in ids)
    released = sum(n for *_, n in p['days']) - sum(readable.values()) - beside
    worst = 'RED' if any(o['release_status'] == 'RED' for o in flagged.values()) else 'YELLOW' if flagged else 'GREEN'
    summary = {
        'release_status': worst, 'days_checked': len(p['days']), 'up_to': last_date,
        'held_rows': [{'file': Path(r.source_file).name, 'patient_id': r.patient_id, 'reason': r.reason, 'detail': r.detail}
                      for r in quarantine.itertuples()],
        'held_stays': held_stays,
        'human_review': [{'patient_id': r.patient_id, 'event': r.event, 'extract_date': r.extract_date} for r in review.itertuples()],
        'decision_ready_rows': int(released),
        'bronze': {'patients': len(patients), 'admissions': len(stays), 'still_in_hospital': int((stays['discharge_date'] == '').sum())}}
    ready_columns = ['patient_id', 'birth_date', 'sex', 'region', 'coverage_type', 'extract_date']
    ready = pd.DataFrame([r[1:] for r in p['last_rows']], columns=ENTERED_COLUMNS)[ready_columns]
    ready = ready[[_pid(k) != BLANK and (src(last_file), k) not in held_apart for k in ready['patient_id']]].sort_values('patient_id')

    # Everything is worked out before the first file is written.
    for d in ('outputs', 'data/bronze', 'data/gold'):
        (root / d).mkdir(parents=True, exist_ok=True)
    for name, table in (('outputs/quarantine.csv', quarantine), ('outputs/human_review.csv', review),
                        ('outputs/patient_change_history.csv', history), ('outputs/decision_ready_admissions.csv', ready),
                        ('data/bronze/patients.csv', patients), ('data/bronze/admissions.csv', stays)):
        table.to_csv(root / name, index=False)
    (root / 'outputs/incremental_result.json').write_text(json.dumps(last, indent=2))
    (root / 'outputs/patient_tracking_summary.json').write_text(
        json.dumps({'incremental_days_not_green': flagged, 'summary': summary}, indent=2))
    print(f'checked {len(todo)} patient(s) ({len(p["rows"])} of their rows), because of {p["edits"]} new or edited row(s) on '
          f'{", ".join(p["changed_days"]) or "no day"}; every other result is the one from {p["since"]}')
    print(json.dumps(summary, indent=2))


def _held_stays(daily):
    out = []
    for r in daily.drop_duplicates(['patient_id', 'date']).sort_values(['patient_id', 'date']).itertuples():
        d = r.date.strftime('%Y-%m-%d')
        if out and out[-1]['patient_id'] == r.patient_id and (r.date - pd.Timestamp(out[-1]['to'])).days == 1:
            out[-1]['to'] = d
        else:
            out.append({'patient_id': r.patient_id, 'from': d, 'to': d})
    return out


def scd(p, root, work):
    todo = set(p['patients'])
    ran = _run_rules(ROOT / 'engineering/scd/coverage_history.py', p, work)
    tables = {}
    for rel in SCD_FILES:
        old = _csv(root / rel)
        tables[rel] = _merge(old, _csv(work / Path(rel).name) if ran else old.iloc[:0], todo)
    mine = lambda a: _pid(a['record_key']) in todo or (a['rule'] == 'missing_patient_id' and BLANK in todo)
    src, names = daily_inputs.source_label, [n for n, _, _ in p['days']]
    where = {src(n): i for i, n in enumerate(names)}
    audit = [a for a in p['audit'] if a['rule'] != EVERY_DAY and not mine(a)]
    new = _csv(work / 'audit_trail.csv').to_dict('records') if ran else []
    audit += [a for a in new if a['rule'] != EVERY_DAY]
    audit.sort(key=lambda a: where.get(a['dataset'], len(where)))
    # Which days each patient was on. For patients not checked again, their own record from the last run says it; one
    # without a record was there every day.
    absent = {}
    for a in p['audit']:
        if a['rule'] == EVERY_DAY and not mine(a):
            present = a['detail'][len('in '):].split('; missing from ')[0].split(', ')
            absent[a['record_key']] = (a['timestamp'], present)
    on = {}
    for name, _, pid, *_ in p['rows']:
        on.setdefault(pid, []).append(src(name))      # a day they were entered twice on counts twice, as in coverage_history.py
    stamp = new[-1]['timestamp'] if new else ''
    absent.update({pid: (stamp, there) for pid, there in on.items() if _pid(pid) != BLANK})
    for pid, (at, there) in sorted(absent.items()):
        missing = [s for s in where if s not in there]
        if missing:
            audit.append(dict(zip(AUDIT_COLUMNS, (at, 'SCD', 'all days', pid, EVERY_DAY, 'FLAGGED',
                                                  f'in {", ".join(s for s in where for _ in range(there.count(s)))}; missing from {", ".join(missing)}'))))
    (root / 'data/gold').mkdir(parents=True, exist_ok=True)
    for rel, table in tables.items():
        table.to_csv(root / rel, index=False)
    pd.DataFrame(audit, columns=AUDIT_COLUMNS).to_csv(root / AUDIT, index=False)
    print(json.dumps({'patients_checked': len(todo), 'scd1_rows': len(tables[SCD_FILES[0]]), 'scd2_rows': len(tables[SCD_FILES[1]]),
                      'quarantined_rows': len(tables[SCD_FILES[2]])}, indent=2))


# ---- next to a full run -------------------------------------------------------------------------------------

def set_aside(p, folder):
    """Copy the last run's files into folder, for a quick check that runs while the full run writes over them."""
    folder = Path(folder)
    for rel in FILES:
        if (ROOT / rel).exists():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, folder / rel)
    return write_plan(p, folder, folder)


def write_plan(p, folder, root=None):
    """root: the project folder the results are read from and written to (this one by default)."""
    path = Path(folder) / 'plan.json'
    path.write_text(json.dumps({**p, 'root': str(root or ROOT)}))
    return path


def _content(rel, root):
    """A result file's content, whatever the order of its rows; an audit record's time is when it was written."""
    path = root / rel
    if not path.exists():
        return None
    if rel.endswith('.json'):
        order = lambda v: ({k: order(x) for k, x in v.items()} if isinstance(v, dict)
                           else sorted((order(x) for x in v), key=repr) if isinstance(v, list) else v)
        return order(json.loads(path.read_text()))
    table = _csv(path)
    table = table.drop(columns=['timestamp'], errors='ignore')
    return (list(table.columns) if len(table) else [], sorted(map(tuple, table.values.tolist())))


def differing(folder):
    """The result files in which a quick check in folder and the full run don't say the same."""
    return [rel for rel in FILES if _content(rel, Path(folder)) != _content(rel, ROOT)]


def main():
    step, path = sys.argv[1], Path(sys.argv[2])
    p = json.loads(path.read_text())
    root = Path(p['root'])
    if step in ('bronze', 'both'):
        bronze(p, root, path.parent / 'part_bronze')
    if step in ('scd', 'both'):
        scd(p, root, path.parent / 'part_scd')


if __name__ == '__main__':
    main()
