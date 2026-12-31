# The order raw day -> pipeline -> human review -> core (app/core_sync.py): a saved day reaches the core only after
# a released (GREEN or YELLOW) pipeline run checked it, and only the rows that run didn't hold.
# Runs are recorded by hand (store.save_run + core_sync.after_run, as pipeline.run() does), so no pipeline script
# runs and the project's outputs are never written. Runs on a temporary DuckDB and on the Postgres test database.
# Usage:  uv run pytest 2_PROJECT/tests/test_core_wiring.py   (from the repo root)
from datetime import date
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import store, daily_inputs, approvals, core_sync, flags, auth
import core_rules

HEADER = 'patient_id,birth_date,sex,region,coverage_type,facility_id,admission_type,extract_date\n'
P1 = 'P001,1958-04-02,F,South,Medicare,F001,Emergency,{d}\n'
P4 = 'P004,1949-03-22,M,Midwest,Medicare,F001,Emergency,{d}\n'
D1, D2 = '2026-11-01', '2026-11-02'
ADMIN = {'username': 'admin1', 'name': 'Admin', 'role': 'admin'}


@pytest.fixture(autouse=True)
def temp_db(app_db, monkeypatch):   # on DuckDB and on Postgres (tests/conftest.py)
    monkeypatch.setattr(core_sync, '_actor', lambda: ('rec', 'receptionist'))
    monkeypatch.setattr(approvals, 'today', lambda: '2026-11-01')
    monkeypatch.setattr(auth, 'user', lambda: ADMIN)


def facilities():
    with core_sync.session() as c:
        for fid in ('F001', 'F002'):
            core_rules.add_facility(c, fid, f'Facility {fid}', 'RUN_D1', role='admin')


def save(day, *rows):
    payload = dict(raw=HEADER + ''.join(r.format(d=day) for r in rows), date=day, source='upload test')
    return approvals.change('save_day', payload, f'Save {day}', {'username': 'rec', 'name': 'Rec', 'role': 'receptionist'})


def run(run_id, status='GREEN', held=()):
    """A pipeline run record over the days as stored now, holding (date, patient_id) rows, as pipeline.run() saves it."""
    record = {'run_id': run_id, 'started_at': f'2026-11-0{len(run_id)}T08:00:00', 'status': status,
              'released': status in ('GREEN', 'YELLOW'),
              'day_files': dict(store.query('SELECT batch_date, sha256 FROM day_files').values.tolist()),
              'review': {'held_rows': [{'batch_date': d, 'patient_id': p, 'source_file': '', 'reason': 'sex_changed'}
                                       for d, p in held]}}
    store.save_run(record)
    return core_sync.after_run(record)


def core(sql):
    with core_sync.session() as c:
        return c.rows(sql)


def patients_on(day):
    return [r[0] for r in core(f"SELECT patient_id FROM core.daily_rows WHERE extract_date = DATE '{day}' ORDER BY 1")]


def build():
    facilities()
    core_sync.build_from_app_days()


def test_a_saved_day_waits_for_a_released_run():
    facilities()
    save(D1, P1, P4)
    assert patients_on(D1) == []                                   # saved as submitted, not in the core yet
    run('R1')
    assert patients_on(D1) == ['P001', 'P004']


def test_rows_the_pipeline_held_stay_out_of_the_core():
    facilities()
    save(D1, P1, P4)
    run('R1', held=[(D1, 'P004')])
    assert patients_on(D1) == ['P001']
    assert core('SELECT patient_id FROM core.patient_master') == [('P001',)]
    assert core('SELECT count(*) FROM core.review_items') == [(0,)]   # the pipeline's hold isn't counted twice


def test_a_red_or_failed_run_leaves_the_core_as_it_was():
    facilities()
    save(D1, P1, P4)
    run('R1')
    save(D2, P1)
    for i, status in enumerate(('RED', 'FAILED')):
        run('R2' + 'x' * i, status)
        assert patients_on(D2) == [] and patients_on(D1) == ['P001', 'P004']
    run('R4xx')
    assert patients_on(D2) == ['P001']


def test_a_day_changed_after_the_run_waits_for_the_next_one():
    facilities()
    save(D1, P1)
    record = {'day_files': dict(store.query('SELECT batch_date, sha256 FROM day_files').values.tolist())}
    approvals._apply('write_day', {'name': 'day1_patients.csv', 'raw': HEADER + (P1 + P4).format(d=D1),
                                   'source': 'edit'}, '')
    import db_init
    assert db_init.released_days(dict(record, review={})) == []       # the stored day isn't the one the run checked


