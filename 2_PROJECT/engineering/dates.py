# Dates in the daily CSVs. The format people type and read is month/day/year (MM/DD/YYYY); the database and the
# pipeline keep days as YYYY-MM-DD. Any other way of writing a real date is changed automatically, so it isn't
# held as a bad row:
#   03/22/1985, 3/22/1985, 03-22-1985     month/day/year (the standard)
#   1985-03-22, 1985/03/22, 1985.03.22   year first
#   03/22/85                              two-digit year: 20YY, or 19YY when 20YY is later than this year
#   22-03-1985, 22/03/1985               day first, only when the first number can't be a month (over 12)
#   March 22, 1985 / Mar 22 1985 / 22 March 1985
# A value that isn't a real date (1985-02-30, 13/45/1985, 'soon') is left as it is and is reported.
from datetime import date, datetime
import csv, io, re

DATE_COLUMNS = ('birth_date', 'extract_date')
_YEAR_FIRST = re.compile(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})')
_YEAR_LAST = re.compile(r'(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})')
_NAMED = ('%B %d, %Y', '%B %d %Y', '%b %d, %Y', '%b %d %Y', '%d %B %Y', '%d %b %Y')


def parse(text):
    """The date a value stands for, or None when it isn't a real date in a format we know."""
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text
    s = str(text or '').strip()
    try:
        if m := _YEAR_FIRST.fullmatch(s):
            y, mo, d = map(int, m.groups())
            return date(y, mo, d)
        if m := _YEAR_LAST.fullmatch(s):
            a, b, y = map(int, m.groups())
            if y < 100 and len(m[3]) == 2:
                y += 2000 if 2000 + y <= date.today().year else 1900
            return date(y, b, a) if a > 12 else date(y, a, b)
    except ValueError:
        return None
    for f in _NAMED:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def shown(value):
    """A date as people read it: MM/DD/YYYY. A value that isn't a date is returned as it is."""
    d = parse(value)
    return d.strftime('%m/%d/%Y') if d else value


def stored(value):
    """A date as the database keeps it: YYYY-MM-DD. A value that isn't a date is returned as it is."""
    d = parse(value)
    return d.isoformat() if d else value


def problem(column, value):
    """Why a non-blank value isn't a usable date, for the review detail."""
    s = str(value).strip()
    if _YEAR_FIRST.fullmatch(s) or _YEAR_LAST.fullmatch(s):
        return f'{column} {s!r} is not a real calendar date'
    return f'{column} {s!r} is not a month/day/year (MM/DD/YYYY) date'


def normalize_csv(raw):
    """CSV text with every readable birth_date / extract_date rewritten as YYYY-MM-DD. Text without anything to
    change is returned exactly as it was."""
    rows = list(csv.reader(io.StringIO(raw)))
    if not rows:
        return raw
    cols = [i for i, c in enumerate(rows[0]) if c.strip() in DATE_COLUMNS]
    changed = False
    for r in rows[1:]:
        for i in cols:
            if i < len(r) and r[i].strip():
                new = stored(r[i])
                if new != r[i]:
                    r[i], changed = new, True
    if not changed:
        return raw
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerows(rows)
    return out.getvalue()
