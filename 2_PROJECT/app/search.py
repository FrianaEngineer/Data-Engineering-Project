# The search bar: one patient, one facility, one day, or a mix of them ("P042", "Lakeside 12/29/2026"). The words are read
# here, and every answer is a database query with the values passed as parameters. Nothing is sent to an AI model.
# Each part of an answer is only for roles that may already see it elsewhere in the app (can).
import re

import dates, issues, store

PATIENT = re.compile(r'\bp[\s-]?(\d{1,6})\b', re.I)
FACILITY = re.compile(r'\bf[\s-]?(\d{1,6})\b', re.I)
_MONTH = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?'
DATE = re.compile(rf'\b\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}\b|\b\d{{1,2}}[-/.]\d{{1,2}}[-/.](?:\d{{4}}|\d{{2}})\b'
                  rf'|\b{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}\b|\b\d{{1,2}}\s+{_MONTH}\s+\d{{4}}\b', re.I)
FILLER = {'patient', 'patients', 'facility', 'hospital', 'on', 'at', 'in', 'the', 'day', 'date', 'for', 'and', 'show', 'find', 'me'}


def _has_core(con):
    return con.has_table('patient_master', 'core') and bool(con.one('SELECT count(*) FROM core.facilities'))


def facilities():
    with store.connect() as con:
        if con.has_table('facilities', 'core'):
            return con.rows('SELECT facility_id, facility_name FROM core.facilities ORDER BY facility_id')
    return []


def read(text, known=None):
    """{'patient', 'facility', 'date', 'unread'} found in what was typed. known: [(facility_id, name)]."""
    known = facilities() if known is None else known
    rest, out = ' ' + re.sub(r'\s+', ' ', str(text or '')) + ' ', {'patient': None, 'facility': None, 'date': None}
    for m in DATE.finditer(rest):
        d = dates.parse(re.sub(r'(?i)\b([a-z]{3})[a-z]*\.?', r'\1', m[0]))
        if d:
            out['date'], rest = d.isoformat(), rest.replace(m[0], ' ')
            break
    for what, pattern, letter in (('patient', PATIENT, 'P'), ('facility', FACILITY, 'F')):
        if m := pattern.search(rest):
            out[what], rest = f'{letter}{int(m[1]):03d}', rest.replace(m[0], ' ', 1)
    if not out['facility']:
        words = [w for w in re.findall(r"[a-z']+", rest.lower()) if w not in FILLER]
        for fid, name in known:             # the whole name, or words that only one facility's name has
            if name.lower() in rest.lower():
                out['facility'], rest = fid, re.sub(re.escape(name), ' ', rest, flags=re.I)
                break
        else:
            hits = [(fid, name) for fid, name in known if words and all(w in name.lower() for w in words)]
            if len(hits) == 1:
                out['facility'], rest = hits[0][0], ''
    out['unread'] = ' '.join(w for w in rest.split() if w.lower().strip('.,?') not in FILLER)
    return out


# Each answer is {'title', 'facts': [(label, value)], 'tables': [(heading, rows)], 'note'}.
def patient(pid, can, run=None):
    facts, tables, known = [], [], False
    with store.connect() as con:
        if can('daily.view'):
            if _has_core(con):
                row = con.rows('SELECT p.birth_date, p.sex, p.region, p.city, p.coverage_type, p.in_hospital, p.current_facility_id, '
                               'f.facility_name, p.last_seen_on FROM core.patient_master p LEFT JOIN core.facilities f '
                               'ON f.facility_id = p.current_facility_id WHERE p.patient_id = ?', [pid])
                if row:
                    known, r = True, row[0]
                    facts = [('Birth date', dates.shown(str(r[0]))), ('Sex', r[1]), ('Region', ' · '.join(x for x in (r[2], r[3]) if x)),
                             ('Coverage', r[4]), ('In hospital now', f'Yes, {r[6]} · {r[7]}' if r[5] else 'No'),
                             ('Last seen', dates.shown(str(r[8])) if r[8] else '—')]
                    tables.append(('Admissions', [
                        {'Admission': a, 'Facility': f'{fid} · {name}', 'Type': kind, 'Admitted': dates.shown(str(start)),
                         'Discharged': dates.shown(str(end)) if end else 'Still in hospital', 'Days': '' if n is None else str(n)}
                        for a, fid, name, kind, start, end, n in con.rows(
                            'SELECT a.admission_id, a.facility_id, f.facility_name, a.admission_type, a.admit_date, a.discharge_date, '
                            'a.length_of_stay FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id '
                            'WHERE a.patient_id = ? ORDER BY a.admit_date DESC', [pid])]))
            days = con.rows("SELECT count(DISTINCT batch_date), min(batch_date), max(batch_date) FROM stored_rows "
                            "WHERE trim(patient_id) = ? AND batch_date <> 'MISSING'", [pid])[0]
            if days[0]:
                facts.append(('Daily lists', f'{days[0]} day(s), {dates.shown(days[1])} to {dates.shown(days[2])}'))
                known = True
        if can('cases.view') and con.has_table('coverage_cases'):
            cases = con.rows("SELECT case_id, old_value, new_value, changed_on, status FROM coverage_cases WHERE patient_id = ? "
                             "AND status <> 'draft' ORDER BY changed_on DESC", [pid])
            if cases:
                import coverage_cases
                known = True
                tables.append(('Insurance changes', [{'Case': c, 'Change': f'{old} → {new}', 'From': dates.shown(on),
                                                      'Status': coverage_cases.STATUS_LABEL.get(s, s)} for c, old, new, on, s in cases]))
        if can('flags.view') and con.has_table('flags'):
            seen = con.rows('SELECT batch_date, rule, status FROM flags WHERE patient_id = ? ORDER BY batch_date DESC', [pid])
            if seen:
                known = True
                tables.append(('Flags', [{'Day': dates.shown(d), 'Issue': issues.issue_label(rule), 'Status': s.replace('_', ' ')}
                                         for d, rule, s in seen]))
    held = [i for i in _issues(run, can) if i['patient_id'] == pid]
    if held:
        tables.insert(0, ('Needs review', _issue_rows(held)))
    if not (known or held):
        return {'title': f'No patient {pid}', 'facts': [], 'tables': [], 'note': 'Nothing you can see is recorded for this ID.'}
    return {'title': f'Patient {pid}', 'facts': facts, 'tables': tables,
            'note': '' if facts or not can('daily.view') else 'Not in the patient records yet: their rows are still held for review.'}


