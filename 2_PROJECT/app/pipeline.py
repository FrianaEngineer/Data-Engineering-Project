# Runs the project's scripts in order as one pipeline, the same way run_patient_tracking.py runs
# incremental_load.py (a subprocess from inside 2_PROJECT), and turns their outputs into one run record:
# per-step logs, release status, rows to review, both audit trails, and what changed since the last run.
from datetime import datetime
from pathlib import Path
import json, shutil, subprocess, sys, tempfile, time
import pandas as pd

from store import ROOT, publish, save_run
import store
import events
import flags
import issues
import quick_check

# name, script, what it does, steps it needs, core. A step whose needed step failed or was skipped
# is skipped; every other step still runs, so a failure shows as much output as possible.
# Core steps make gold: if one doesn't succeed nothing is released. Order follows the README:
# bronze first, coverage_history.py before medallion_pipeline.py because both write data/gold/audit_trail.csv.
STEPS = [
    ('Build bronze', 'run_patient_tracking.py', 'Incremental load over every day file, then bronze patients/admissions and their checks', [], True),
    ('Contract gate', 'tests/check_columns.py', 'Bronze patients has every column the data contract requires', ['Build bronze'], True),
    ('SCD1 / SCD2', 'engineering/scd/coverage_history.py', 'Current patient state and dated coverage history', [], False),
    ('Admission coverage', 'engineering/scd/admission_coverage.py', 'Coverage at admit / discharge for every admission', ['Build bronze', 'SCD1 / SCD2'], False),
    ('Coverage summary', 'engineering/scd/coverage_summary.py', 'Patients per coverage type and who changed', ['SCD1 / SCD2'], False),
    ('Medallion', 'engineering/python/medallion_pipeline.py', 'Silver + gold, release gate, review queue, audit trail', ['Build bronze', 'Contract gate'], True),
    ('Leakage-safe features', 'engineering/python/leakage_safe_features.py', 'Features known at admit time', ['Medallion'], False),
    ('Join diagnostics', 'engineering/join/relational_engineering.py', 'Admissions x facilities join cardinality', ['Build bronze'], False),
    ('CDC', 'engineering/cdc/cdc_pipeline.py', 'Day 1 vs day 2 change data capture', [], False),
]


# The two steps that read every row of every day, and the part of quick_check.py that does the same work for only the
# patients with a new or edited row. Which one a run uses is the admin's choice (how_to_check); the other steps
# are the same either way.
QUICK = {'run_patient_tracking.py': 'bronze', 'engineering/scd/coverage_history.py': 'scd'}
HOW_SETTING, COMPARED_SETTING = 'pipeline_check', 'quick_check_results'
KEEP_COMPARED = 50


# 'full' (every row of every day, the default) or 'quick'. Only choose_check changes it, when an admin asks.
def how_to_check():
    return 'quick' if store.setting(HOW_SETTING) == 'quick' else 'full'


def choose_check(how, by):
    if how not in ('full', 'quick'):
        raise ValueError(f'{how} is not a way to check')
    store.set_setting(HOW_SETTING, how, by)


# What each full run found compared with the quick check next to it, newest first:
# [{run_id, at, same, patients, edits, only_full, only_quick, files}], or {.., error} when the quick check failed.
def comparisons():
    return json.loads(store.setting(COMPARED_SETTING) or '[]')


# A reason to skip a step before it runs, or None.
def precondition(script):
    if script.endswith('cdc_pipeline.py'):
        missing = [f for f in ('day1_patients.csv', 'day2_patients.csv') if not store.has_day(f)]
        if missing:
            return f'cdc_pipeline.py compares day1 with day2; {", ".join(missing)} not in the daily inputs yet'
    return None


