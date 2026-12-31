# Ask the data: plain questions answered from the core tables, with no AI service. A question is read
# by rules (read): the IDs in it (P004, F001, or a facility by the first word of its name, "north"), and one of three
# shapes: admissions for one patient, the patient admitted the most, or the most common admission type and/or
# coverage type. Anything else is "can't answer yet": nothing is guessed. answer() works on data frames only, so it
# can be tested without a database; released() reads the tables: patients, admissions and facilities from core, which
# only holds rows a GREEN or YELLOW run let through, and coverage at admit from gold, as core keeps only each patient's
# current coverage. It never reads the daily rows or held rows.
from html import escape
import re

import pandas as pd

import store

SUGGESTED = ['how many times has P004 been admitted', 'what is the most common admission type',
             'what is the most common coverage type', 'which patient has been admitted the most',
             'whats the most common admission and cov type in F001']
COUNT_BY = ['Patients', 'Admissions']   # how coverage is counted: each patient's current coverage, or at admit
ADM_COLS = ['admission_id', 'patient_id', 'facility_id', 'admit_date', 'admission_type', 'coverage_at_admit']


# The core tables, read in a transaction that is always rolled back (as page_query does), so nothing can change.
# Returns {'adm', 'pat', 'fac', 'run'}, or None when the core isn't there yet. Coverage at admit is matched on patient
# and admit date: the core can have one stay where gold has two, so an admission_id alone doesn't always find the visit.
def released():
    try:
        with store.connect() as con:
            con.execute('BEGIN TRANSACTION')
            if con.backend == 'postgres':
                con.execute('SET TRANSACTION READ ONLY')
            try:
                adm = con.execute('SELECT a.admission_id, a.patient_id, a.facility_id, a.admit_date, a.admission_type, '
                                  'c.coverage_at_admit FROM core.admissions a '
                                  'LEFT JOIN gold_admission_coverage c ON c.patient_id = a.patient_id '
                                  'AND c.admit_date = CAST(a.admit_date AS VARCHAR) '
                                  'ORDER BY length(a.admission_id), a.admission_id').df()     # A999, then A1000
                pat = con.execute('SELECT patient_id, coverage_type FROM core.patient_master ORDER BY patient_id').df()
                fac = con.execute('SELECT facility_id, facility_name FROM core.facilities ORDER BY facility_id').df()
                run = con.execute('SELECT run_id, status FROM pipeline_runs WHERE released '
                                  'ORDER BY started_at DESC LIMIT 1').df()
            finally:
                con.execute('ROLLBACK')
    except store.DbError:
        return None
    adm = adm.astype(object).where(adm.notna(), '').astype(str)
    return {'adm': adm, 'pat': pat.astype(str), 'fac': dict(zip(fac['facility_id'], fac['facility_name'])),
            'run': run.iloc[0].to_dict() if len(run) else {}}


# The released data with only the admissions that started in the period (period.Period) and the patients who had one.
# 'known' keeps every patient ID, so a real patient with none in the period counts as 0, not as unknown.
def in_period(data, period):
    if period.everything:
        return data
    adm = period.rows(data['adm'], 'admit_date')
    return {**data, 'adm': adm, 'pat': data['pat'][data['pat']['patient_id'].isin(adm['patient_id'])],
            'known': set(data['pat']['patient_id'])}


# ---------------------------------------------------------------- reading a question
def _id(prefix, digits):
    return f'{prefix}{int(digits):03d}'


