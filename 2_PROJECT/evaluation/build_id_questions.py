# Builds evaluation/ask_questions_ids.json: questions on the three core tables (core.patient_master, core.admissions,
# core.facilities) that show when a model mixes up patient_id (one per person) and admission_id (one per visit).
#
# Every question has two queries:
#   reference_sql   the right one, with its answer in "expected"
#   trap_sql        the same question with the usual mix-up, with its answer in "trap_answer"
# The two answers are always different, so a model that returns the trap answer has made that mix-up. (When a question's
# right answer is a tie that includes the trap answer, trap_answer is null and that mix-up isn't looked for.)
#
# Each right answer is worked out twice, by the SQL and in pandas without SQL, and the file is only written if both
# agree. Run it from the project folder (it needs the database, not Ollama):
#   uv run python 2_PROJECT/evaluation/build_id_questions.py
#
# Then test the models on it:
#   uv run python 2_PROJECT/evaluation/compare_models.py --questions 2_PROJECT/evaluation/ask_questions_ids.json \
#       --report 2_PROJECT/docs/model_comparison_ids.md
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent      # also where compare_models.py is
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'app'))
import ask_ai
import store
from compare_models import norm

P, A, F = 'core.patient_master', 'core.admissions', 'core.facilities'
JOIN = f'{A} a JOIN {P} p ON p.patient_id = a.patient_id'

pat, adm, fac = (store.query(f'SELECT * FROM {t}') for t in (P, A, F))
adm['admit_date'] = pd.to_datetime(adm['admit_date'])
both = adm.merge(pat, on='patient_id')
visits = adm['patient_id'].value_counts()
longest = adm.sort_values('length_of_stay', ascending=False).iloc[0]
october = adm[(adm['admit_date'].dt.year == 2026) & (adm['admit_date'].dt.month == 10)]
in_october = both[both['admit_date'].isin(october['admit_date'])]
born = pd.to_datetime(in_october['birth_date'])
october_ages = in_october['admit_date'].dt.year - born.dt.year - (
    in_october['admit_date'].dt.strftime('%m%d') < born.dt.strftime('%m%d'))
top_regions = both['region'].mode()   # every region tied for the most admissions
central = fac.loc[fac['facility_name'] == 'Central Public Medical Center', 'facility_id'].iloc[0]
open_stays = adm[adm['discharge_date'].isna()]
assert visits.iloc[0] > visits.iloc[1] and (adm['length_of_stay'] == longest['length_of_stay']).sum() == 1   # no ties

