# Run status from held rows, empty rows ignored, and the patient ID mix-up check before a day is saved.
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import entry_checks, pipeline
from patient_checks import parse_text

RECORDS = {'P004': {'birth_date': '1949-03-22', 'sex': 'M', 'region': 'Midwest', 'coverage_type': 'Medicare',
                    'facility_id': 'F003', 'admission_type': 'Emergency', 'seen_on': '2026-11-14'}}


def test_green_only_when_every_row_passed():
    assert pipeline.run_status('GREEN', False, 0, 300) == 'GREEN'
    assert pipeline.run_status('GREEN', False, 9, 300) == 'YELLOW'
    assert pipeline.run_status('GREEN', False, 300, 300) == 'RED'
    assert pipeline.run_status('RED', False, 0, 300) == 'RED'
    assert pipeline.held_count([{'batch_date': 'd', 'patient_id': 'P004', 'source_file': 'f'}] * 2) == 1


def test_a_row_left_empty_is_ignored():
    df, malformed = parse_text('patient_id,birth_date,sex,extract_date,run_date\n'
                               'P001,1958-04-02,F,2026-11-17,2026-11-17\n,,,2026-11-17,2026-11-17\n')
    assert list(df['patient_id']) == ['P001'] and not malformed


def test_details_that_dont_match_the_patient_id_are_a_possible_mixup():
    df = pd.DataFrame({'patient_id': ['P004', 'P004', 'P099'], 'birth_date': ['08/14/1952', '03/22/1949', '01/01/1990'],
                       'sex': ['F', 'M', 'F']})
    found = entry_checks.identity_conflicts(df, RECORDS)
    assert [(c['pos'], c['fields']) for c in found] == [(0, ['birth_date', 'sex'])]
    assert 'wrong patient ID' in entry_checks.conflict_text(found[0])
