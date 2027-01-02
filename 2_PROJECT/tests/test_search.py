# The search bar: what it reads in the words typed, and that each role only gets what it may already see.
import pytest

import auth, daily_inputs, pipeline, search
from test_quick_check import D, project, start   # noqa: F401 (project is a fixture)

PLACES = [('F001', 'Lakeside Medical'), ('F002', 'Hilltop Clinic'), ('F003', 'Lakeside North')]


@pytest.mark.parametrize('text, patient, facility, date', [
    ('P042', 'P042', None, None), ('p42', 'P042', None, None), ('patient P 7', 'P007', None, None),
    ('F001', None, 'F001', None), ('hilltop', None, 'F002', None), ('Lakeside North', None, 'F003', None),
    ('12/29/2026', None, None, '2026-12-29'), ('12/29/26', None, None, '2026-12-29'), ('2026-12-29', None, None, '2026-12-29'),
    ('Dec 29, 2026', None, None, '2026-12-29'), ('29 December 2026', None, None, '2026-12-29'),
    ('hilltop on 12/29/2026', None, 'F002', '2026-12-29'), ('P042 12/29/2026', 'P042', None, '2026-12-29'),
    ('lakeside', None, None, None), ('02/30/2026', None, None, None), ("'; DROP TABLE flags; --", None, None, None),
])
def test_what_is_read(text, patient, facility, date):
    got = search.read(text, PLACES)
    assert (got['patient'], got['facility'], got['date']) == (patient, facility, date)


def can(role):
    return lambda p: p in auth.ROLES[role][1]


def test_answers_come_from_the_database():
    start()
    _, (a,) = search.find('p2', can('receptionist'))
    assert a['title'] == 'Patient P002' and dict(a['facts'])['Coverage'] == 'Commercial'
    assert dict(a['facts'])['Birth date'] == '02/03/1971'
    (stay,), = [rows for h, rows in a['tables'] if h == 'Admissions']
    assert stay['Admitted'] == '11/01/2026' and stay['Facility'].startswith('F002')
    _, (f,) = search.find('F001 11/02/2026', can('admin'))
    assert [r['Patient'] for r in f['tables'][0][1]] == ['P001', 'P003']
    _, (d,) = search.find('11/03/2026', can('admin'))
    assert dict(d['facts'])['Rows entered'] == '3' and [r['Patient'] for r in d['tables'][0][1]] == ['P001', 'P003', 'P002']   # by facility
    assert search.find('P999', can('admin'))[1][0]['title'] == 'No patient P999'
    assert search.find('11/20/2026', can('admin'))[1][0]['note'] == 'No patient list is stored for this day.'


@pytest.mark.parametrize('role', ['verifier', 'auditor'])
def test_a_role_without_patient_lists_gets_none(role):
    start()
    for text in ('P002', 'F001', '11/03/2026'):
        for a in search.find(text, can(role))[1]:
            assert a['facts'] == [] and 'Patients' not in [h for h, _ in a['tables']] and 'Admissions' not in [h for h, _ in a['tables']]