# Tables compared before and after a run, with the key that identifies a row.
TRACKED = {
    'data/bronze/patients.csv': ['patient_id'],
    'data/bronze/admissions.csv': ['admission_id'],
    'data/silver/patients.csv': ['patient_id'],
    'data/silver/admissions.csv': ['admission_id'],
    'data/gold/decision_ready_admissions.csv': ['admission_id'],
    'data/gold/scd1_patient_current.csv': ['patient_id'],
    'data/gold/scd2_coverage_history.csv': ['patient_id', 'effective_from'],
    'data/gold/admission_coverage.csv': ['admission_id'],
    'data/gold/leakage_safe_features.csv': ['admission_id'],
}
TRACKED_JSON = ['data/gold/release_summary.json', 'outputs/coverage_summary.json', 'outputs/patient_tracking_summary.json']

RANK = {'GREEN': 0, 'YELLOW': 1, 'RED': 2}


read_csv = store.read_csv


def read_json(rel):
    path = ROOT / rel
    return json.loads(path.read_text()) if path.exists() else {}


def snapshot():
    return {'csv': {rel: read_csv(rel) for rel in TRACKED}, 'json': {rel: read_json(rel) for rel in TRACKED_JSON}}


# The files as the last run left them. After a restart on a new disk they are gone though there was a run: the released
# tables then come from the database, and the others are None, so changes() doesn't list all their rows as added.
def before_run():
    before = snapshot()
    if store.runs().empty:
        return before
    names = {rel: name for name, rel in store.RELEASED.items()}
    for kind, files in before.items():
        for rel in files:
            if not (ROOT / rel).exists():
                files[rel] = store.released(names[rel]) if rel in names else None
    return before


# Rows added, removed and changed (column by column) between two versions of a table.
def diff_table(before, after, keys):
    if before.empty and after.empty:
        return None
    if before.empty or after.empty or not set(keys) <= set(before.columns) & set(after.columns) \
            or before.duplicated(keys).any() or after.duplicated(keys).any():
        b, a = set(map(tuple, before.values.tolist())), set(map(tuple, after.values.tolist()))
        if b == a and list(before.columns) == list(after.columns):
            return None
        return {'added': after[[tuple(r) not in b for r in after.values.tolist()]].to_dict('records'),
                'removed': before[[tuple(r) not in a for r in before.values.tolist()]].to_dict('records'), 'changed': []}
    b, a = before.set_index(keys), after.set_index(keys)
    added = after[~a.index.isin(b.index)].to_dict('records')
    removed = before[~b.index.isin(a.index)].to_dict('records')
    changed = []
    for k in a.index.intersection(b.index):
        for c in a.columns.intersection(b.columns):
            if b.loc[k, c] != a.loc[k, c]:
                changed.append({'key': ' / '.join(k) if isinstance(k, tuple) else k, 'column': c,
                                'old': b.loc[k, c], 'new': a.loc[k, c]})
    for c in set(a.columns) ^ set(b.columns):
        changed.append({'key': '(all rows)', 'column': c, 'old': 'present' if c in b.columns else 'absent',
                        'new': 'present' if c in a.columns else 'absent'})
    return {'added': added, 'removed': removed, 'changed': changed} if added or removed or changed else None


def diff_json(before, after, prefix=''):
    out = []
    for k in sorted(set(before) | set(after)):
        old, new = before.get(k), after.get(k)
        if isinstance(old, dict) and isinstance(new, dict):
            out += diff_json(old, new, f'{prefix}{k}.')
        elif old != new:
            out.append({'field': f'{prefix}{k}', 'old': json.dumps(old, default=str), 'new': json.dumps(new, default=str)})
    return out


def changes(before, after):
    old = {**before['csv'], **before['json']}
    tables = {rel: d for rel in TRACKED if old[rel] is not None
              and (d := diff_table(old[rel], after['csv'][rel], TRACKED[rel]))}
    values = {rel: d for rel in TRACKED_JSON if old[rel] is not None
              and (d := diff_json(old[rel], after['json'][rel]))}
    return {'tables': tables, 'values': values, 'not_compared': [rel for rel, v in old.items() if v is None]}


def records(df):
    return df.to_dict('records')


# Rows intake held, one per day and patient (a row held for two reasons counts once).
def held_count(held_rows):
    return len({(r.get('batch_date'), r.get('patient_id'), r.get('source_file')) for r in held_rows})


