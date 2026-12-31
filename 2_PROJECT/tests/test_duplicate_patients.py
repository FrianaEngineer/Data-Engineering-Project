# City on the daily rows, and the check for one person registered under two patient IDs (engineering/duplicate_patients.py).
import pytest

import store                    # first: it reloads daily_inputs
import add_city, daily_inputs, db as dbmod, db_init, duplicate_patients as dup, stored_rows, tasks
from cities import CITIES, made_up_city

HEAD = 'patient_id,birth_date,sex,region,city,coverage_type,facility_id,admission_type,extract_date\n'
ANN = dict(patient_id='P001', birth_date='1958-04-02', sex='F', region='South', city='Atlanta', coverage_type='Medicare')
USER = {'username': 'reception', 'name': 'Demo Reception'}


def but(**changed):
    return {**ANN, 'patient_id': 'P002', **changed}


@pytest.mark.parametrize('other, points, level', [
    (but(), 100, 'high'),
    (but(city='Miami'), 90, 'high'),
    (but(sex='M'), 80, 'possible'),
    (but(city='Miami', coverage_type='Medicaid'), 80, 'possible'),
    (but(region='West', city='Denver', coverage_type='Medicaid'), 70, 'possible'),
    (but(sex='M', region='West', city='Denver'), 60, 'possible'),
    (but(sex='M', region='West', city='Denver', coverage_type='Medicaid'), 50, 'unlikely'),
    (but(birth_date='1958-04-03'), 50, 'unlikely'),
])
def test_score_and_level(other, points, level):
    assert dup.score(ANN, other) == points and dup.level(points) == level


def test_levels_start_at_their_limits():
    assert [dup.level(n) for n in (100, 85, 84, 60, 59, 0)] == ['high', 'high', 'possible', 'possible', 'unlikely', 'unlikely']
    assert sum(dup.POINTS.values()) == 100


def test_blank_details_never_match_and_writing_does_not_matter():
    assert dup.score({**ANN, 'city': ''}, but(city='')) == 90
    assert dup.score({**ANN, 'city': None}, but(city=None)) == 90
    assert dup.score(ANN, but(birth_date='04/02/1958', city=' atlanta ')) == 100


def test_city_is_filled_in_the_same_way_every_time():
    text = ('patient_id,birth_date,sex,region,coverage_type\nP001,1958-04-02,F,South,Medicare\nP002,1971-09-10,M,,Medicaid\n'
            'P003,1984-12-15,F,West\nP004,1984-12-15,F,West,Medicaid,extra\n')
    out = add_city.with_city(text)
    rows, malformed = daily_inputs.parse_text(out)
    assert list(rows.columns) == ['patient_id', 'birth_date', 'sex', 'region', 'city', 'coverage_type']
    assert rows['city'].tolist() == [made_up_city('P001', 'South'), ''] and rows['city'][0] in CITIES['South']
    assert len(malformed) == 2                       # rows that couldn't be read still can't be
    assert add_city.with_city(out) == out            # doing it again changes nothing
    assert add_city.with_city(text.replace('\n', '\r\n')) == out.replace('\n', '\r\n')
    assert add_city.with_city('patient_id,change_type\nP001,NEW\n') == 'patient_id,change_type\nP001,NEW\n'


def save(day, *rows, head=HEAD):
    text = head + ''.join(','.join(r) + f',{day}\n' for r in rows)
    return daily_inputs.save_day(text, day, 'test', replace=daily_inputs.has_day('day%d_patients.csv' % (int(day[-2:]))),
                                 keep_dates=True)


def build():
    """The core from every stored day, as after a run that held nothing."""
    with daily_inputs.connect() as con:
        days = dict(con.rows('SELECT batch_date, sha256 FROM day_files'))
        db_init.rebuild(con, {'day_files': days, 'review': {'held_rows': []}}, 'test')