def test_building_needs_a_released_run_and_follows_it():
    facilities()
    save(D1, P1, P4)
    with pytest.raises(ValueError, match='no GREEN or YELLOW'):
        core_sync.build_from_app_days()
    store.save_run({'run_id': 'R1', 'started_at': '2026-11-01T08:00:00', 'status': 'YELLOW', 'released': True,
                    'day_files': dict(store.query('SELECT batch_date, sha256 FROM day_files').values.tolist()),
                    'review': {'held_rows': [{'batch_date': D1, 'patient_id': 'P004'}]}})
    core_sync.build_from_app_days()
    assert patients_on(D1) == ['P001']


def test_core_decisions_survive_the_next_run():
    facilities()
    save(D1, P1, 'P010,1990-01-01,F,West,Commercial,F009,Elective,{d}\n')
    run('R1')                                                         # the pipeline doesn't check facilities
    assert core("SELECT kind FROM core.review_items WHERE status = 'open'") == [('unknown_facility',)]
    with core_sync.session() as c:
        core_rules.add_facility(c, 'F009', 'West Annex', 'RUN_D1', role='admin')
    core_sync.resolve(core("SELECT review_id FROM core.review_items")[0][0], True)
    assert patients_on(D1) == ['P001', 'P010']
    run('R2')                                                         # rebuilt: the decision is re-applied
    assert patients_on(D1) == ['P001', 'P010']


def test_an_accepted_row_resolves_its_flag():
    save(D1, P1)
    daily_inputs.accept_row('P001', D1, 'sex_changed', {'patient_id': 'P001', 'birth_date': '1958-04-02', 'sex': 'F',
                                                        'region': 'South', 'coverage_type': 'Medicare',
                                                        'extract_date': D1}, ADMIN, 'checked the ID card')
    assert daily_inputs.accepted_rows() == {('P001', D1, 'sex_changed'): daily_inputs.row_sha(
        {'patient_id': 'P001', 'birth_date': '1958-04-02', 'sex': 'F', 'region': 'South', 'coverage_type': 'Medicare',
         'extract_date': D1})}
    with pytest.raises(ValueError, match='correct the row'):
        daily_inputs.accept_row('P001', D1, 'invalid_region', {}, ADMIN, 'x')
    with store.connect() as con:
        out = flags._outcome(con, {'patient_id': 'P001', 'batch_date': D1, 'rule': 'sex_changed',
                                   'last_seen_at': None, 'last_seen_run': None}, {D1}, 'R2')
    assert out[:2] == ('resolved', 'accepted') and 'checked the ID card' in out[2]


def test_the_core_step_failing_never_breaks_a_run(monkeypatch):
    facilities()
    save(D1, P1)
    def broken(*a, **k):
        raise RuntimeError('core down')
    monkeypatch.setattr(core_rules, 'ingest_day', broken)
    assert run('R1') is None and len(store.list_days()) == 1


def test_nothing_happens_before_the_core_is_built():
    save(D1, P1)
    assert run('R1') is None


def test_prefill_and_admission_id_column():
    facilities()
    save(D1, P1)
    run('R1')
    with core_sync.session() as c:
        prefill = c.df('SELECT * FROM core.daily_prefill')
    uploaded = core_sync.prefill_csv(prefill, D2)
    assert uploaded.splitlines()[1] == 'P001,A001,1958-04-02,F,South,,Medicare,F001,Emergency,2026-11-02'
    assert 'admission_id' not in core_sync.without_admission_id(uploaded).splitlines()[0]


def test_upload_page_preview_keeps_nothing():
    facilities()
    pv = core_sync.preview_day(HEADER + 'P001,1958-04-02,F,South,Medicare,F009,Emergency,2026-11-01\n', 'day1_patients.csv')
    assert list(pv['reviews']['kind']) == ['unknown_facility']
    assert core('SELECT count(*) FROM core.day_uploads') == [(0,)]


def test_a_row_accepted_in_review_isnt_asked_about_again_by_the_core():
    facilities()
    save(D1, P4)
    save(D2, P4.replace(',M,', ',F,'))                    # sex changed: the pipeline would hold it
    values = {'patient_id': 'P004', 'birth_date': '1949-03-22', 'sex': 'F', 'region': 'Midwest',
              'coverage_type': 'Medicare', 'extract_date': D2}
    daily_inputs.accept_row('P004', D2, 'sex_changed', values, ADMIN, 'checked the chart')
    run('R1')                                             # accepted, so the pipeline released it
    assert patients_on(D2) == ['P004']
    assert core("SELECT status FROM core.review_items WHERE stage = 'identity'") == [('accepted',)]
    assert core("SELECT sex FROM core.patient_master") == [('F',)]
