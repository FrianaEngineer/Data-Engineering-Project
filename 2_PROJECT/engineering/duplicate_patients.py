# Finds the same person registered under two patient IDs. Each patient in core.patient_master is compared with the ones
# registered before them, and every matching detail adds points (POINTS). The score puts a pair in one of three levels: a
# high-priority potential duplicate from HIGH, a possible duplicate from POSSIBLE, an unlikely duplicate below that. The
# first two are listed for a person to check. A high score is never proof, since two people can share every
# detail, so nothing is held, merged or changed here.
#   pairs()      worked out from patient_master each time, so a corrected detail or patient ID counts straight away
#   closest()    every patient's best match, so the unlikely ones can be looked at too
#   check_new()  the same comparison for rows still being entered (Add a day)
#   decide()     what a person decided, the only thing stored (duplicate_reviews). "Different people" stands until the
#                two match on more than they did then
# The weights and limits are a first setting, to adjust once real decisions show how well they work. With these, details
# other than the birth date add up to 50, so every pair is unlikely unless the birth dates match.
from datetime import datetime

import dates

POINTS = {'birth_date': 50, 'sex': 20, 'region': 10, 'city': 10, 'coverage_type': 10}
HIGH, POSSIBLE = 85, 60
LABEL = {'birth_date': 'birth date', 'sex': 'sex', 'region': 'region', 'city': 'city', 'coverage_type': 'insurance'}
LEVELS = {'high': 'High-priority potential duplicate', 'possible': 'Possible duplicate', 'unlikely': 'Unlikely duplicate'}
SCORES = {'high': f'{HIGH} or higher', 'possible': f'{POSSIBLE} to {HIGH - 1}', 'unlikely': f'below {POSSIBLE}'}
DECISIONS = ('same_person', 'different_people')
STATUSES = ('open', *DECISIONS)

TABLE = """
CREATE TABLE IF NOT EXISTS duplicate_reviews(
    patient_id VARCHAR, other_id VARCHAR, decision VARCHAR, score INTEGER, note VARCHAR,
    decided_by VARCHAR, decided_name VARCHAR, decided_at TIMESTAMP, PRIMARY KEY (patient_id, other_id))"""


def _value(field, v):
    text = '' if v is None else str(v).strip()
    return dates.stored(text) if field == 'birth_date' and text else text.casefold()


def matching(a, b):
    """The details two patients share. A blank one never matches, not even another blank."""
    return [f for f in POINTS if _value(f, a.get(f)) and _value(f, a.get(f)) == _value(f, b.get(f))]


def score(a, b):
    return sum(POINTS[f] for f in matching(a, b))


def level(points):
    return 'high' if points >= HIGH else 'possible' if points >= POSSIBLE else 'unlikely'


def _number(pid):
    return int(''.join(c for c in pid if c.isdigit()) or 0)


def _key(a, b):
    return tuple(sorted((a, b), key=lambda p: (_number(p), p)))


def _patients(con):
    """Everyone in patient_master, in the order they were registered."""
    if not con.has_table('patient_master', schema='core'):
        return []
    rows = con.rows(f'SELECT patient_id, first_admit_date, {", ".join(POINTS)} FROM core.patient_master')
    rows = sorted(rows, key=lambda r: (str(r[1] or '9999'), _number(r[0])))
    return [{'patient_id': r[0], **{f: '' if v is None else str(v)[:10] if f == 'birth_date' else v
                                    for f, v in zip(POINTS, r[2:])}} for r in rows]


def _compare(new, existing):
    """The likely pairs of one new patient with the ones before them."""
    return [_pair(new, old) for old in existing if score(new, old) >= POSSIBLE]


def _pair(new, old):
    same = matching(new, old)
    points = sum(POINTS[f] for f in same)
    return {'new_id': new['patient_id'], 'existing_id': old['patient_id'], 'score': points, 'level': level(points),
            'same': same, 'different': [f for f in POINTS if f not in same], 'new': new, 'existing': old}


def _best(new, existing):
    """The pair with the highest score, whatever its level; the earliest patient when several score the same."""
    return _pair(new, max(existing, key=lambda old: score(new, old)))


