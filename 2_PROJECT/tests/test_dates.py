# Dates in daily CSVs: MM/DD/YYYY is the standard; other readable formats are converted, not held as bad rows.
from datetime import date
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engineering'))
import core_rules, dates


def test_readable_formats_are_converted():
    for v in ('03/22/1985', '3/22/1985', '1985/03/22', '22-03-1985', '1985-03-22', 'March 22, 1985'):
        assert dates.stored(v) == '1985-03-22' and dates.shown(v) == '03/22/1985', v


def test_bad_dates_are_reported_in_month_day_year_terms():
    row = dict(patient_id='P001', birth_date='1985-02-30', sex='F', region='South', coverage_type='Medicare',
               facility_id='F001', admission_type='Elective', extract_date='11/16/2026')
    assert core_rules.check_row(row, date(2026, 12, 5)) == ["birth_date '1985-02-30' is not a real calendar date"]
    assert core_rules.check_row(row | {'birth_date': '2027-01-15'}, date(2026, 12, 5)) == \
        ['birth_date 01/15/2027 is in the future']
    assert core_rules.check_row(row | {'birth_date': '1985/03/22'}, date(2026, 12, 5)) == []


def test_csv_text_unchanged_when_nothing_to_convert():
    raw = 'patient_id,birth_date,extract_date\nP001,1985-03-22,2026-11-16\n'
    assert dates.normalize_csv(raw) is raw
    assert dates.normalize_csv(raw.replace('1985-03-22', '03/22/1985')) == raw


def test_a_two_digit_year_is_this_century_unless_that_is_later_than_this_year():
    now = date.today().year % 100
    assert dates.stored('12/16/81') == dates.stored('12/16/1981') == '1981-12-16'
    assert dates.stored(f'1/2/{now:02d}') == f'20{now:02d}-01-02'
    assert dates.stored(f'1/2/{now + 1:02d}') == f'19{now + 1:02d}-01-02'
    assert dates.parse('12/16/181') is None and dates.parse('02/30/81') is None