@pytest.fixture
def app(app_db, monkeypatch):
    monkeypatch.setattr(daily_inputs, 'READ_ONLY', False)
    monkeypatch.setattr(db_init, '_rows', lambda name: [
        {'facility_id': 'F001', 'facility_name': 'North', 'source_run_id': 'R'}])
    with store.connect():
        pass
    return store


STAY = ('F001', 'Urgent')
P1 = ('P001', '1958-04-02', 'F', 'South', 'Atlanta', 'Medicare', *STAY)
P2 = ('P002', '1958-04-02', 'F', 'South', 'Atlanta', 'Medicare', *STAY)
P3 = ('P003', '1958-04-02', 'M', 'West', 'Denver', 'Medicare', *STAY)


def test_city_goes_from_the_day_to_the_master_table(app):
    save('2026-10-01', P1)
    save('2026-10-02', ('P001', '1958-04-02', 'F', 'South', 'Miami', 'Medicare', *STAY))
    save('2026-10-03', ('P001', '1958-04-02', 'F', 'South', '', 'Medicare', *STAY))
    build()
    with app.connect() as con:
        assert [r[0] for r in con.rows('SELECT city FROM stored_rows ORDER BY batch_date')] == ['Atlanta', 'Miami', '']
        assert con.rows('SELECT patient_id, city FROM core.patient_master') == [('P001', 'Miami')]
        assert con.one('SELECT count(*) FROM held_rows') == 0 and con.one('SELECT count(*) FROM core.review_items') == 0
        assert stored_rows.every_row(con) == stored_rows.from_texts(con)
        assert con.rows('SELECT city FROM core.daily_prefill') == [('Miami',)]


def test_a_day_without_city_still_works_and_can_be_filled_in(app):
    head = HEAD.replace('city,', '')
    save('2026-10-01', ('P001', '1958-04-02', 'F', 'South', 'Medicare', *STAY), head=head)
    build()
    with app.connect() as con:
        assert con.rows('SELECT city FROM stored_rows') == [('',)]
        assert con.rows('SELECT city FROM core.patient_master') == [(None,)]
    assert add_city.database() == 1 and add_city.database() == 0
    build()
    with app.connect() as con:
        assert con.rows('SELECT city FROM core.patient_master') == [(made_up_city('P001', 'South'),)]
        assert con.one("SELECT count(*) FROM archived_days WHERE kind = 'edited'") == 1      # the version before is kept


def test_a_database_from_before_city_gets_the_column(app, tmp_path):
    save('2026-10-01', P1)
    with app.connect() as con:                  # its tables and views as they were made before city
        con.execute('DROP VIEW stored_rows')
        con.execute('ALTER TABLE held_rows DROP COLUMN city')
        con.execute('DROP SCHEMA core CASCADE')
        for path in (dbmod.schema_file(con.backend), dbmod.SQL_DIR / 'views.sql'):
            old = '\n'.join(l for l in path.read_text().split('\n') if not l.strip().startswith(('city ', "COALESCE(p.city")))
            old = old.replace('updated_at     TIMESTAMP,\n)', 'updated_at     TIMESTAMP\n)').replace('AS extract_date,\nFROM', 'AS extract_date\nFROM')
            (tmp_path / path.name).write_text(old)
            con.script(tmp_path / path.name)
        con.execute(stored_rows.VIEW.replace(', r.city', ''))
        for t in ('held_rows', 'stored_rows', 'core.daily_rows', 'core.patient_master', 'core.daily_prefill'):
            assert 'city' not in con.columns(t)
        con.execute("INSERT INTO core.patient_master (patient_id, birth_date, sex, region, coverage_type, source_run_id) "
                    "VALUES ('P001', '1958-04-02', 'F', 'South', 'Medicare', 'R')")
    dbmod.forget_schemas()
    with app.connect() as con:
        assert con.rows('SELECT patient_id, city FROM stored_rows') == [('P001', '')]
        assert con.rows('SELECT city FROM core.patient_master') == [(None,)]
        assert con.columns('core.daily_prefill')[-1] == 'city'


