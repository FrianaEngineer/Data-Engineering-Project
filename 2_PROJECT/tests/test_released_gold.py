# Pages show the released gold from the database, so they work when the pipeline's files are gone: they are not in git, and
# a hosted app starts on an empty disk.
# Usage:  uv run pytest 2_PROJECT/tests/test_released_gold.py   (from the repo root)
import re

import pandas as pd
import pytest

import events, pipeline, store

STAYS = pd.DataFrame([
    {'admission_id': 'A001', 'patient_id': 'P001', 'facility_id': 'F001', 'admission_type': 'Urgent',
     'admit_date': '2026-11-01', 'discharge_date': '2026-11-03', 'length_of_stay': '2'},
    {'admission_id': 'A002', 'patient_id': 'P001', 'facility_id': 'F002', 'admission_type': 'Elective',
     'admit_date': '2026-11-06', 'discharge_date': '', 'length_of_stay': ''}])


@pytest.fixture
def no_files(app_db, tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)


def test_released_gold_comes_from_the_database_without_any_files(no_files):
    assert store.released('decision_ready_admissions').empty       # nothing released yet, and no file
    store.publish('RUN_1', {'decision_ready_admissions': STAYS})
    pd.testing.assert_frame_equal(store.released('decision_ready_admissions'), STAYS, check_dtype=False)


def test_the_database_wins_over_a_file_from_another_run(no_files, tmp_path):
    path = tmp_path / store.RELEASED['decision_ready_admissions']
    path.parent.mkdir(parents=True)
    STAYS.head(1).to_csv(path, index=False)
    assert len(store.released('decision_ready_admissions')) == 1   # run from the command line, never released
    store.publish('RUN_1', {'decision_ready_admissions': STAYS})
    assert len(store.released('decision_ready_admissions')) == 2


def test_a_runs_events_are_built_without_files(no_files):
    store.publish('RUN_1', {'decision_ready_admissions': STAYS})
    found = events.build({'review': {'held_rows': []}})
    assert [e['event'] for e in found] == ['Admitted', 'Discharged', 'Readmitted']


def test_missing_files_are_not_listed_as_added_rows(no_files, monkeypatch):
    store.publish('RUN_1', {'decision_ready_admissions': STAYS})
    monkeypatch.setattr(store, 'runs', lambda: pd.DataFrame({'run_id': ['RUN_1']}))
    gold = store.RELEASED['decision_ready_admissions']
    after = pipeline.snapshot()
    after['csv'][gold] = STAYS
    after['csv']['data/bronze/admissions.csv'] = STAYS
    found = pipeline.changes(pipeline.before_run(), after)
    assert found['tables'] == {} and found['values'] == {}
    assert 'data/bronze/admissions.csv' in found['not_compared'] and gold not in found['not_compared']


def test_no_page_reads_a_file_the_pipeline_makes():
    text = (pipeline.Path(__file__).parents[1] / 'app/streamlit_app.py').read_text()
    assert set(re.findall(r"read_(?:csv|json)\('([^']+)'", text)) == {'data/bronze/facilities.csv'}     # in git
