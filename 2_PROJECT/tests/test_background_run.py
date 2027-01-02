# A pipeline run belongs to the server, not to the page: what happened before was that a gender corrected on Rows to review was
# saved, the person clicked another page while the pipeline ran, and the run was cancelled, so the row stayed held for good.
import time

import pytest

import checks, coverage_cases, pipeline, runner, store
from test_core_wiring import ADMIN, HEADER
from test_quick_check import D, day, edit, line, project, start   # noqa: F401 (project is a fixture)


def finished(job, seconds=120):
    end = time.time() + seconds
    while not job.finished and time.time() < end:
        time.sleep(0.02)
    assert job.finished
    return job


def test_a_corrected_gender_goes_back_through_the_pipeline():
    start()
    rows = lambda **v: [line('P001', D[4]), line('P002', D[4], **v), line('P003', D[4])]
    day(D[4], *rows(sex='F'))
    assert checks.unchecked_days() == [D[4]]
    job = finished(checks.start('Checking', ADMIN))
    assert job.kind == 'warning' and f'P002 on {D[4]} (Sex changed)' in job.message and 'Every other row went through' in job.message
    edit(D[4], *rows())
    seen = []
    job = checks.start('Checking', ADMIN)
    while not job.finished:
        seen.append(job.percent)
        time.sleep(0.005)
    assert job.kind == 'success', job.message
    assert job.message == f'Checks finished. Fixed: P002 on {D[4]} (Sex changed). Every row passed and went through.'
    assert seen == sorted(seen) and len(set(seen)) > 3 and max(seen) < 100 and job.percent == 100
    assert checks.unchecked_days() == [] and store.latest_run()['review']['held_rows'] == []
    with store.connect() as con:
        assert con.one('SELECT sex FROM core.daily_rows WHERE patient_id = ? AND extract_date = CAST(? AS DATE)', ['P002', D[4]]) == 'M'


def test_runs_take_turns_and_an_error_is_said_not_lost():
    order = []

    def work(name, fail=False):
        def go(job):
            order.append(f'{name} starts')
            time.sleep(0.05)
            order.append(f'{name} ends')
            if fail:
                raise RuntimeError('disk')
        return go
    a, b = runner.start('a', ADMIN, work('a', fail=True)), runner.start('b', ADMIN, work('b'))
    finished(a), finished(b)
    assert order in (['a starts', 'a ends', 'b starts', 'b ends'], ['b starts', 'b ends', 'a starts', 'a ends'])
    assert a.kind == 'error' and 'Everything you saved is kept' in a.message and b.kind == 'success'


def test_a_failed_run_says_what_you_saved_is_kept():
    kind, text = checks.result([], [], {'status': 'FAILED', 'stopped_at': 'Medallion'})
    assert kind == 'error' and 'Medallion' in text and 'is kept' in text


# ---- a coverage change saved without its form: only that row is held, nothing is lost
def moved(cov='Medicare'):
    return [line('P001', D[4]), line('P002', D[4], coverage_type=cov), line('P003', D[4])]


def hold_p002():
    found = coverage_cases.detect([('save_day', {'raw': HEADER + ''.join(moved())})])
    day(D[4], *moved())
    return [(c, coverage_cases.submit(c, None, ADMIN, later=True)) for _, c in found]


def test_a_change_without_its_form_holds_only_its_own_row():
    start()
    (change, cid), = hold_p002()
    assert coverage_cases.get(cid)['status'] == 'form_needed'
    with store.connect() as con:
        assert con.one("SELECT count(*) FROM notifications WHERE to_role = 'verifier'") == 0      # nothing to verify yet
    verifier = {'username': 'vera', 'name': 'Vera', 'role': 'verifier'}
    with pytest.raises(ValueError, match='not waiting'):
        coverage_cases.check_decision(cid, verifier, 'Verified')
    record = pipeline.run()
    assert {(r['patient_id'], r['reason']) for r in record['review']['held_rows']} == {('P002', 'coverage_unverified')}
    assert record['status'] == 'YELLOW' and len(store.read_day(store.files_by_date()[D[4]][0])[0]) == 3    # still in the day
    assert coverage_cases.drop_unneeded() == []
    assert coverage_cases.submit(change, None, ADMIN) == cid                # the form came in: the same case goes on
    assert coverage_cases.get(cid)['status'] == 'awaiting_verification'
    coverage_cases.decide(cid, verifier, 'Verified')
    assert pipeline.run()['status'] == 'GREEN'


def test_putting_back_the_coverage_on_record_needs_no_form():
    start()
    (_, cid), = hold_p002()
    rows = lambda cov: [('write_day', {'raw': HEADER + ''.join(moved(cov))})]
    assert coverage_cases.detect(rows('Medicare')) == []                    # the same value again asks nothing twice
    assert coverage_cases.detect(rows('Commercial')) == []                  # back to the coverage on record
    assert [(c['old_value'], c['new_value']) for _, c in coverage_cases.detect(rows('Medicaid'))] == [('Commercial', 'Medicaid')]
    with store.connect() as con:
        con.execute("UPDATE coverage_cases SET status = 'verified' WHERE case_id = ?", [cid])
    assert [(c['old_value'], c['new_value']) for _, c in coverage_cases.detect(rows('Commercial'))] == [('Medicare', 'Commercial')]


def test_correcting_the_coverage_instead_closes_the_case():
    start()
    (_, cid), = hold_p002()
    finished(checks.start('Checking', ADMIN))
    edit(D[4], *moved('Commercial'))
    job = finished(checks.start('Checking', ADMIN))
    assert job.kind == 'success', job.message
    assert coverage_cases.get(cid)['status'] == 'cancelled'
    assert 'no form is needed' in coverage_cases.log(cid).iloc[-1]['detail']