COUNTED_VISITS = 'counted visits (admission_id) instead of people'
COUNTED_PEOPLE = 'counted people (patient_id) instead of visits'
Q = [
    # category, question, right SQL, pandas answer, mixed-up SQL, what the mix-up is
    ('People or visits', 'how many patients have been admitted',
     f'SELECT COUNT(DISTINCT patient_id) FROM {A}', adm['patient_id'].nunique(),
     f'SELECT COUNT(admission_id) FROM {A}', COUNTED_VISITS),
    ('People or visits', 'how many admissions are there in total',
     f'SELECT COUNT(*) FROM {A}', len(adm),
     f'SELECT COUNT(DISTINCT patient_id) FROM {A}', COUNTED_PEOPLE),
    ('People or visits', 'how many patients were admitted to F001',
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F001'",
     adm.loc[adm['facility_id'] == 'F001', 'patient_id'].nunique(),
     f"SELECT COUNT(admission_id) FROM {A} WHERE facility_id = 'F001'", COUNTED_VISITS),
    ('People or visits', 'how many admissions were at F002',
     f"SELECT COUNT(*) FROM {A} WHERE facility_id = 'F002'", (adm['facility_id'] == 'F002').sum(),
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F002'", COUNTED_PEOPLE),
    ('People or visits', 'how many patients had an elective admission',
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE admission_type = 'Elective'",
     adm.loc[adm['admission_type'] == 'Elective', 'patient_id'].nunique(),
     f"SELECT COUNT(admission_id) FROM {A} WHERE admission_type = 'Elective'", COUNTED_VISITS),
    ('People or visits', 'how many patients were admitted in October 2026',
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'",
     october['patient_id'].nunique(),
     f"SELECT COUNT(admission_id) FROM {A} WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'",
     COUNTED_VISITS),

    ('Visits per person', 'which patient has been admitted the most',
     f'SELECT patient_id, COUNT(*) AS n FROM {A} GROUP BY patient_id ORDER BY n DESC LIMIT 1', visits.index[0],
     f'SELECT admission_id, COUNT(*) AS n FROM {A} GROUP BY admission_id ORDER BY n DESC, admission_id LIMIT 1',
     'grouped by admission_id, so every group is one visit'),
    ('Visits per person', 'how many patients have been admitted more than once',
     f'SELECT COUNT(*) FROM (SELECT patient_id FROM {A} GROUP BY patient_id HAVING COUNT(*) > 1) AS t',
     (visits > 1).sum(),
     f'SELECT COUNT(*) FROM (SELECT admission_id FROM {A} GROUP BY admission_id HAVING COUNT(*) > 1) AS t',
     'grouped by admission_id, which never repeats'),
    ('Visits per person', 'how many patients have been admitted only once',
     f'SELECT COUNT(*) FROM (SELECT patient_id FROM {A} GROUP BY patient_id HAVING COUNT(*) = 1) AS t',
     (visits == 1).sum(),
     f'SELECT COUNT(*) FROM (SELECT admission_id FROM {A} GROUP BY admission_id HAVING COUNT(*) = 1) AS t',
     'grouped by admission_id, so every visit counts as "only once"'),
    ('Visits per person', 'what is the average number of admissions per patient',
     f'SELECT ROUND(COUNT(*) * 1.0 / COUNT(DISTINCT patient_id), 1) FROM {A}', visits.mean(),
     f'SELECT ROUND(COUNT(*) * 1.0 / COUNT(DISTINCT admission_id), 1) FROM {A}',
     'divided by visits instead of people'),
    ('Visits per person', 'how many days in total has P001 spent in hospital',
     f"SELECT SUM(length_of_stay) FROM {A} WHERE patient_id = 'P001'",
     adm.loc[adm['patient_id'] == 'P001', 'length_of_stay'].sum(),
     f"SELECT MAX(length_of_stay) FROM {A} WHERE patient_id = 'P001'", 'used one visit instead of all of them'),

    ('Which ID', 'which admission had the longest stay',
     f'SELECT admission_id FROM {A} ORDER BY length_of_stay DESC NULLS LAST LIMIT 1', longest['admission_id'],
     f'SELECT patient_id FROM {A} ORDER BY length_of_stay DESC NULLS LAST LIMIT 1',
     'returned the patient_id instead of the admission_id'),
    ('Which ID', 'which patient had the longest stay',
     f'SELECT patient_id FROM {A} ORDER BY length_of_stay DESC NULLS LAST LIMIT 1', longest['patient_id'],
     f'SELECT admission_id FROM {A} ORDER BY length_of_stay DESC NULLS LAST LIMIT 1',
     'returned the admission_id instead of the patient_id'),
    ('Which ID', 'which patient was admission A014 for',
     f"SELECT patient_id FROM {A} WHERE admission_id = 'A014'",
     adm.loc[adm['admission_id'] == 'A014', 'patient_id'].iloc[0],
     f"SELECT patient_id FROM {A} WHERE patient_id = 'A014'", 'looked for an admission ID in patient_id'),
    ('Which ID', 'what is the ID of P001\'s most recent admission',
     f"SELECT admission_id FROM {A} WHERE patient_id = 'P001' ORDER BY admit_date DESC LIMIT 1",
     adm[adm['patient_id'] == 'P001'].sort_values('admit_date')['admission_id'].iloc[-1],
     f"SELECT admission_id FROM {A} WHERE admission_id = 'P001' ORDER BY admit_date DESC LIMIT 1",
     'looked for a patient ID in admission_id'),

    ('Joined tables', 'how many female patients have been admitted',
     f"SELECT COUNT(DISTINCT a.patient_id) FROM {JOIN} WHERE p.sex = 'F'",
     both.loc[both['sex'] == 'F', 'patient_id'].nunique(),
     f"SELECT COUNT(*) FROM {JOIN} WHERE p.sex = 'F'", COUNTED_VISITS),
    ('Joined tables', 'how many admissions were for female patients',
     f"SELECT COUNT(*) FROM {JOIN} WHERE p.sex = 'F'", (both['sex'] == 'F').sum(),
     f"SELECT COUNT(*) FROM {P} WHERE sex = 'F'", COUNTED_PEOPLE),
    ('Joined tables', 'how many patients from the South have been admitted',
     f"SELECT COUNT(DISTINCT a.patient_id) FROM {JOIN} WHERE p.region = 'South'",
     both.loc[both['region'] == 'South', 'patient_id'].nunique(),
     f"SELECT COUNT(*) FROM {JOIN} WHERE p.region = 'South'", COUNTED_VISITS),
    ('Joined tables', 'how many Medicare patients have been admitted',
     f"SELECT COUNT(DISTINCT a.patient_id) FROM {JOIN} WHERE p.coverage_type = 'Medicare'",
     both.loc[both['coverage_type'] == 'Medicare', 'patient_id'].nunique(),
     f"SELECT COUNT(*) FROM {JOIN} WHERE p.coverage_type = 'Medicare'", COUNTED_VISITS),
    ('Joined tables', 'which region had the most admissions',
     # Two queries, so if two regions tie for the most, either one is right.
     [f'SELECT p.region, COUNT(*) AS n FROM {JOIN} GROUP BY p.region ORDER BY n DESC, p.region LIMIT 1',
      f'SELECT p.region, COUNT(*) AS n FROM {JOIN} GROUP BY p.region ORDER BY n DESC, p.region DESC LIMIT 1'],
     [min(top_regions), max(top_regions)],
     f'SELECT region, COUNT(*) AS n FROM {P} GROUP BY region ORDER BY n DESC, region LIMIT 1', COUNTED_PEOPLE),
    ('Joined tables', 'what is the average length of stay for male patients',
     f"SELECT ROUND(AVG(a.length_of_stay), 1) FROM {JOIN} WHERE p.sex = 'M'",
     both.loc[both['sex'] == 'M', 'length_of_stay'].mean(),
     f"SELECT ROUND(AVG(los), 1) FROM (SELECT AVG(a.length_of_stay) AS los FROM {JOIN} WHERE p.sex = 'M' "
     'GROUP BY a.patient_id) AS t', 'averaged each person first, so repeat visits count less'),
    ('Joined tables', 'how many patients were admitted to the Central Public Medical Center',
     f'SELECT COUNT(DISTINCT a.patient_id) FROM {A} a JOIN {F} f ON f.facility_id = a.facility_id '
     "WHERE f.facility_name = 'Central Public Medical Center'",
     adm.loc[adm['facility_id'] == central, 'patient_id'].nunique(),
     f'SELECT COUNT(*) FROM {A} a JOIN {F} f ON f.facility_id = a.facility_id '
     "WHERE f.facility_name = 'Central Public Medical Center'", COUNTED_VISITS),

    # In core an open stay has no discharge date at all (NULL). Everyone with an open stay has just one, so these two
    # check the NULL rule, not people against visits.
    ('Still in hospital', 'how many admissions have no discharge date yet',
     f'SELECT COUNT(*) FROM {A} WHERE discharge_date IS NULL', len(open_stays),
     f"SELECT COUNT(*) FROM {A} WHERE discharge_date = ''", "used = '' on a real date column"),
    ('Still in hospital', 'how many patients at F003 are still in hospital',
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F003' AND discharge_date IS NULL",
     open_stays.loc[open_stays['facility_id'] == 'F003', 'patient_id'].nunique(),
     f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F003' AND discharge_date = ''",
     "used = '' on a real date column"),

    # Age isn't stored. The mix-up takes the dates in the wrong order, so the age is negative.
    ('Age', 'what was the average age at admission in October 2026',
     f'SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(a.admit_date, p.birth_date))), 1) FROM {A} a '
     f'JOIN {P} p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01'", october_ages.mean(),
     f'SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(p.birth_date, a.admit_date))), 1) FROM {A} a '
     f'JOIN {P} p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01'",
     'subtracted the admit date from the birth date'),
    ('Age', 'how many patients were admitted in October 2026 and what were their sex and age',
     'SELECT COUNT(*) OVER () AS patients, p.patient_id, p.sex, EXTRACT(YEAR FROM AGE(MIN(a.admit_date), p.birth_date)) '
     f'AS age FROM {A} a JOIN {P} p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01' "
     'GROUP BY p.patient_id, p.sex, p.birth_date ORDER BY p.patient_id', october['patient_id'].nunique(),
     'SELECT COUNT(*) OVER () AS patients, p.patient_id, p.sex, EXTRACT(YEAR FROM AGE(a.admit_date, p.birth_date)) '
     f'AS age FROM {A} a JOIN {P} p ON p.patient_id = a.patient_id '
     "WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01' ORDER BY p.patient_id", COUNTED_VISITS),
]


def first(sql):
    rows = ask_ai.run_sql(sql).drop(columns=['n'], errors='ignore')
    return str(rows.iloc[0, 0]) if len(rows) else '(no rows)'


out = []
for i, (cat, question, right, check, trap, mistake) in enumerate(Q, 1):
    rights, checks = (right, check) if isinstance(right, list) else ([right], [check])
    answers = [first(sql) for sql in rights]
    assert [norm(a) for a in answers] == [norm(c) for c in checks], ('SQL and pandas disagree', question, answers, checks)
    try:
        wrong = first(trap)
    except store.DbError:
        wrong = '(SQL error)'
    if len(rights) > 1 and norm(wrong) in [norm(a) for a in answers]:
        wrong = None   # with a tie, the mix-up can land on one of the right answers; then it can't be told apart
    assert norm(wrong) not in [norm(a) for a in answers], ('the mix-up gives the right answer, so it would not show', question)
    out.append({'id': i, 'category': cat, 'question': question, 'look_in_rows': 1, 'reference_sql': rights,
                'expected': [[a] for a in answers], 'trap_sql': trap, 'trap_answer': wrong, 'trap_meaning': mistake})
    print(f'{i:>2}. {question} -> {" or ".join(answers)} | mixed up: {wrong} ({mistake})')

doc = {'about': 'Questions on core.patient_master, core.admissions and core.facilities that show when a model mixes up '
                'patient_id (one per person) and admission_id (one per visit). expected is the right answer; '
                'trap_answer is what the usual mix-up returns. Made by evaluation/build_id_questions.py.',
       'questions': out}
(HERE / 'ask_questions_ids.json').write_text(json.dumps(doc, indent=2) + '\n')
print(f'Wrote evaluation/ask_questions_ids.json ({len(out)} questions)')
