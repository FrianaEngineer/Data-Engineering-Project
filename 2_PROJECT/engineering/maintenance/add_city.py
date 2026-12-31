# Gives the daily files saved before city was recorded a made-up city (cities.py), the same one for a patient on every day.
# A row that already has a city keeps it; no other value changes.
# Usage (from 2_PROJECT/):
#   python engineering/maintenance/add_city.py FILE.csv [...]   daily CSVs on disk, changed in place
#   python engineering/maintenance/add_city.py --database       every stored day; the version before is kept in its history. Run the
#                                                   pipeline afterwards, so the core takes the cities too
import argparse, csv, io, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # engineering/
from cities import made_up_city


def with_city(text):
    """A day's CSV text with a city for every row, in a column after region. Rows with a different number of fields than
    the header can't be lined up, so they get a blank field at the end and stay unreadable, as they were."""
    end = '\r\n' if '\r\n' in text else '\n'
    rows = list(csv.reader(io.StringIO(text, newline='')))
    if not rows or not {'patient_id', 'region'} <= set(rows[0]):
        return text
    header, new = rows[0], 'city' not in rows[0]
    pid, region = header.index('patient_id'), header.index('region')
    at = region + 1 if new else header.index('city')
    out = [header[:at] + ['city'] + header[at:] if new else header]
    for r in rows[1:]:
        if not r:
            out.append(r)
        elif len(r) != len(header):
            out.append(r + [''] if new else r)
        elif new:
            out.append(r[:at] + [made_up_city(r[pid], r[region])] + r[at:])
        else:
            out.append(r[:at] + [r[at].strip() or made_up_city(r[pid], r[region])] + r[at + 1:])
    buf = io.StringIO()
    csv.writer(buf, lineterminator=end).writerows(out)
    done = buf.getvalue()
    return done if text.endswith('\n') else done.removesuffix(end)


def database():
    import daily_inputs
    changed = 0
    with daily_inputs._saving() as con:
        for name, raw, source in con.rows('SELECT file_name, raw_csv, source FROM day_files ORDER BY day_number'):
            text = with_city(raw)
            if text != raw:
                daily_inputs._put(con, name, text, source, 'edited: city added', keep_dates=True)
                daily_inputs._log(con, 'edited', name, 'made-up city added')
                changed += 1
    return changed


def main():
    ap = argparse.ArgumentParser(description='Add a made-up city to daily files')
    ap.add_argument('files', nargs='*', type=Path)
    ap.add_argument('--database', action='store_true')
    args = ap.parse_args()
    changed = 0
    for f in args.files:
        raw = f.read_bytes().decode()
        text = with_city(raw)
        if text != raw:
            f.write_bytes(text.encode())
            changed += 1
    if args.files:
        print(f'{changed} of {len(args.files)} files changed')
    if args.database:
        print(f'{database()} stored days changed')


if __name__ == '__main__':
    main()