def facility(fid, can, run=None, date=None):
    if not can('daily.view'):
        return {'title': f'Facility {fid}', 'facts': [], 'tables': [], 'note': 'Your role can\'t see patient lists.'}
    with store.connect() as con:
        name = con.rows('SELECT facility_name FROM core.facilities WHERE facility_id = ?', [fid]) if _has_core(con) else []
        if not name:
            return {'title': f'No facility {fid}', 'facts': [], 'tables': [], 'note': 'It is not in the facilities list.'}
        day = date or str(con.one('SELECT max(extract_date) FROM core.daily_rows') or '')[:10]
        # In hospital on a day: on that day's list. The newest list is today's picture.
        here = con.rows('SELECT d.patient_id, d.sex, d.coverage_type, d.admission_type, a.admit_date FROM core.daily_rows d '
                        'JOIN core.admissions a ON a.admission_id = d.admission_id WHERE d.facility_id = ? AND d.extract_date = '
                        'CAST(? AS DATE) ORDER BY d.patient_id', [fid, day]) if day else []
        total = con.one('SELECT count(*) FROM core.admissions WHERE facility_id = ?', [fid])
    return {'title': f'{name[0][0]} ({fid})' + (f' on {dates.shown(day)}' if day else ''),
            'facts': [(f'On the list for {dates.shown(day)}' if day else 'On the list', str(len(here))), ('Admissions ever', str(total))],
            'tables': [('Patients', [{'Patient': p, 'Sex': sex, 'Coverage': cov, 'Type': kind, 'Admitted': dates.shown(str(start))}
                                     for p, sex, cov, kind, start in here])], 'note': ''}


def day(date, can, run=None):
    tables, facts = [], []
    if can('daily.view'):
        with store.connect() as con:
            n = con.one('SELECT count(*) FROM stored_rows WHERE batch_date = ?', [date])
            facts.append(('Rows entered', str(n)))
            if _has_core(con):
                on = con.rows('SELECT d.patient_id, d.facility_id, f.facility_name, d.coverage_type, d.admission_type FROM core.daily_rows d '
                              'JOIN core.facilities f ON f.facility_id = d.facility_id WHERE d.extract_date = CAST(? AS DATE) '
                              'ORDER BY d.facility_id, d.patient_id', [date])
                moved = {k: [r[0] for r in con.rows(f'SELECT patient_id FROM core.admissions WHERE {col} = CAST(? AS DATE) ORDER BY patient_id',
                                                   [date])] for k, col in (('Admitted', 'admit_date'), ('Last day in hospital', 'discharge_date'))}
                facts += [('In the patient records', str(len(on))), *((k, ', '.join(v) or 'nobody') for k, v in moved.items())]
                tables.append(('Patients', [{'Patient': p, 'Facility': f'{fid} · {name}', 'Coverage': cov, 'Type': kind}
                                            for p, fid, name, cov, kind in on]))
        if not n:
            return {'title': dates.shown(date), 'facts': [], 'tables': [], 'note': 'No patient list is stored for this day.'}
    held = [i for i in _issues(run, can) if i['date'] == date]
    if held:
        tables.insert(0, ('Needs review', _issue_rows(held)))
    if can('flags.view') and not can('daily.view'):
        with store.connect() as con:
            seen = con.rows('SELECT patient_id, rule, status FROM flags WHERE batch_date = ? ORDER BY patient_id', [date])
        tables.append(('Flags', [{'Patient': p, 'Issue': issues.issue_label(rule), 'Status': s.replace('_', ' ')} for p, rule, s in seen]))
    return {'title': dates.shown(date), 'facts': facts, 'tables': tables,
            'note': '' if facts or any(rows for _, rows in tables) else 'Nothing your role can see is recorded for this day.'}


def _issues(run, can):
    if not run or not can('issues.view'):
        return []
    return issues.build(run['review'], store.files_by_date(), run.get('audit', {}).get('scd', []))


def _issue_rows(found):
    return [{'Patient': i['patient_id'], 'Day': dates.shown(i['date']), 'Issue': issues.issue_label(i['rule']),
             'Status': 'Held' if i['held'] else 'Released, check only'} for i in found]


def find(text, can, run=None):
    """(what was read, [answers])."""
    got = read(text)
    out = []
    if got['patient']:
        out.append(patient(got['patient'], can, run))
    if got['facility']:
        out.append(facility(got['facility'], can, run, got['date']))
    elif got['date'] and not got['patient']:
        out.append(day(got['date'], can, run))
    return got, out