# The run's status. GREEN only when every row passed: nothing held, medallion GREEN and every step ran.
# YELLOW: some rows were held (gold is released without them), medallion found only MEDIUM issues, or an
# extra step failed. RED: medallion found a HIGH issue (no gold rows are written), or every row was held.
def run_status(gold_status, extra_failed, held, total):
    if gold_status == 'RED' or (total and held >= total):
        return 'RED'
    if gold_status == 'YELLOW' or extra_failed or held:
        return 'YELLOW'
    return 'GREEN'


# What the quick check has to do since the last run, or (None, why it can't be used).
def _plan():
    try:
        with store.connect() as con:
            return quick_check.plan(con, store.latest_run()), ''
    except quick_check.NotPossible as e:
        return None, str(e)
    except Exception as e:      # never stops a run: the full run doesn't need it
        return None, f'it could not be prepared ({type(e).__name__}: {e})'


# The patient issues in a set of result files, as the Rows to review page lists them.
def _issues_in(root, scd_audit):
    review = {k: records(quick_check._csv(root / f'outputs/{f}.csv'))
              for k, f in (('held_rows', 'quarantine'), ('human_review', 'human_review'))}
    return {(i['patient_id'], i['date'], i['rule']) for i in issues.build(review, store.files_by_date(), scd_audit)}


# The quick check that ran next to a full run (in folder), compared with it. scd_audit: the full run's.
def _compare(shadow, folder, run_id, plan, scd_audit):
    out = {'run_id': run_id, 'at': datetime.now().isoformat(timespec='seconds'), 'same': False,
           'patients': len(plan['patients']), 'edits': plan['edits'], 'only_full': [], 'only_quick': [], 'files': []}
    try:
        _, err = shadow.communicate(timeout=120)
        if shadow.returncode:
            return {**out, 'error': err.strip().splitlines()[-1] if err.strip() else 'it stopped without a message'}
        # The audit trail on disk is medallion's by now, so the full run's own is put next to the quick one.
        full = _issues_in(ROOT, scd_audit)
        quick_audit = records(quick_check._csv(folder / quick_check.AUDIT))
        quick = _issues_in(folder, quick_audit)
        files = quick_check.differing(folder)
        plain = lambda audit: sorted(tuple(str(v) for k, v in a.items() if k != 'timestamp') for a in audit)
        if plain(quick_audit) != plain(scd_audit):
            files.append('the coverage audit trail')
        return {**out, 'same': not files and full == quick, 'only_full': sorted(map(list, full - quick)),
                'only_quick': sorted(map(list, quick - full)), 'files': files}
    except Exception as e:
        shadow.kill()
        return {**out, 'error': f'{type(e).__name__}: {e}'}


# Run every step in order (skipping the ones whose needed step failed). on_step(i, name, step) is
# called after each step; on_progress(done, total, what) before each part of the run, the parts after the last step
# included, so a page can show how far it is. Only files written during this run are read
# into the record, so a step that failed early never shows an older run's results as this run's.
# how: 'full' or 'quick'; by default what the admin chose. A quick run that can't build on the last run, or whose check
# fails, is done in full. A full run has the quick check run next to it, and the record says whether they agree.
def run(on_step=None, how=None, on_progress=None):
    folder = Path(tempfile.mkdtemp(prefix='quick_check_'))
    try:
        return _run(on_step, how or how_to_check(), folder, on_progress or (lambda *_: None))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


AFTER_STEPS = ('Saving the results', 'Updating the rows to review', 'Updating the patient records')


