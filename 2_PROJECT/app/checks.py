# The automatic pipeline run after a change, as a background job (runner.py), and what it tells the person who made the
# change: which rows were fixed, which are still held, and that everything else went through.
import core_sync, coverage_cases, issues, pipeline, runner, store


def _listed(run):
    return issues.build(run['review'], store.files_by_date(), run.get('audit', {}).get('scd', [])) if run else []


def _names(found):
    rows = {}
    for i in found:
        rows.setdefault((i['patient_id'], i['date']), []).append(issues.issue_label(i['rule']))
    return [f'{pid} on {day} ({", ".join(dict.fromkeys(what))})' for (pid, day), what in rows.items()]


# (kind, text) for a finished run. before, after: the issues of the run before it and of this one (issues.build).
def result(before, after, record):
    status = record['status']
    if status == 'FAILED':
        return 'error', (f'The checks stopped at "{record.get("stopped_at") or "a step"}", so nothing new was released. What you saved is '
                         'kept. An Admin can see why on Run logs.')
    key = lambda i: (i['patient_id'], i['date'])
    held = [i for i in after if i['held']]
    still = {key(i) for i in held}
    fixed = [i for i in before if i['held'] and key(i) not in still]
    said = []
    if fixed:
        said.append(('Fixed: ' if status != 'RED' else 'No longer held: ') + '; '.join(_names(fixed)) + '.')
    if status == 'RED':
        said.append('Nothing was released: ' + ('every row is held' if record.get('gold', {}).get('release_status') != 'RED' else
                                                'a serious problem was found') + '. See Rows to review.')
        return 'error', 'Checks finished. ' + ' '.join(said)
    if held:
        said.append(f'{len(still)} row(s) held on Rows to review: ' + '; '.join(_names(held)) + '. Every other row went through.')
        return 'warning', 'Checks finished. ' + ' '.join(said)
    said.append('Every row passed and went through.' if status == 'GREEN' else
                'Every row went through; some need a look on Rows to review.')
    return 'success', 'Checks finished. ' + ' '.join(said)


# Start a run. how: 'full', or what the admin chose. then(record) -> text: what to do once it has finished, done by the
# job itself, so it happens even when the page is closed.
def start(label, user, how=None, then=None):
    def work(job):
        before = _listed(store.latest_run())
        job.record = pipeline.run(how=how, on_progress=job.progress)
        coverage_cases.drop_unneeded()
        job.kind, job.message = result(before, _listed(job.record), job.record)
        if then:
            job.message += f' {then(job.record)}'
    return runner.start(label, user, work)


# Days saved but not checked by the latest run, e.g. because the app was restarted while it ran.
def unchecked_days():
    run = store.latest_run()
    ran = (run or {}).get('day_files') or {}
    if not ran:
        return []
    now = dict(store.query("SELECT batch_date, sha256 FROM day_files WHERE batch_date <> 'MISSING'").values.tolist())
    return sorted(d for d in set(now) | set(ran) - {'MISSING'} if now.get(d) != ran.get(d))
