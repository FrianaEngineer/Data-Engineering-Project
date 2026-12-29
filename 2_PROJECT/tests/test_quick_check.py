# The quick check (engineering/quick_check.py) next to the full run: after any change both have to say the same, only the
# patients with a new or edited row are checked, and nothing but an admin's choice makes automatic runs use it.
# The pipeline writes its results into the project folder, so every test runs in a copy of it.
# Usage:  uv run pytest 2_PROJECT/tests/test_quick_check.py   (from the repo root)
from pathlib import Path
import json, shutil

import pytest

from test_core_wiring import ADMIN, HEADER, facilities
import auth, core_sync, daily_inputs, events, pipeline, quick_check, recent_cache, store

PROJECT = Path(__file__).resolve().parents[1]
D = [f'2026-11-{n:02d}' for n in range(1, 10)]
VALUES = {'P001': '1960-05-01,F,South,Medicare,F001,Emergency', 'P002': '1971-02-03,M,West,Commercial,F002,Elective',
          'P003': '1985-09-09,F,Midwest,Medicaid,F001,Urgent', 'P004': '1990-01-01,M,South,Medicaid,F001,Elective'}


@pytest.fixture(autouse=True)
def project(app_db, tmp_path, monkeypatch):   # on DuckDB and on Postgres (tests/conftest.py)
    root = tmp_path / 'project'
    for part in ('engineering', 'tests', 'data', 'outputs', 'db'):
        shutil.copytree(PROJECT / part, root / part, ignore=shutil.ignore_patterns('__pycache__', '*.duckdb*'))
    shutil.copy(PROJECT / 'run_patient_tracking.py', root)
    for module in (store, pipeline, events, quick_check):
        monkeypatch.setattr(module, 'ROOT', root)
    if app_db == 'duckdb':
        monkeypatch.setenv('DUCKDB_PATH', str(daily_inputs.DB_PATH))     # for the pipeline's own processes
    monkeypatch.setattr(core_sync, '_actor', lambda: ('ada', 'admin'))
    monkeypatch.setattr(auth, 'user', lambda: ADMIN)
    keep = ('Build bronze', 'Contract gate', 'SCD1 / SCD2', 'Medallion')   # the rest only reads what these write
    monkeypatch.setattr(pipeline, 'STEPS', [s for s in pipeline.STEPS if s[0] in keep])
    return root


def line(pid, d, **new):
    values = dict(zip(['birth_date', 'sex', 'region', 'coverage_type', 'facility_id', 'admission_type'], VALUES[pid].split(',')))
    return ','.join([pid, *{**values, **new}.values(), d]) + '\n'


def day(d, *lines):
    return daily_inputs.save_day(HEADER + ''.join(lines), d, 'test')


def edit(d, *lines):
    daily_inputs.write_day(store.files_by_date()[d][0], HEADER + ''.join(lines), 'test')


def start():
    facilities()
    for d in D[:4]:
        day(d, *(line(p, d) for p in ('P001', 'P002', 'P003')))
    assert pipeline.run()['status'] == 'GREEN'


def agreed(patients):
    """A full run; the quick check next to it looked at this many patients and said the same."""
    check = pipeline.run(how='full')['check']
    assert check['how'] == 'full' and check['compared']['same'], json.dumps(check['compared'])
    assert check['patients'] == patients
    return check


def test_the_two_agree_after_a_new_day_and_edits_to_old_days():
    start()
    day(D[4], line('P001', D[4]), line('P002', D[4], coverage_type='Medicare'), line('P004', D[4]))
    assert agreed(4)['left'] == ['P003']                   # 3 there now, and P003 who is gone
    edit(D[1], line('P001', D[1], sex='M'), line('P002', D[1]), line('P003', D[1]))
    agreed(1)                                              # only P001, although later days depend on this one
    edit(D[2], line('P001', D[2]), line('P002', D[2]), line('P002', D[2], region='South'), line('P003', D[2]), 'P004,oops\n')
    agreed(2)
    edit(D[0], line('P001', D[0]), line('P002', D[0]), ',' + VALUES['P003'] + f',{D[0]}\n')
    agreed(2)                                              # P003's row, now with no patient ID
    agreed(0)


def test_the_two_agree_after_a_day_is_taken_out_and_after_decisions():
    start()
    day(D[4], line('P001', D[4]))
    day(D[5], line('P001', D[5]), line('P002', D[5], birth_date='1955-05-05'))
    agreed(3)
    assert agreed(0)['compared']['patients'] == 0
    row = next(r for r in store.latest_run()['review']['held_rows'] if r['patient_id'] == 'P002')
    assert row['reason'] == 'birth_date_changed'
    daily_inputs.accept_row('P002', D[5], 'birth_date_changed', row, ADMIN, 'checked the ID card')
    daily_inputs.confirm_readmission('P002', D[5])
    agreed(1)
    store.archive_day(store.files_by_date()[D[5]][0], 'test')
    agreed(2)                                              # the two on it, and P001 is on the day before too