def test_pairs_and_decisions(app):
    save('2026-10-01', P1)
    save('2026-10-02', P1, P2, P3)
    build()
    with app.connect() as con:
        found = dup.pairs(con)
        assert [(p['new_id'], p['existing_id'], p['score'], p['level'], p['status']) for p in found] == [
            ('P002', 'P001', 100, 'high', 'open'), ('P003', 'P001', 60, 'possible', 'open'), ('P003', 'P002', 60, 'possible', 'open')]
        with pytest.raises(ValueError):
            dup.decide(con, found[0], 'same_person', '  ', USER)
        dup.decide(con, found[0], 'same_person', 'same ID card', USER)
        dup.decide(con, found[1], 'different_people', 'called both', USER)
        assert [p['status'] for p in dup.pairs(con)] == ['same_person', 'different_people', 'open']
        assert con.one('SELECT count(*) FROM core.patient_master') == 3           # nothing is merged
    build()                                                                       # a rebuild keeps the decisions
    with app.connect() as con:
        assert [p['status'] for p in dup.pairs(con)] == ['same_person', 'different_people', 'open']
        dup.reopen(con, found[0], USER)
        assert dup.pairs(con)[0]['status'] == 'open'
        # Two different people who now match on more than when they were checked are listed again.
        con.execute("UPDATE core.patient_master SET city = 'Atlanta' WHERE patient_id = 'P003'")
        assert [(p['score'], p['status']) for p in dup.pairs(con) if {p['new_id'], p['existing_id']} == {'P001', 'P003'}] == [(70, 'open')]


def test_new_rows_are_checked_while_they_are_entered(app):
    save('2026-10-01', P1)
    build()
    row = lambda pid, **c: {**ANN, 'patient_id': pid, **c}
    found = dup.check_new(app.connect, [row('P001'), row('P009'), row(''), row('P010', birth_date=''), row('P011', birth_date='1990-01-01')])
    assert [(p['new_id'], p['existing_id'], p['score']) for p in found] == [('P009', 'P001', 100), ('', 'P001', 100), ('P011', 'P001', 50)]
    assert 'high-priority potential duplicate' in dup.sentence(found[0]) and 'unlikely duplicate' in dup.sentence(found[2])
    assert dup.check_new(None, [row('P009')], known={'P009'}) == []        # already a patient: the database isn't opened


def test_every_patient_has_a_closest_match(app):
    save('2026-10-01', P1)
    save('2026-10-02', P1, ('P002', '1990-01-01', 'F', 'West', 'Denver', 'Medicaid', 'F001', 'Emergency'))
    build()
    with app.connect() as con:
        assert dup.pairs(con) == []
        assert [(p['new_id'], p['existing_id'], p['score'], p['level']) for p in dup.closest(con)] == [('P002', 'P001', 20, 'unlikely')]


def test_changing_only_the_city_of_an_older_row_is_seen(app):
    import approvals
    save('2026-10-01', P1)
    raw = daily_inputs.text('day1_patients.csv').replace('Atlanta', 'Miami')
    diff = approvals.field_diff(approvals.edit_preview('day1_patients.csv', raw))
    assert [(d['field'], d['old'], d['new']) for d in diff] == [('city', 'Atlanta', 'Miami')]


def test_home_task():
    import pandas as pd
    pair = {'new_id': 'P002', 'existing_id': 'P001', 'score': 100, 'level': 'high'}
    make = lambda allowed: tasks.home_tasks({'username': 'a', 'role': 'admin'}, lambda p: p in allowed, 'GREEN', [], pd.DataFrame(),
                                            pd.DataFrame(), [], pd.DataFrame(), [], '2026-10-01', [pair])
    assert [(t['kind'], t['target']) for t in make({'daily.edit'})] == [('wait', 'issues')] and make(set()) == []
