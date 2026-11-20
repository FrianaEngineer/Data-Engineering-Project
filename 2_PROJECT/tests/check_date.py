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


# texts: {day name: raw CSV}, as daily_inputs.texts() gives it; read once when not passed. Every day is read over
# one connection: opening one per day made these checks slower with every day added.
def file_dates(texts=None):
    # {day name: date, or None if the day has no valid extract_date}
    texts = daily_inputs.texts() if texts is None else texts
    dates = {}
    for name in sorted(texts):
        rows = csv.DictReader(io.StringIO(texts[name], newline=''))
        found = Counter(d for d in (parse(r.get('extract_date')) for r in rows) if d)
        dates[name] = found.most_common(1)[0][0] if found else None
    return dates


# {day name: [(row number, patient_id, extract_date)]} for rows dated another day than their day's date.
def wrong_day_rows(dates, texts=None):
    texts = daily_inputs.texts() if texts is None else texts
    found = {}
    for name, day in dates.items():
        if day is None:
            continue
        rows = csv.DictReader(io.StringIO(texts[name], newline=''))
        bad = [(n, (r.get('patient_id') or '').strip(), d) for n, r in enumerate(rows, 1)
               if (d := parse(r.get('extract_date'))) and d != day]
        if bad:
            found[name] = bad
    return found


def problems(dates, texts=None):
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
    for name, rows in wrong_day_rows(dates, texts).items():
        for n, pid, d in rows:
            found.append(f'WRONG DAY  {name} ({dates[name]}) row {n} {pid or "(no patient_id)"} is dated {d}')
    return found


# (exit code, output) of the whole check, as running this file gives them. The app's date gate calls this in its
# own process instead of starting a new Python for the script. texts: as in file_dates().
def report(texts=None):
    texts = daily_inputs.texts() if texts is None else texts
    dates = file_dates(texts)
    if not dates:
        return 1, 'No days in the daily inputs'
    valid = [d for d in dates.values() if d]
    found = problems(dates, texts)
    lines = ([f'Checked {len(dates)} days, {min(valid)} to {max(valid)}'] if valid else []) + [f'  {l}' for l in found]
    return (1 if found else 0), '\n'.join(lines)


if __name__ == '__main__':
    daily_inputs.require_database()
    code, out = report()
    if code and out == 'No days in the daily inputs':
        sys.exit(out)
    if out:
        print(out)
    sys.exit(code)