def test_quick_runs_one_after_the_other_end_where_the_full_run_does():
    start()
    pipeline.choose_check('quick', 'ada')
    edit(D[1], line('P001', D[1]), line('P002', D[1], sex='F'), line('P003', D[1]))
    r = pipeline.run()
    assert (r['check']['how'], r['check']['patients'], r['status']) == ('quick', 1, 'YELLOW')
    assert [(h['patient_id'], h['batch_date'], h['reason']) for h in r['review']['held_rows']] == [('P002', D[1], 'sex_changed')]
    day(D[4], line('P001', D[4]), line('P002', D[4]))
    r = pipeline.run()
    assert r['check']['how'] == 'quick' and r['check']['left'] == ['P003'] and len(r['review']['held_rows']) == 1
    edit(D[1], line('P001', D[1]), line('P002', D[1]), line('P003', D[1]))
    assert pipeline.run()['status'] == 'GREEN'
    flags = store.query('SELECT patient_id, rule, status FROM flags').values.tolist()
    assert ['P002', 'sex_changed', 'resolved'] in flags    # a quick run resolves a flag like a full one
    agreed(0)


def test_only_an_admins_choice_turns_it_on():
    start()
    assert pipeline.how_to_check() == 'full'
    for _ in range(3):
        agreed(0)
    assert pipeline.how_to_check() == 'full' and len(pipeline.comparisons()) == 3
    with pytest.raises(ValueError):
        pipeline.choose_check('sometimes', 'ada')
    pipeline.choose_check('quick', 'ada')
    assert pipeline.how_to_check() == 'quick'
    pipeline.choose_check('full', 'ada')
    assert pipeline.run()['check']['how'] == 'full'


def test_a_full_run_is_done_when_the_last_one_cannot_be_built_on(project):
    start()
    (project / 'outputs/quarantine.csv').write_text('patient_id\n')
    r = pipeline.run(how='quick')
    assert r['check']['how'] == 'full' and 'output files' in r['check']['why'] and r['status'] == 'GREEN'
    edit(D[1], line('P001', D[1]), line('P002', D[0]), line('P003', D[1]))          # a row dated another day
    r = pipeline.run(how='quick')
    assert r['check']['how'] == 'full' and 'dated another day' in r['check']['why'] and r['status'] == 'FAILED'
    edit(D[1], line('P001', D[1]), line('P002', D[1]), line('P003', D[1]))
    r = pipeline.run(how='quick')
    assert r['check']['how'] == 'full' and 'did not finish' in r['check']['why'] and r['status'] == 'GREEN'


def test_a_quick_check_that_fails_becomes_a_full_run(monkeypatch):
    start()
    monkeypatch.setattr(quick_check, 'write_plan', lambda p, folder, root=None: folder / 'nothing.json')
    r = pipeline.run(how='quick')
    assert r['check']['how'] == 'full' and 'failed at Build bronze' in r['check']['why'] and r['status'] == 'GREEN'
    assert r['steps'][0]['script'] == 'run_patient_tracking.py'


def test_something_the_quick_check_misses_is_shown(monkeypatch):
    start()
    real = quick_check.plan
    monkeypatch.setattr(quick_check, 'plan', lambda con, last: {**real(con, last), 'patients': [], 'rows': []})
    edit(D[1], line('P001', D[1], sex='M'), line('P002', D[1]), line('P003', D[1]))
    r = pipeline.run()
    found = r['check']['compared']
    assert not found['same'] and found['only_full'] == [['P001', D[1], 'sex_changed'], ['P001', D[2], 'previous_row_quarantined']] and found['only_quick'] == []
    assert [h['patient_id'] for h in r['review']['held_rows']] == ['P001']            # the full run's result is used
    assert pipeline.comparisons()[0] == json.loads(json.dumps(found))


def test_who_was_there_the_day_before_comes_from_redis_or_else_the_database(monkeypatch):
    start()
    day(D[4], line('P001', D[4]))
    asked, real = [], recent_cache.rows

    def rows(first, last):
        asked.append((first, last))
        return store.query('SELECT * FROM stored_rows WHERE batch_date = ? ORDER BY row_num', [first])
    monkeypatch.setattr(recent_cache, 'rows', rows)
    with store.connect() as con:
        cached = quick_check.plan(con, store.latest_run())
        monkeypatch.setattr(recent_cache, 'rows', real)     # Redis is off in the tests
        assert real(D[3], D[3]) is None
        stored = quick_check.plan(con, store.latest_run())
    assert (D[3], D[3]) in asked
    assert cached['left'] == stored['left'] == ['P002', 'P003'] and cached['patients'] == stored['patients']


def gates_page(monkeypatch, user):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(auth, 'user', lambda: user)
    at = AppTest.from_file(str(PROJECT / 'app/streamlit_app.py'), default_timeout=60)
    at.session_state['auth_user'], at.session_state['goto'], at.session_state['period_kept'] = user, 'gates', 'All dates'
    at.run()
    assert not at.exception, at.exception
    return at


def test_the_page_shows_the_comparison_and_an_admin_switches_there(monkeypatch):
    start()
    agreed(0)
    at = gates_page(monkeypatch, ADMIN)
    assert any('In use now: Full run' in m.value for m in at.markdown)
    assert any('1 run(s) compared, all the same' in m.value for m in at.success)
    at.button(key='switch_check').click().run()
    assert pipeline.how_to_check() == 'quick'
    assert any('In use now: Quick check' in m.value for m in at.markdown)
    at.button(key='switch_check').click().run()
    assert pipeline.how_to_check() == 'full'
    reception = gates_page(monkeypatch, {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'})
    assert 'switch_check' not in [b.key for b in reception.button]
