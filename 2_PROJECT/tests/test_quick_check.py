# The quick check (engineering/quick_check.py) next to the full run: after any change both have to say the same, only the
# patients with a new or edited row are checked, and nothing but an admin's choice makes automatic runs use it.
# The pipeline writes its results into the project folder, so every test runs in a copy of it.
# Usage:  uv run pytest 2_PROJECT/tests/test_quick_check.py   (from the repo root)
from pathlib import Path
import json, shutil

import pytest

from test_core_wiring import ADMIN, HEADER, facilities
import ask, auth, core_rules, core_sync, daily_inputs, events, pipeline, quick_check, recent_cache, store

PROJECT = Path(__file__).resolve().parents[1]
ALL_STEPS = pipeline.STEPS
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


# ---- the full run's own check that a later day never changes a finished admission (run_patient_tracking.py) ----
def late_release():
    """P004 is in hospital from day 2, but no row of theirs is released before day 5: the admission then appears with its
    real start, before P003's, which was finished by then and moves up one number."""
    facilities()
    day(D[0], line('P001', D[0]))
    day(D[1], line('P001', D[1]), line('P004', D[1], region='Mars'))
    day(D[2], line('P001', D[2]), line('P003', D[2]), line('P004', D[2], region='Mars'))
    day(D[3], line('P001', D[3]), line('P004', D[3], region='Mars'))


def test_a_stay_released_late_does_not_fail_the_run(project):
    late_release()
    assert pipeline.run()['status'] in ('YELLOW', 'RED')
    day(D[4], line('P001', D[4]), line('P004', D[4]))
    r = pipeline.run()
    assert r['steps'][0]['returncode'] == 0, r['steps'][0]['stdout'][-400:]
    assert r['status'] != 'FAILED' and r['check']['compared']['same']
    stays = [s.split(',')[:4] for s in (project / 'data/bronze/admissions.csv').read_text().splitlines()[1:]]
    assert stays == [['A001', 'P001', 'F001', D[0]], ['A002', 'P004', 'F001', D[1]], ['A003', 'P003', 'F001', D[2]]]


@pytest.mark.parametrize('column, value', [('discharge_date', D[3]), ('facility_id', 'F009'), ('admission_id', 'A009'),
                                           ('admit_date', D[1]), (None, None)])
def test_a_finished_admission_that_really_changed_still_fails_the_run(column, value, monkeypatch):
    import run_patient_tracking as full
    late_release()
    day(D[4], line('P001', D[4]), line('P004', D[4]))
    files = daily_inputs.days()
    held = {(f.source, 'P004') for f in files[1:4]}
    _, admissions, _, _ = full.build_bronze(files, held)
    p003 = admissions['patient_id'] == 'P003'
    changed = admissions[~p003] if column is None else admissions.assign(**{column: admissions[column].mask(p003, value)})

    def passes(adm):
        monkeypatch.setattr(full, 'results', [])
        full.test_up_to_day(files, adm, held)
        return all(full.results)
    assert passes(admissions) and not passes(changed)


def test_days_with_every_row_held_do_not_fail_the_run():
    facilities()
    for d in D[:3]:
        day(d, line('P001', d, region='Mars'), line('P002', d, region='Mars'))
    day(D[3], line('P001', D[3]), line('P002', D[3]))
    r = pipeline.run()
    assert r['steps'][0]['returncode'] == 0, (r['steps'][0]['stdout'] + r['steps'][0]['stderr'])[-600:]
    assert r['status'] != 'FAILED'


# ---- 1,000 admissions and more: A1000 comes after A999, not between A100 and A101 ---------------------------------
# ---- the files and the core call the same stay by the same number, and every row stays with its own patient ----
def numbers():
    with store.connect() as con:
        core = {(p, str(d)[:10]): a for a, p, d in con.rows('SELECT admission_id, patient_id, admit_date FROM core.admissions')}
        gold = {(p, d): a for a, p, d in con.rows('SELECT admission_id, patient_id, admit_date FROM gold_decision_ready_admissions')}
        assert core_rules.audit(con) == {}
    return core, gold


@pytest.mark.parametrize('how', ['full', 'quick'])
def test_patients_admitted_the_same_day_get_the_same_number_in_any_row_order(how):
    facilities()
    day(D[0], line('P003', D[0]), line('P001', D[0]))
    assert pipeline.run()['status'] == 'GREEN'
    day(D[1], line('P004', D[1]), line('P003', D[1]), line('P002', D[1]), line('P001', D[1]))
    assert pipeline.run(how=how)['status'] == 'GREEN'
    core, gold = numbers()
    assert core == gold == {('P001', D[0]): 'A001', ('P003', D[0]): 'A002', ('P002', D[1]): 'A003', ('P004', D[1]): 'A004'}
    with store.connect() as con:
        rows = con.rows('SELECT patient_id, birth_date, sex, region, coverage_type, facility_id, admission_type FROM core.daily_rows')
    assert len(rows) == 6 and all(','.join(map(str, r[1:])) == VALUES[r[0]] for r in rows)