# The question's shape and IDs: {'shape': patient_count | top_patient | most_common | None, 'patient', 'facility',
# 'type', 'cov'}. fac: {facility_id: name}; a facility can also be named by the first word of its name ("north").
def read(text, fac=None):
    t = ' ' + re.sub(r'[?.!,]', ' ', text.lower()) + ' '
    p, f = re.search(r'\bp\s?0*(\d{1,4})\b', t), re.search(r'\bf\s?0*(\d{1,3})\b', t)
    r = {'shape': None, 'patient': _id('P', p.group(1)) if p else None, 'facility': _id('F', f.group(1)) if f else None,
         'type': False, 'cov': False}
    if not r['facility']:
        for fid, name in (fac or {}).items():
            word = str(name).split()[0].lower() if str(name).split() else ''
            if word and f' {word} ' in t:
                r['facility'] = fid
                break
    cov = bool(re.search(r'\b(cov|coverage|insurance|insurer|payer|plan)\b', t))
    typ = bool(re.search(r'\badmission type|admit type|type of admission|admission and\b', t)) or \
        (bool(re.search(r'\btype\b', t)) and not cov)
    most = bool(re.search(r'\b(most|common|frequent|popular|usual|top)\b', t))
    if r['patient'] and re.search(r'\b(how many|times|count|number|admitted|admissions?|visits?)\b', t):
        r['shape'] = 'patient_count'
    elif re.search(r'\b(which|what|who)\b.*\bpatients?\b', t) and most:
        r['shape'] = 'top_patient'
    elif most and (cov or typ):
        r.update(shape='most_common', type=typ, cov=cov)
    return r


# ---------------------------------------------------------------- answering
def mono(s):
    return f'<span class="pp-mono">{escape(str(s))}</span>'


def _tally(values):
    counts = pd.Series(list(values), dtype=object).value_counts()
    return sorted(((str(k), int(n)) for k, n in counts.items()), key=lambda kv: (-kv[1], kv[0]))


def _winners(rows):
    return [k for k, n in rows if n == rows[0][1]]


def _join_and(xs):
    return xs[0] if len(xs) < 2 else ', '.join(xs[:-1]) + ' and ' + xs[-1]


def _plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


# One part of an answer: a label, the answer as a sentence (HTML), the figure and what it is out of, and the counts
# behind it as bars ([(value, count)], biggest first; ids: the values are IDs, shown in mono).
def _part(label, sentence, fig, of, rows=None, ids=False):
    return {'label': label, 'sentence': sentence, 'fig': fig, 'of': of, 'rows': rows or [], 'ids': ids}


def _note(q, kind, pill, message):
    return {'q': q, 'kind': kind, 'pill': pill, 'message': message, 'parts': [], 'switch': False}


