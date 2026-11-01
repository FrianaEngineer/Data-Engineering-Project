# Checks the extract_date of every day in the daily inputs (DuckDB, see engineering/daily_inputs.py;
# day names don't matter). Each day's
# date is its most common valid extract_date, the same batch date incremental_load.py uses. Fails if
#  - a file has no valid extract_date at all,
#  - two files have the same extract_date,
#  - a calendar day between the first and last extract_date has no file,
#  - a row's extract_date is a valid date but not its day's date (the row belongs to another day).
# A missing day matters because a patient admitted and discharged inside the gap never shows up, and
# a patient admitted on the missing day looks like they were admitted the day after. A duplicated day
# would count the same patients twice. A row dated another day is in the wrong day: it would be counted
# on a day the patient may not have been in hospital. A blank or malformed extract_date in a row is a value
# problem, left to incremental_load.py (missing_ / invalid_extract_date).
import csv
import io
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engineering'))
import daily_inputs


def parse(text):
    try:
        return datetime.strptime((text or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def file_dates():
    # {day name: date, or None if the day has no valid extract_date}
    dates = {}
    for day in sorted(daily_inputs.days(), key=lambda d: d.name):
        rows = csv.DictReader(io.StringIO(daily_inputs.text(day.name), newline=''))
        found = Counter(d for d in (parse(r.get('extract_date')) for r in rows) if d)
        dates[day.name] = found.most_common(1)[0][0] if found else None
    return dates


# {day name: [(row number, patient_id, extract_date)]} for rows dated another day than their day's date.
def wrong_day_rows(dates):
    found = {}
    for name, day in dates.items():
        if day is None:
            continue
        rows = csv.DictReader(io.StringIO(daily_inputs.text(name), newline=''))
        bad = [(n, (r.get('patient_id') or '').strip(), d) for n, r in enumerate(rows, 1)
               if (d := parse(r.get('extract_date'))) and d != day]
        if bad:
            found[name] = bad
    return found


def problems(dates):
    found = []
    for name, day in dates.items():
        if day is None:
            found.append(f'NO DATE    {name} has no valid extract_date')

    by_day = {}
    for name, day in dates.items():
        if day:
            by_day.setdefault(day, []).append(name)
    for day, names in sorted(by_day.items()):
        if len(names) > 1:
            found.append(f'DUPLICATE  {day} in {", ".join(names)}')

    if by_day:
        day, last = min(by_day), max(by_day)
        while day <= last:
            if day not in by_day:
                before, after = by_day.get(day - timedelta(days=1), ['?']), by_day.get(day + timedelta(days=1), ['?'])
                found.append(f'MISSING    {day} (between {", ".join(before)} and {", ".join(after)})')
            day += timedelta(days=1)
    for name, rows in wrong_day_rows(dates).items():
        for n, pid, d in rows:
            found.append(f'WRONG DAY  {name} ({dates[name]}) row {n} {pid or "(no patient_id)"} is dated {d}')
    return found


if __name__ == '__main__':
    daily_inputs.require_database()
    dates = file_dates()
    if not dates:
        sys.exit('No days in the daily inputs')
    valid = [d for d in dates.values() if d]
    found = problems(dates)
    if valid:
        print(f'Checked {len(dates)} days, {min(valid)} to {max(valid)}')
    for line in found:
        print(f'  {line}')
    sys.exit(1 if found else 0)
