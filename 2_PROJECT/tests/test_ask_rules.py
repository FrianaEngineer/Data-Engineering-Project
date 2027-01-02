# Ask the data (app/ask_rules.py): questions are read by rules and answered from core.
import pandas as pd

import ask_rules

ADM = pd.DataFrame([
    ('A001', 'P001', 'F001', '2026-10-01', 'Elective', 'Medicare'),
    ('A002', 'P001', 'F002', '2026-10-02', 'Emergency', 'Commercial'),
    ('A003', 'P002', 'F001', '2026-10-03', 'Elective', 'Medicaid'),
    ('A004', 'P003', 'F001', '2026-10-04', 'Urgent', 'Medicaid'),
    ('A005', 'P001', 'F002', '2026-10-05', 'Elective', 'Commercial'),
], columns=ask_rules.ADM_COLS)
PAT = pd.DataFrame([('P001', 'Medicare'), ('P002', 'Medicaid'), ('P003', 'Medicaid'), ('P004', 'Commercial')],
                   columns=['patient_id', 'coverage_type'])
DATA = {'adm': ADM, 'pat': PAT, 'fac': {'F001': 'North Public Medical Center', 'F002': 'Central Public Medical Center'},
        'run': {'run_id': 'RUN_X', 'status': 'GREEN'}}


def test_reads_ids_and_shapes():
    assert ask_rules.read('how many times has p4 been admitted') == {
        'shape': 'patient_count', 'patient': 'P004', 'facility': None, 'type': False, 'cov': False}
    assert ask_rules.read('which patient has been admitted the most')['shape'] == 'top_patient'
    r = ask_rules.read('whats the most common admission and cov type in F001')
    assert (r['shape'], r['type'], r['cov'], r['facility']) == ('most_common', True, True, 'F001')
    assert ask_rules.read('most common coverage type in north', DATA['fac'])['facility'] == 'F001'


def test_patient_admissions():
    a = ask_rules.answer('how many times has P001 been admitted', DATA)
    assert a['kind'] == 'answer' and a['parts'][0]['fig'] == 3 and len(a['rows']) == 3
    assert ask_rules.summary(a) == 'P001 has been admitted 3 times'
    a = ask_rules.answer('how many times has P004 been admitted', DATA)
    assert a['parts'][0]['fig'] == 0 and "hasn't been admitted" in ask_rules.summary(a)


def test_unknown_ids_are_not_guessed():
    assert ask_rules.answer('how many times has P099 been admitted', DATA)['kind'] == 'missing'
    assert ask_rules.answer('most common admission type in F009', DATA)['kind'] == 'missing'
    assert ask_rules.answer('average length of stay', DATA)['kind'] == 'cant'


def test_top_patient_and_ties():
    assert ask_rules.summary(ask_rules.answer('which patient has been admitted the most', DATA)) == 'P001 has been admitted the most'
    a = ask_rules.answer('which patient has been admitted the most in F001', DATA)
    assert ask_rules.summary(a) == 'P001, P002 and P003 are tied for the most admissions in F001'


def test_most_common_admission_type():
    a = ask_rules.answer('what is the most common admission type', DATA)
    assert ask_rules.summary(a) == 'Elective is the most common'
    assert a['parts'][0]['rows'] == [('Elective', 3), ('Emergency', 1), ('Urgent', 1)]


def test_coverage_counts_patients_unless_a_facility_is_named():
    a = ask_rules.answer('what is the most common coverage type', DATA)
    assert a['by'] == 'Patients' and a['switch'] and ask_rules.summary(a) == 'Medicaid is the most common'
    a = ask_rules.answer('what is the most common coverage type', DATA, by='Admissions')
    assert a['by'] == 'Admissions' and ask_rules.summary(a) == 'Commercial and Medicaid are tied'
    a = ask_rules.answer('whats the most common admission and cov type in F001', DATA)
    assert a['by'] == 'Admissions' and not a['switch'] and len(a['rows']) == 3
    assert ask_rules.summary(a) == 'Elective is the most common in F001 · Medicaid is the most common in F001'


def test_nothing_released_yet(app_db):
    assert ask_rules.released() is None


# Gold numbers its admissions separately: here A001 and A002 are the other way round there. Coverage at admit must
# still be the right visit's.
def test_reads_core_and_matches_coverage_by_visit(app_db):
    import db_init, store
    with store.connect() as con:
        db_init.init(con)
        con.execute("INSERT INTO core.facilities VALUES ('F001', 'North Public Medical Center', 'R')")
        for pid, cov in (('P001', 'Medicare'), ('P002', 'Medicaid')):
            con.execute("INSERT INTO core.patient_master (patient_id, birth_date, sex, region, coverage_type, source_run_id) "
                        "VALUES (?, DATE '1980-01-01', 'F', 'South', ?, 'R')", [pid, cov])
        for aid, pid in (('A001', 'P001'), ('A002', 'P002')):
            con.execute("INSERT INTO core.admissions VALUES (?, ?, 'F001', DATE '2026-10-01', NULL, 'Elective', NULL, 'R')",
                        [aid, pid])
        con.write_frame('gold_admission_coverage', pd.DataFrame(
            [('A002', 'P001', '2026-10-01', 'Commercial'), ('A001', 'P002', '2026-10-01', 'Medicaid')],
            columns=['admission_id', 'patient_id', 'admit_date', 'coverage_at_admit']))
    adm = ask_rules.released()['adm'].set_index('admission_id')
    assert dict(adm['patient_id']) == {'A001': 'P001', 'A002': 'P002'}
    assert dict(adm['coverage_at_admit']) == {'A001': 'Commercial', 'A002': 'Medicaid'}