# The answer to one question from the released data (released()). by: how coverage is counted, Patients or
# Admissions (None: Patients, or Admissions when a facility is named, as patients' current coverage has no facility).
# Returns a dict: kind (answer, missing, cant), pill, message (for missing/cant), read (what the question was read as,
# HTML), parts, how (where it was counted from, HTML), switch (whether Count by applies), by, rows (the rows counted),
# summary (one line of text, for History).
def answer(q, data, by=None):
    fac, adm, pat = data['fac'], data['adm'], data['pat']
    r = read(q, fac)
    in_fac = f' in {r["facility"]}' if r['facility'] else ''
    if r['shape'] is None:
        return _note(q, 'cant', "Can't answer yet",
                     "I can't answer that yet. I can count admissions and coverage in released data: click the search "
                     "bar to see the questions I can answer.")
    if r['facility'] and r['facility'] not in fac:
        return _note(q, 'missing', 'Not in released data',
                     f'There\'s no facility {mono(r["facility"])} in the released data. Facilities are '
                     f'{_join_and([mono(f) for f in sorted(fac)])}.')
    if r['facility']:
        adm = adm[adm['facility_id'] == r['facility']]
    out = {'q': q, 'kind': 'answer', 'pill': 'Answer from released data', 'switch': False, 'by': None,
           'facility': (r['facility'], fac.get(r['facility'], '')) if r['facility'] else None}
    rows_cols = ADM_COLS

    if r['shape'] == 'patient_count':
        pid = r['patient']
        if pid not in data.get('known', set(pat['patient_id'])):
            return _note(q, 'missing', 'Not in released data',
                         f'There\'s no patient {mono(pid)} in the released data. Check the ID, or the patient may be in '
                         'a day that hasn\'t been released yet.')
        mine = adm[adm['patient_id'] == pid]
        n = len(mine)
        sentence = (f'{mono(pid)} has been admitted {_plural(n, "time")}{in_fac}' if n else
                    f'{mono(pid)} is a patient but hasn\'t been admitted{in_fac}')
        out.update(read=f'admissions for patient {mono(pid)}',
                   parts=[_part('Admissions', sentence, n, 'admission' if n == 1 else 'admissions',
                                _tally(mine['admission_type']) if n else None)],
                   how=f'Counted from {mono("core.admissions")} where patient is {pid}'
                       + (f' and facility is {r["facility"]}' if r['facility'] else ''),
                   rows=mine[rows_cols])

    elif r['shape'] == 'top_patient':
        if adm.empty:
            return _note(q, 'missing', 'Not in released data', f'There are no released admissions{in_fac}.')
        rows = _tally(adm['patient_id'])
        won, top = _winners(rows), rows[0][1]
        sentence = (f'{len(won)} patients are tied{in_fac}, {_plural(top, "admission")} each' if len(won) > 3 else
                    f'{_join_and([mono(w) for w in won])} are tied for the most admissions{in_fac}' if len(won) > 1 else
                    f'{mono(won[0])} has been admitted the most{in_fac}')
        out.update(read='patient with the most <em>admissions</em>',
                   parts=[_part('Patient', sentence, top, f'of {len(adm)} admissions' + (' each' if len(won) > 1 else ''),
                                rows[:5], ids=True)],
                   how=f'Counted from {mono("core.admissions")}'
                       + (f' where facility is {r["facility"]}' if r['facility'] else '') + f' · top 5 of {len(rows)} patients',
                   rows=adm[adm['patient_id'].isin(won)][rows_cols])

    else:
        if adm.empty and (r['type'] or r['facility'] or pat.empty):
            return _note(q, 'missing', 'Not in released data', f'There are no released admissions{in_fac}.')
        parts, what, how = [], [], []
        if r['type']:
            rows = _tally(adm['admission_type'])
            won = _winners(rows)
            parts.append(_part('Admission type', f'{_join_and(won)} are tied{in_fac}' if len(won) > 1 else
                               f'{won[0]} is the most common{in_fac}', rows[0][1],
                               f'of {len(adm)} admissions' + (' each' if len(won) > 1 else ''), rows))
            what.append('most common <em>admission type</em>')
            how.append(f'Admission type from {mono("core.admissions")}')
        by_patients = False
        if r['cov']:
            by_patients = not r['facility'] and (by or 'Patients') == 'Patients'
            if by_patients:
                rows, of = _tally(pat['coverage_type']), f'of {len(pat)} patients'
            else:
                rows, of = _tally(adm['coverage_at_admit'].replace('', 'unknown')), f'of {len(adm)} admissions'
            won = _winners(rows)
            parts.append(_part('Coverage type (current)' if by_patients else 'Coverage type at admit',
                               f'{_join_and(won)} are tied{in_fac}' if len(won) > 1 else f'{won[0]} is the most common{in_fac}',
                               rows[0][1], of + (' each' if len(won) > 1 else ''), rows))
            what.append(('' if r['type'] else 'most common ') + '<em>coverage type</em>')
            how.append('Coverage: each patient\'s current coverage, from ' + mono('core.patient_master') if by_patients else
                       'Coverage: at admit, from ' + mono('gold_admission_coverage'))
            out.update(switch=not r['facility'], by='Patients' if by_patients else 'Admissions')
        if r['facility']:
            how.append(f'facility {r["facility"]}')
        patients_only = r['cov'] and not r['type'] and by_patients
        out.update(read=' and '.join(what), parts=parts, how=' · '.join(how),
                   rows=pat[['patient_id', 'coverage_type']] if patients_only else adm[rows_cols])
    out['summary'] = ' · '.join(re.sub(r'<[^>]+>', '', p['sentence']) for p in out['parts'])
    return out


# One line for History: the answer's sentences, or the message when it couldn't answer.
def summary(a):
    return a.get('summary') or re.sub(r'<[^>]+>', '', a.get('message', ''))
