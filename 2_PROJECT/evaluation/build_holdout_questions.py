# Builds evaluation/ask_questions_holdout.json: 20 Ask the data questions kept apart from evaluation/ask_questions.json.
# They were written after the revised prompt in app/ask_ai.py was finished and are never used to change it, so the
# score on them shows how the prompts do on questions they weren't written for.
#
# Each answer is worked out twice, in two independent ways, and the file is only written if both agree:
#   1. a hand-written reference SQL query, run on the database (this is what compare_models.py checks against)
#   2. the same question answered in pandas from the full gold tables, without SQL
#
# Run it from the project folder (it needs the database, not Ollama):
#   uv run python 2_PROJECT/evaluation/build_holdout_questions.py
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'app'))
import ask_ai
import store

A, C, P, F, H = ('gold_decision_ready_admissions', 'gold_admission_coverage', 'gold_patients', 'gold_facilities',
                 'gold_scd2_coverage_history')
LOS = "CAST(NULLIF(length_of_stay, '') AS NUMERIC)"

# The gold tables for the pandas answers. Every column is text, like in the database; los is length_of_stay as a
# number (empty for an open stay).
adm, cov, pat, fac, hist = (store.query(f'SELECT * FROM {t}') for t in (A, C, P, F, H))
adm['los'] = pd.to_numeric(adm['length_of_stay'].replace('', None))
name = dict(zip(fac['facility_id'], fac['facility_name']))


def top(series):
    # The most common value of a column, refusing a tie (a tie would make "the" answer ambiguous).
    counts = series.value_counts()
    assert len(counts) == 1 or counts.iloc[0] > counts.iloc[1], ('tie', counts.head(3).to_dict())
    return counts.index[0]


emergency = adm[adm['admission_type'] == 'Emergency']
avg_by_facility = adm.groupby('facility_id')['los'].mean().sort_values(ascending=False)
assert avg_by_facility.iloc[0] > avg_by_facility.iloc[1]
f002 = adm[(adm['facility_id'] == 'F002') & adm['los'].notna()].sort_values('los', ascending=False)
assert f002['los'].iloc[0] > f002['los'].iloc[1]
open_stays = adm[adm['discharge_date'] == '']