def test_a_number_never_means_two_patients_when_the_core_has_other_stays():
    # P003 changes admission type during the stay (two stays in the files, one in the core), and P004 is released late.
    late_release()
    day(D[4], line('P001', D[4]), line('P004', D[4]))
    edit(D[2], line('P001', D[2], admission_type='Urgent'), line('P003', D[2]), line('P004', D[2], region='Mars'))
    assert pipeline.run()['released']
    core, gold = numbers()
    whose = {a: p for (p, _), a in gold.items()}
    assert len(gold) > len(core) and all(whose.get(a, p) == p for (p, _), a in core.items())
    with store.connect() as con:                           # the core opens a stay the files don't have
        new = core_rules._next_admission(con, 'P002', D[4])
    assert new not in core.values() and new not in gold.values()


def test_two_patients_whose_ids_were_swapped_are_held():
    start()
    swapped = [line('P001', D[4]).replace('P001', 'P002'), line('P002', D[4]).replace('P002', 'P001'), line('P003', D[4])]
    day(D[4], *swapped)
    held = {r['patient_id'] for r in pipeline.run()['review']['held_rows']}
    assert held == {'P001', 'P002'}
    with store.connect() as con:
        assert con.rows('SELECT patient_id FROM core.daily_rows WHERE extract_date = ?', [D[4]]) in ([('P003',)], [])
        assert dict(con.rows('SELECT patient_id, sex FROM core.patient_master')) == {'P001': 'F', 'P002': 'M', 'P003': 'F'}


def many(d, first, last):
    day(d, *(f'P{n:04d},1960-05-01,F,South,Medicare,F001,Emergency,{d}\n' for n in range(first, last + 1)))


def test_the_pipeline_works_past_1000_admissions(project, monkeypatch):
    """All nine steps, from 998 admissions to 1,003, with the full run and the quick check."""
    monkeypatch.setattr(pipeline, 'STEPS', ALL_STEPS)
    facilities()
    many(D[0], 1, 998)
    many(D[1], 2001, 2001)
    r = pipeline.run()
    assert r['status'] == 'GREEN', (r['failed'], r['steps'][0]['stdout'][-300:])
    many(D[2], 3001, 3003)                                 # A1000 to A1002
    r = pipeline.run()
    assert r['status'] == 'GREEN' and r['check']['compared']['same'], (r['failed'], r['steps'][0]['stdout'][-300:])
    many(D[3], 4001, 4001)
    r = pipeline.run(how='quick')
    assert r['status'] == 'GREEN' and r['check']['how'] == 'quick'
    ids = [s.split(',')[0] for s in (project / 'data/bronze/admissions.csv').read_text().splitlines()[1:]]
    assert ids == [f'A{n:03d}' for n in range(1, 1004)]
    assert pipeline.run(how='full')['check']['compared']['same']
    with store.connect() as con:
        assert con.one('SELECT count(*) FROM core.admissions') == 1003
        assert core_rules.audit(con) == {}
        assert core_rules._next_admission(con, 'P9999', D[3]) == 'A1004'
        left = core_rules.pending_discharges(con)['admission_id'].tolist()
    listed = ask.released()['adm']['admission_id'].tolist()
    assert listed == ids                                   # in number order, not A100, A1000, A101
    assert 'A1000' in left and left == [i for i in ids if i in set(left)]


def test_numbers_out_of_order_past_1000_still_fail_the_run(monkeypatch):
    import run_patient_tracking as full
    facilities()
    many(D[0], 1, 999)
    many(D[1], 2001, 2003)
    files = daily_inputs.days()
    patients, admissions, daily, _ = full.build_bronze(files, set())

    def failed(adm):
        monkeypatch.setattr(full, 'results', [])
        full.test_bronze(patients, adm, daily, files)
        return full.results.count(False)
    assert failed(admissions) == 0
    swapped = admissions['admission_id'].replace({'A999': 'A1000', 'A1000': 'A999'})
    assert failed(admissions.assign(admission_id=swapped)) == 1
    twice = admissions['admission_id'].replace({'A1000': 'A999'})
    assert failed(admissions.assign(admission_id=twice)) == 1