def _run(on_step, how, folder, on_progress):
    parts = len(STEPS) + len(AFTER_STEPS)
    t0 = time.time()
    run_id = datetime.now().strftime('RUN_%Y%m%d_%H%M%S')

    def fresh(rel):
        path = ROOT / rel
        return path.exists() and path.stat().st_mtime >= t0

    def this_run_csv(rel):
        return records(read_csv(rel)) if fresh(rel) else []

    record = {'run_id': run_id, 'started_at': datetime.now().isoformat(timespec='seconds'), 'steps': [],
              'stopped_at': None, 'audit': {}}
    before = before_run()
    # The days this run checks, by date and content hash, so the app can tell later whether a
    # day was added or edited after the run.
    record['day_files'] = dict(store.query("SELECT batch_date, sha256 FROM day_files").values.tolist())
    plan, why = _plan()
    quick = how == 'quick' and plan is not None
    record['check'] = {'how': 'quick' if quick else 'full', 'why': why if how == 'quick' and not quick else ''}
    if plan:
        record['check'].update({k: plan[k] for k in ('edits', 'changed_days', 'left')}, patients=len(plan['patients']))
    shadow = None
    if quick:
        record['day_files'], started = plan['day_files'], plan['started']
        plan_file = quick_check.write_plan(plan, folder)
    else:
        with store.connect() as con:
            started = quick_check.started(con)
        if plan:
            shadow = subprocess.Popen([sys.executable, str(ROOT / 'engineering/quick_check.py'), 'both',
                                       str(quick_check.set_aside(plan, folder))], cwd=ROOT, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.PIPE, text=True)
        elif how == 'full':
            record['check']['not_compared'] = why
    ok = set()
    for i, (name, script, what, needs, core) in enumerate(STEPS):
        on_progress(i, parts, name)
        step = {'name': name, 'script': script, 'what': what, 'core': core, 'returncode': None,
                'seconds': 0, 'stdout': '', 'stderr': '', 'skipped': None}
        blocked = [n for n in needs if n not in ok]
        step['skipped'] = (f'needs {", ".join(blocked)}, which did not succeed' if blocked else precondition(script))
        if not step['skipped']:
            t = time.time()
            command = [str(ROOT / script)]
            if quick and script in QUICK:
                command = [str(ROOT / 'engineering/quick_check.py'), QUICK[script], str(plan_file)]
                step['script'] = 'engineering/quick_check.py'
            r = subprocess.run([sys.executable, *command], cwd=ROOT, capture_output=True, text=True)
            if r.returncode and quick and script in QUICK:     # from here on this is a full run
                quick, step['script'] = False, script
                last_line = (r.stderr.strip().splitlines() or ['no message'])[-1]
                record['check'].update(how='full', why=f'the quick check failed at {name}: {last_line}')
                r = subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT, capture_output=True, text=True)
            step.update(returncode=r.returncode, seconds=round(time.time() - t, 2), stdout=r.stdout, stderr=r.stderr)
            if r.returncode == 0:
                ok.add(name)
            # coverage_history.py's audit trail is overwritten by medallion_pipeline.py, so keep a copy now.
            if script.endswith('coverage_history.py') and r.returncode == 0:
                record['audit']['scd'] = records(read_csv('data/gold/audit_trail.csv'))
        record['steps'].append(step)
        if on_step:
            on_step(i, name, step)
    on_progress(len(STEPS), parts, AFTER_STEPS[0])
    if {'Build bronze', 'SCD1 / SCD2'} <= ok:
        record['baseline'] = quick_check.baseline(started)
        if shadow:
            record['check']['compared'] = _compare(shadow, folder, run_id, plan, record['audit']['scd'])
            store.keep_setting(COMPARED_SETTING, json.dumps([record['check']['compared'], *comparisons()][:KEEP_COMPARED]))
    if shadow and shadow.poll() is None:
        shadow.kill()
        shadow.wait()
    failed = [s for s in record['steps'] if s['returncode'] not in (0, None)]
    record['failed'] = [s['name'] for s in failed]
    record['skipped'] = [s['name'] for s in record['steps'] if s['skipped']]
    # The first core step that didn't succeed: gold was not rebuilt.
    record['stopped_at'] = next((s['name'] for s in record['steps'] if s['core'] and s['name'] not in ok), None)
    after = snapshot()
    record['finished_at'] = datetime.now().isoformat(timespec='seconds')
    record['changes'] = changes(before, after)

    tracking = read_json('outputs/patient_tracking_summary.json') if fresh('outputs/patient_tracking_summary.json') else {}
    record['intake'] = tracking.get('summary', {})
    record['days_not_green'] = tracking.get('incremental_days_not_green', {})
    record['gold'] = read_json('data/gold/release_summary.json') if 'Medallion' in ok else {}
    if 'Medallion' in ok:
        record['audit']['medallion'] = records(read_csv('data/gold/audit_trail.csv'))
    # Admitted / discharged / readmitted / coverage and region changes, as of this run's bronze.
    record['patient_events'] = events.build() if 'Build bronze' in ok else []
    record['review'] = {
        'held_rows': this_run_csv('outputs/quarantine.csv'),
        'human_review': this_run_csv('outputs/human_review.csv'),
        'held_stays': record['intake'].get('held_stays', []),
        'review_queue': this_run_csv('data/gold/review_queue.csv') if 'Medallion' in ok else [],
        'silver_quarantine': this_run_csv('data/silver/quarantine.csv') if 'Medallion' in ok else [],
        'scd_quarantine': this_run_csv('data/gold/scd2_coverage_history_quarantine.csv'),
    }

    # The run's status: medallion's release gate, made stricter by the rows intake held (see run_status).
    if record['stopped_at']:
        status = 'FAILED'
    else:
        total = int(store.query("SELECT count(*) AS n FROM stored_rows WHERE batch_date <> 'MISSING'")['n'].iloc[0])
        status = run_status(record['gold'].get('release_status', 'RED'), bool(record['failed']),
                            held_count(record['review']['held_rows']), total)
    record['status'] = status
    # medallion_pipeline.py writes no gold rows on RED, and only a GREEN or YELLOW run is copied into
    # DuckDB as the released gold.
    record['released'] = status in ('GREEN', 'YELLOW')
    if record['released']:
        # Only tables this run rebuilt; one from a failed extra step keeps its earlier release.
        publish(run_id, {name: read_csv(rel) for name, rel in store.RELEASED.items() if fresh(rel)})
    save_run(record)
    # Keep every issue this run raised in the persistent flags (a failed or incomplete run never resolves one).
    on_progress(len(STEPS) + 1, parts, AFTER_STEPS[1])
    flags.sync(record)
    # Then the core takes what this run let through (nothing, unless it is GREEN or YELLOW).
    import core_sync
    on_progress(len(STEPS) + 2, parts, AFTER_STEPS[2])
    core_sync.after_run(record)
    return record