Q = [
    # category, question, [reference SQL], [pandas answer for each reference]
    ('Counts', 'how many urgent admissions were there in total',
     [f"SELECT COUNT(*) FROM {A} WHERE admission_type = 'Urgent'"],
     [[(adm['admission_type'] == 'Urgent').sum()]]),
    ('Counts', 'how many emergency admissions were there at the south hospital',
     [f"SELECT COUNT(*) FROM {A} WHERE admission_type = 'Emergency' AND facility_id = 'F003'"],
     [[(emergency['facility_id'] == 'F003').sum()]]),
    ('Counts', 'how many admissions had Medicare coverage when the patient was admitted',
     [f"SELECT COUNT(*) FROM {C} WHERE coverage_at_admit = 'Medicare'"],
     [[(cov['coverage_at_admit'] == 'Medicare').sum()]]),
    ('Patients', 'how many patients were born in the 1970s',
     [f"SELECT COUNT(*) FROM {P} WHERE birth_date >= '1970-01-01' AND birth_date < '1980-01-01'"],
     [[pat['birth_date'].str[:3].eq('197').sum()]]),
    ('Patients', 'how many different patients have been admitted',
     [f'SELECT COUNT(DISTINCT patient_id) FROM {A}'],
     [[adm['patient_id'].nunique()]]),
    ('Patients', 'how many patients were admitted to F002',
     [f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F002'"],
     [[adm.loc[adm['facility_id'] == 'F002', 'patient_id'].nunique()]]),
    ('Patients', 'how many patients have been admitted more than once',
     [f'SELECT COUNT(*) FROM (SELECT patient_id FROM {A} GROUP BY patient_id HAVING COUNT(*) > 1) AS repeat_patients'],
     [[(adm['patient_id'].value_counts() > 1).sum()]]),
    ('Most common', 'which facility had the most emergency admissions',
     [f"SELECT facility_id, COUNT(*) AS n FROM {A} WHERE admission_type = 'Emergency' GROUP BY 1 ORDER BY n DESC LIMIT 1",
      f"SELECT f.facility_name FROM {A} a JOIN {F} f ON f.facility_id = a.facility_id "
      "WHERE a.admission_type = 'Emergency' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1"],
     [[top(emergency['facility_id'])], [name[top(emergency['facility_id'])]]]),
    ('Most common', 'which patient has the most coverage periods',
     [f'SELECT patient_id, COUNT(*) AS n FROM {H} GROUP BY 1 ORDER BY n DESC LIMIT 1'],
     [[top(hist['patient_id'])]]),
    ('Most common', 'which patient has the most admissions at F002',
     [f"SELECT patient_id, COUNT(*) AS n FROM {A} WHERE facility_id = 'F002' GROUP BY 1 ORDER BY n DESC LIMIT 1"],
     [[top(adm.loc[adm['facility_id'] == 'F002', 'patient_id'])]]),
    ('Length of stay', 'what is the shortest hospital stay in days',
     [f'SELECT MIN({LOS}) FROM {A}'],
     [[adm['los'].min()]]),
    ('Length of stay', 'what is the average length of stay for urgent admissions',
     [f"SELECT ROUND(AVG({LOS}), 1) FROM {A} WHERE admission_type = 'Urgent'"],
     [[round(adm.loc[adm['admission_type'] == 'Urgent', 'los'].mean(), 1)]]),
    ('Length of stay', 'which facility has the longest average stay',
     [f'SELECT facility_id FROM {A} GROUP BY 1 ORDER BY AVG({LOS}) DESC NULLS LAST LIMIT 1',
      f'SELECT f.facility_name FROM {A} a JOIN {F} f ON f.facility_id = a.facility_id '
      f'GROUP BY 1 ORDER BY AVG(CAST(NULLIF(a.length_of_stay, \'\') AS NUMERIC)) DESC NULLS LAST LIMIT 1'],
     [[avg_by_facility.index[0]], [name[avg_by_facility.index[0]]]]),
    ('Length of stay', 'which admission at F002 had the longest stay',
     [f"SELECT admission_id FROM {A} WHERE facility_id = 'F002' AND {LOS} IS NOT NULL ORDER BY {LOS} DESC LIMIT 1"],
     [[f002['admission_id'].iloc[0]]]),
    ('Length of stay', 'how many admissions lasted 3 days or less',
     [f'SELECT COUNT(*) FROM {A} WHERE {LOS} <= 3'],
     [[(adm['los'] <= 3).sum()]]),
    ('Length of stay', 'how many patients at F003 are still in hospital',
     [f"SELECT COUNT(DISTINCT patient_id) FROM {A} WHERE facility_id = 'F003' AND discharge_date = ''"],
     [[open_stays.loc[open_stays['facility_id'] == 'F003', 'patient_id'].nunique()]]),
    ('Dates', 'how many admissions were there in the first week of October 2026',
     [f"SELECT COUNT(*) FROM {A} WHERE admit_date BETWEEN '2026-10-01' AND '2026-10-07'"],
     [[adm['admit_date'].between('2026-10-01', '2026-10-07').sum()]]),
    ('Dates', 'when was the most recent discharge',
     [f"SELECT MAX(discharge_date) FROM {A} WHERE discharge_date <> ''"],
     [[adm.loc[adm['discharge_date'] != '', 'discharge_date'].max()]]),
    ('Dates', 'when was P003 first admitted',
     [f"SELECT MIN(admit_date) FROM {A} WHERE patient_id = 'P003'"],
     [[adm.loc[adm['patient_id'] == 'P003', 'admit_date'].min()]]),
    ('Coverage changes', 'how many admissions started on Commercial coverage and ended on Medicare',
     [f"SELECT COUNT(*) FROM {C} WHERE coverage_at_admit = 'Commercial' AND coverage_at_discharge = 'Medicare'"],
     [[((cov['coverage_at_admit'] == 'Commercial') & (cov['coverage_at_discharge'] == 'Medicare')).sum()]]),
]
assert len(Q) == 20, len(Q)


def norm(v):
    try:
        f = round(float(v), 1)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(v).strip().lower()


old = {q['question'] for q in json.loads((HERE / 'ask_questions.json').read_text())['questions']}
out = []
for i, (cat, question, refs, checks) in enumerate(Q, 1):
    assert question not in old, ('already in the tuning set', question)
    expected = []
    for sql, check in zip(refs, checks):
        row = ask_ai.run_sql(sql).drop(columns=['n'], errors='ignore').iloc[0]
        assert row.notna().all(), (question, sql)
        assert [norm(v) for v in row] == [norm(v) for v in check], ('SQL and pandas disagree', question,
                                                                     list(row), check)
        expected.append([str(v) for v in row])
    out.append({'id': i, 'category': cat, 'question': question, 'look_in_rows': 1,
                'reference_sql': refs, 'expected': expected})
    print(f'{i:>2}. {question} -> {" or ".join(", ".join(e) for e in expected)}')

run_id = store.query('SELECT run_id FROM pipeline_runs WHERE released ORDER BY started_at DESC LIMIT 1')['run_id'][0]
doc = {
    'about': 'Held-out Ask the data questions: written after the revised prompt in ask_ai.py and never used to change '
             'it. Each expected answer comes from a hand-written reference query and was checked against a separate '
             f'pandas calculation on the released gold data (run {run_id}); see evaluation/build_holdout_questions.py. '
             'Marked the same way as ask_questions.json.',
    'questions': out,
}
(HERE / 'ask_questions_holdout.json').write_text(json.dumps(doc, indent=2) + '\n')
print('Wrote evaluation/ask_questions_holdout.json')