# While a pair can't be listed without the same birth date, only patients who share one are compared: comparing everyone
# with everyone gets slow with thousands of patients.
def _group(patient):
    needs_birth_date = sum(POINTS.values()) - POINTS['birth_date'] < POSSIBLE
    return _value('birth_date', patient.get('birth_date')) if needs_birth_date else ''


def pairs(con):
    """Every likely pair, highest score first, with what was decided about it (review) and its status."""
    reviews = {}
    if con.has_table('duplicate_reviews'):
        for a, b, decision, points, note, name, at in con.rows(
                'SELECT patient_id, other_id, decision, score, note, decided_name, decided_at FROM duplicate_reviews'):
            reviews[(a, b)] = {'decision': decision, 'score': points, 'note': note, 'decided_name': name, 'decided_at': at}
    out, before = [], {}
    for p in _patients(con):
        earlier = before.setdefault(_group(p), [])
        out += _compare(p, earlier)
        earlier.append(p)
    for p in out:
        r = p['review'] = reviews.get(_key(p['new_id'], p['existing_id']))
        stands = r and (r['decision'] == 'same_person' or p['score'] <= r['score'])
        p['status'] = r['decision'] if stands else 'open'
    return sorted(out, key=lambda p: (-p['score'], _number(p['new_id']), _number(p['existing_id'])))


def closest(con):
    """Each patient's best match among the ones registered before them, highest score first. It compares everyone with
    everyone, so it is worked out only when someone asks to see it."""
    everyone = _patients(con)
    out = [_best(p, everyone[:i]) for i, p in enumerate(everyone) if i]
    return sorted(out, key=lambda p: (-p['score'], _number(p['new_id'])))


def check_new(connect, rows, known=()):
    """Likely pairs for rows being entered under a patient ID nobody has yet, or the best match of a row that has none, so
    every new patient gets a result. connect: opens the database, only when there
    is such a row; known: patient IDs already in the stored days."""
    rows = [{**r, 'patient_id': str(r.get('patient_id') or '').strip()} for r in rows]
    rows = [r for r in rows if r['patient_id'] not in known and _value('birth_date', r.get('birth_date'))]
    if not rows:
        return []
    with connect() as con:
        existing = _patients(con)
    ids = {p['patient_id'] for p in existing}
    return [p for r in rows if existing and r['patient_id'] not in ids for p in _compare(r, existing) or [_best(r, existing)]]


def decide(con, pair, decision, note, user):
    if decision not in DECISIONS:
        raise ValueError(f'{decision} is not a decision')
    if not (note or '').strip():
        raise ValueError('Say what you checked.')
    a, b = _key(pair['new_id'], pair['existing_id'])
    con.execute('INSERT INTO duplicate_reviews VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (patient_id, other_id) DO UPDATE SET '
                'decision = excluded.decision, score = excluded.score, note = excluded.note, decided_by = excluded.decided_by, '
                'decided_name = excluded.decided_name, decided_at = excluded.decided_at',
                [a, b, decision, pair['score'], note.strip(), user['username'], user['name'], datetime.now()])
    _log(con, 'duplicate checked', f'{a} and {b}: {decision.replace("_", " ")} (score {pair["score"]}) by {user["name"]}: {note.strip()}')


def reopen(con, pair, user):
    """Take a decision back, so the pair is listed to check again."""
    a, b = _key(pair['new_id'], pair['existing_id'])
    con.execute('DELETE FROM duplicate_reviews WHERE patient_id = ? AND other_id = ?', [a, b])
    _log(con, 'duplicate reopened', f'{a} and {b} by {user["name"]}')


def _log(con, action, detail):
    con.execute('INSERT INTO ingest_log VALUES (?, ?, ?, ?)', [datetime.now(), action, '', detail])


def words(fields):
    return ', '.join(LABEL[f] for f in fields)


def sentence(p):
    who = f'**{p["new_id"]}**' if p['new_id'] else 'A new row with no patient ID yet'
    return (f'{who} and **{p["existing_id"]}**: score {p["score"]}, {LEVELS[p["level"]].lower()}; same {words(p["same"]) or "nothing"}'
            + (f'; different {words(p["different"])}' if p['different'] else '') + '.')