# What each rule means and what to do about it, for every rule the scripts can raise.
RULES = {
    # incremental_load.py / patient_checks.py (row level, in outputs/quarantine.csv and human_review.csv)
    'sex_changed': ('sex differs from the day before for the same patient_id.',
                    'If the earlier value was wrong, correct it in the earlier day files; if this row is wrong, correct it here.'),
    'birth_date_changed': ('birth_date differs from the day before.',
                           'Check the source record and make every day agree on the right birth_date.'),
    'possible_patient_id_mixup': ("Sex and birth date both differ from the patient's last trusted record, so the patient_id "
                                  'may belong to a different person. The detail gives both changes and the date of that record.',
                                  'Check whether this is the correct patient ID or a data-entry error; fix the patient_id or the values in the day file.'),
    'coverage_reverted': ('coverage_type changed one day and changed back the next.',
                          'Confirm which coverage is right and correct the odd day.'),
    'duplicate_patient_id': ('The same patient_id appears more than once in one day file; every copy is held.',
                             'Keep the correct row and delete the other copies from that day.'),
    'duplicated': ('The same patient_id appears more than once in one day file.', 'Keep one row per patient per day.'),
    'missing_patient_id': ('patient_id is blank, so the row cannot be matched to anyone.', 'Fill in the patient_id.'),
    'invalid_patient_id': ('patient_id is not P and at least 3 digits.', 'Correct the patient_id.'),
    'missing_facility_id': ('facility_id is blank.', 'Choose the facility.'),
    'invalid_facility_id': ('facility_id is not a known facility.', 'Choose one from the list of facilities.'),
    'missing_admission_type': ('admission_type is blank.', 'Fill in Elective, Emergency or Urgent.'),
    'invalid_admission_type': ('admission_type is not Elective, Emergency or Urgent.', 'Correct the value.'),
    'missing_region': ('region is blank.', 'Fill in Northeast, South, Midwest or West.'),
    'invalid_region': ('region is not Northeast, South, Midwest or West.', 'Correct the value.'),
    'missing_coverage_type': ('coverage_type is blank.', 'Fill in Medicare, Medicaid or Commercial.'),
    'invalid_coverage_type': ('coverage_type is not Medicare, Medicaid or Commercial.', 'Correct the value.'),
    'missing_birth_date': ('birth_date is blank.', 'Fill in a month/day/year (MM/DD/YYYY) date.'),
    'invalid_birth_date': ('birth_date is not a real month/day/year date, or is after the extract_date.', 'Correct the date.'),
    'missing_sex': ('sex is blank.', 'Fill in M or F.'),
    'invalid_sex': ('sex is not M or F.', 'Correct the value.'),
    'missing_extract_date': ('extract_date is blank.', "Set it to the file's batch date."),
    'invalid_extract_date': ("extract_date is not a date or not the file's batch date.", "Set it to the file's batch date."),
    'batch_date_mismatch': ("extract_date is a real date but not this file's batch date.",
                            'Move the row to the right day file or correct the date.'),
    'malformed_row': ('The row has a different number of fields than the header.', 'Re-enter the row with every column.'),
    'missing_required_column': ('The day file is missing a required column; the whole day is held.', 'Add the column.'),
    'batch_rejected': ('The whole day file was held.', 'Fix the column or row problem named in the detail.'),
    'coverage_unverified': ('A coverage change is waiting for the Insurance Verifier, so the row is held until it is verified.',
                            'The Insurance Verifier verifies it on Insurance changes; the row is released when the pipeline reruns.'),
    're-added': ('Patient was discharged and is back the next day.',
                 'Check whether a day of data is missing or this is a real readmission. No row is held (YELLOW).'),
    'previous_row_quarantined': ("The patient's row the day before was held, so no change could be worked out.",
                                 'Resolve the earlier held row; this one is released (YELLOW).'),
    # medallion_pipeline.py (batch level, in data/gold/review_queue.csv)
    'NOT_NULL': ('A non-nullable contract column is blank in bronze patients.', 'Fill it in the day files and rerun.'),
    'PATIENT_PK_UNIQUE': ('patient_id is not unique in bronze patients.', 'Remove the duplicate patient.'),
    'FACILITY_KEY_UNIQUE': ('facility_id is duplicated in data/bronze/facilities.csv, so joins would multiply rows.',
                            'Keep one row per facility_id in data/bronze/facilities.csv.'),
    'DISCHARGE_AFTER_ADMIT': ('discharge_date is before admit_date.', 'Check the day files around that stay.'),
    'ADMIT_NOT_IN_FUTURE': ('admit_date is after today.', 'Correct the extract_date of that day file.'),
    'ADMIT_AFTER_BIRTH': ('admit_date is before the patient\'s birth_date.', 'Correct the birth_date or the dates.'),
    'LINEAGE_REQUIRED': ('An admission has no source_run_id.', 'Rebuild bronze from the day files.'),
    'MISSINGNESS_DRIFT': ('facility_id is blank far more often than in data/fixtures/baseline_admissions.csv.',
                          'Fill in facility_id in the day files (YELLOW: gold is still released).'),
    # coverage_history.py (audit trail)
    'patient_not_in_every_day': ('Patient is missing from some days (normal between stays).', 'Nothing to do unless a stay looks split.'),
    'coverage_changed_multiple_times': ('Coverage changed more than once without being verified, so the unverified '
                                        'periods of the history are held (verified ones are kept).',
                                        'Have the changes verified, or confirm the coverage on each day and correct the odd ones.'),
}


def explain(rule):
    for part in str(rule).split('; '):
        if part in RULES:
            return RULES[part]
    return ('', '')
