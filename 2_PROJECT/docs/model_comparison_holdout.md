# Ask the data: model comparison

20 questions from `2_PROJECT/tests/ask_questions_holdout.json`, run on 2026-12-20 17:31 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

## Result

**qwen3.5:4b (revised prompt)** got more right: **18 of 20**. **qwen3.5:4b (baseline prompt)** was faster (median 3.5 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b (baseline prompt) | **11 / 20** (55%) | 6 | 3 | 0 | 0 | 3.5 s | 3.6 s | 5.8 s | 1.2 min |
| qwen3.5:4b (revised prompt) | **18 / 20** (90%) | 1 | 1 | 0 | 0 | 3.5 s | 3.7 s | 6.6 s | 1.2 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the gold tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## Prompt change: qwen3.5:4b, baseline against revised

| Prompt | ✅ Correct | Median time | Average time | Total time |
|---|---|---|---|---|
| qwen3.5:4b (baseline prompt) | **11 / 20** (55%) | 3.5 s | 3.6 s | 1.2 min |
| qwen3.5:4b (revised prompt) | **18 / 20** (90%) | 3.5 s | 3.7 s | 1.2 min |

**Newly correct** with the revised prompt: 7. **Regressions** (right before, wrong now): 0. Wrong with both: 2.

**Newly correct**

| # | Question | Baseline | Revised |
|---|---|---|---|
| 4 | how many patients were born in the 1970s | 💥 SQL error | ✅ correct |
| 6 | how many patients were admitted to F002 | ❌ wrong answer | ✅ correct |
| 8 | which facility had the most emergency admissions | 💥 SQL error | ✅ correct |
| 12 | what is the average length of stay for urgent admissions | 💥 SQL error | ✅ correct |
| 14 | which admission at F002 had the longest stay | ❌ wrong answer | ✅ correct |
| 16 | how many patients at F003 are still in hospital | ❌ wrong answer | ✅ correct |
| 20 | how many admissions started on Commercial coverage and ended on Medicare | ❌ wrong answer | ✅ correct |

**Wrong with both**

| # | Question | Baseline | Revised |
|---|---|---|---|
| 7 | how many patients have been admitted more than once | ❌ wrong answer | ❌ wrong answer |
| 11 | what is the shortest hospital stay in days | ❌ wrong answer | 💥 SQL error |

## Where they agree

| Both right | Only qwen3.5:4b (baseline prompt) right | Only qwen3.5:4b (revised prompt) right | Both wrong |
|---|---|---|---|
| 11 | 0 | 7 | 2 |

## By kind of question

| Kind | Questions | qwen3.5:4b (baseline prompt) | qwen3.5:4b (revised prompt) |
|---|---|---|---|
| Counts | 3 | 3 / 3 | 3 / 3 |
| Patients | 4 | 1 / 4 | 3 / 4 |
| Most common | 3 | 2 / 3 | 3 / 3 |
| Length of stay | 6 | 2 / 6 | 5 / 6 |
| Dates | 3 | 3 / 3 | 3 / 3 |
| Coverage changes | 1 | 0 / 1 | 1 / 1 |

## Question by question

| # | Question | Right answer | qwen3.5:4b (baseline prompt) | qwen3.5:4b (revised prompt) |
|---|---|---|---|---|
| 1 | how many urgent admissions were there in total | 7 | ✅ 7 (5.3 s) | ✅ 7 (6.0 s) |
| 2 | how many emergency admissions were there at the south hospital | 4 | ✅ South Public Medical Center, Emergency, 4 (4.1 s) | ✅ 4 (3.4 s) |
| 3 | how many admissions had Medicare coverage when the patient was admitted | 6 | ✅ 6 (2.9 s) | ✅ 6 (2.6 s) |
| 4 | how many patients were born in the 1970s | 3 | 💥 function pg_catalog.extract(unknown, character varying) (3.4 s) | ✅ 3 (4.4 s) |
| 5 | how many different patients have been admitted | 18 | ✅ 18 (2.0 s) | ✅ 18 (2.0 s) |
| 6 | how many patients were admitted to F002 | 5 | ❌ F002, 9 (2.4 s) | ✅ 5 (2.9 s) |
| 7 | how many patients have been admitted more than once | 3 | ❌ P001, 5 (+2 more) (3.0 s) | ❌ 1 (+2 more) (3.1 s) |
| 8 | which facility had the most emergency admissions | F003 or South Public Medical Center | 💥 missing FROM-clause entry for table "g_facilities" (5.8 s) | ✅ F003, 4 (6.6 s) |
| 9 | which patient has the most coverage periods | P001 | ✅ P001, 3 (2.4 s) | ✅ P001, 3 (3.2 s) |
| 10 | which patient has the most admissions at F002 | P001 | ✅ P001, 4 (3.5 s) | ✅ P001, 4 (3.9 s) |
| 11 | what is the shortest hospital stay in days | 0 | ❌ 2 (3.4 s) | 💥 column "gold_decision_ready_admissions.length_of_stay"  (5.6 s) |
| 12 | what is the average length of stay for urgent admissions | 2.0 | 💥 type "double" does not exist (4.0 s) | ✅ 2.0 (3.6 s) |
| 13 | which facility has the longest average stay | F003 or South Public Medical Center | ✅ F003, South Public Medical Center, 11.7500000000000000 (+2 more) (4.7 s) | ✅ F003, 11.8 (4.1 s) |
| 14 | which admission at F002 had the longest stay | A014 | ❌ F002, 11, 1 (3.9 s) | ✅ A014, 11 (4.0 s) |
| 15 | how many admissions lasted 3 days or less | 12 | ✅ 12 (2.7 s) | ✅ 12 (3.5 s) |
| 16 | how many patients at F003 are still in hospital | 3 | ❌ F003, 7 (3.7 s) | ✅ 3 (3.4 s) |
| 17 | how many admissions were there in the first week of October 2026 | 2 | ✅ 2 (3.6 s) | ✅ 2 (3.5 s) |
| 18 | when was the most recent discharge | 2026-11-14 | ✅ 2026-11-14 (3.2 s) | ✅ 2026-11-14 (2.3 s) |
| 19 | when was P003 first admitted | 2026-10-14 | ✅ 2026-10-14 (2.3 s) | ✅ 2026-10-14 (2.3 s) |
| 20 | how many admissions started on Commercial coverage and ended on Medicare | 2 | ❌ 1, A006, P004, F003, 2026-10-21, 2026-11-14, Commercial to Medicare (4.8 s) | ✅ 2 (2.7 s) |

## The SQL each model wrote

### 1. how many urgent admissions were there in total

Counts. Right answer: **7**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.3 s

```sql
SELECT COUNT(*) AS total_urgent_admissions FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent';
```
Result: 7

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.0 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent';
```
Result: 7

### 2. how many emergency admissions were there at the south hospital

Counts. Right answer: **4**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 4.1 s

```sql
SELECT facility_name AS hospital, admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions a JOIN gold_facilities f ON a.facility_id = f.facility_id WHERE a.admission_type = 'Emergency' AND f.facility_name = 'South Public Medical Center' GROUP BY facility_name, admission_type ORDER BY count DESC;
```
Result: South Public Medical Center, Emergency, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND admission_type = 'Emergency';
```
Result: 4

### 3. how many admissions had Medicare coverage when the patient was admitted

Counts. Right answer: **6**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 2.9 s

```sql
SELECT COUNT(*) AS total_count FROM gold_decision_ready_admissions a JOIN gold_admission_coverage c ON a.admission_id = c.admission_id WHERE LOWER(c.coverage_at_admit) = 'medicare';
```
Result: 6

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.6 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE coverage_at_admit = 'Medicare';
```
Result: 6

### 4. how many patients were born in the 1970s

Patients. Right answer: **3**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 3.4 s

```sql
SELECT COUNT(*) AS patient_count, birth_date FROM gold_patients WHERE EXTRACT(YEAR FROM birth_date) BETWEEN 1970 AND 1979 GROUP BY birth_date ORDER BY patient_count DESC;
```
Why: function pg_catalog.extract(unknown, character varying) does not exist

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.4 s

```sql
SELECT COUNT(DISTINCT p.patient_id) FROM gold_patients p WHERE CAST(p.birth_date AS DATE) >= '1970-01-01' AND CAST(p.birth_date AS DATE) < '1980-01-01'
```
Result: 3

### 5. how many different patients have been admitted

Patients. Right answer: **18**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 2.0 s

```sql
SELECT COUNT(DISTINCT patient_id) AS "number_of_different_patients" FROM gold_decision_ready_admissions;
```
Result: 18

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.0 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_decision_ready_admissions;
```
Result: 18

### 6. how many patients were admitted to F002

Patients. Right answer: **5**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 2.4 s

```sql
SELECT facility_id, COUNT(*) AS patient_count FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY facility_id;
```
Result: F002, 9

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.9 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_decision_ready_admissions WHERE facility_id = 'F002';
```
Result: 5

### 7. how many patients have been admitted more than once

Patients. Right answer: **3**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 3.0 s

```sql
SELECT patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY patient_id HAVING COUNT(*) > 1 ORDER BY admission_count DESC;
```
Result: P001, 5 / P002, 2 / P003, 2

**qwen3.5:4b (revised prompt)**: ❌ wrong answer in 3.1 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_decision_ready_admissions GROUP BY patient_id HAVING COUNT(*) > 1;
```
Result: 1 / 1 / 1

### 8. which facility had the most emergency admissions

Most common. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 5.8 s

```sql
SELECT g_facilities.facility_name, COUNT(*) AS admission_count FROM gold_decision_ready_admissions d JOIN gold_facilities g ON d.facility_id = g.facility_id WHERE d.admission_type = 'Emergency' GROUP BY g_facilities.facility_name ORDER BY admission_count DESC LIMIT 1;
```
Why: missing FROM-clause entry for table "g_facilities"

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.6 s

```sql
SELECT facility_id, COUNT(*) AS total_emergency_admissions FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' GROUP BY facility_id ORDER BY total_emergency_admissions DESC LIMIT 1;
```
Result: F003, 4

### 9. which patient has the most coverage periods

Most common. Right answer: **P001**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 2.4 s

```sql
SELECT gph.patient_id, COUNT(*) AS period_count FROM gold_scd2_coverage_history gph GROUP BY gph.patient_id ORDER BY period_count DESC LIMIT 1;
```
Result: P001, 3

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.2 s

```sql
SELECT patient_id, COUNT(*) AS period_count FROM gold_scd2_coverage_history GROUP BY patient_id ORDER BY period_count DESC NULLS LAST LIMIT 1;
```
Result: P001, 3

### 10. which patient has the most admissions at F002

Most common. Right answer: **P001**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 3.5 s

```sql
SELECT p.patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions a JOIN gold_patients p ON a.patient_id = p.patient_id WHERE a.facility_id = 'F002' GROUP BY p.patient_id ORDER BY admission_count DESC LIMIT 1;
```
Result: P001, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.9 s

```sql
SELECT patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY patient_id ORDER BY admission_count DESC LIMIT 1;
```
Result: P001, 4

### 11. what is the shortest hospital stay in days

Length of stay. Right answer: **0**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 3.4 s

```sql
SELECT MIN(CAST(NULLIF(length_of_stay, '') AS INTEGER)) AS shortest_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' AND CAST(NULLIF(length_of_stay, '') AS INTEGER) > 0;
```
Result: 2

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 5.6 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) ASC NULLS FIRST LIMIT 1;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

### 12. what is the average length of stay for urgent admissions

Length of stay. Right answer: **2.0**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 4.0 s

```sql
SELECT CAST(NULLIF(length_of_stay, '') AS INTEGER) / COUNT(*)::DOUBLE AS avg_length_of_stay, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent' AND length_of_stay != '' GROUP BY 1 ORDER BY 1 DESC
```
Why: type "double" does not exist

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.6 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent';
```
Result: 2.0

### 13. which facility has the longest average stay

Length of stay. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 4.7 s

```sql
SELECT g.facility_id, g.facility_name, AVG(CAST(NULLIF(gad.length_of_stay, '') AS INTEGER)) AS avg_length_of_stay FROM gold_decision_ready_admissions gad JOIN gold_facilities g ON gad.facility_id = g.facility_id WHERE gad.discharge_date != '' GROUP BY g.facility_id, g.facility_name ORDER BY avg_length_of_stay DESC;
```
Result: F003, South Public Medical Center, 11.7500000000000000 / F002, Central Public Medical Center, 3.1428571428571429 / F001, North Public Medical Center, 2.1428571428571429

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.1 s

```sql
SELECT facility_id, ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) AS avg_length_of_stay FROM gold_decision_ready_admissions GROUP BY facility_id ORDER BY AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)) DESC NULLS LAST LIMIT 1;
```
Result: F003, 11.8

### 14. which admission at F002 had the longest stay

Length of stay. Right answer: **A014**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 3.9 s

```sql
SELECT facility_id, length_of_stay, COUNT(*) AS cnt FROM gold_decision_ready_admissions WHERE facility_id = 'F002' AND length_of_stay != '' GROUP BY facility_id, length_of_stay ORDER BY CAST(NULLIF(length_of_stay, '') AS INTEGER) DESC LIMIT 1;
```
Result: F002, 11, 1

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.0 s

```sql
SELECT admission_id, length_of_stay FROM gold_decision_ready_admissions WHERE facility_id = 'F002' ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) DESC NULLS LAST LIMIT 1;
```
Result: A014, 11

### 15. how many admissions lasted 3 days or less

Length of stay. Right answer: **12**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 2.7 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE CAST(NULLIF(length_of_stay, '') AS INTEGER) <= 3;
```
Result: 12

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.5 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(NULLIF(length_of_stay, '') AS NUMERIC) <= 3;
```
Result: 12

### 16. how many patients at F003 are still in hospital

Length of stay. Right answer: **3**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 3.7 s

```sql
SELECT facility_id, COUNT(*) AS patient_count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND discharge_date IS NOT NULL GROUP BY facility_id ORDER BY patient_count DESC;
```
Result: F003, 7

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND discharge_date = '';
```
Result: 3

### 17. how many admissions were there in the first week of October 2026

Dates. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 3.6 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-10-08';
```
Result: 2

**qwen3.5:4b (revised prompt)**: ✅ correct in 3.5 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-10-08';
```
Result: 2

### 18. when was the most recent discharge

Dates. Right answer: **2026-11-14**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 3.2 s

```sql
SELECT MAX(CAST(discharge_date AS DATE)) AS most_recent_discharge FROM gold_decision_ready_admissions WHERE discharge_date != '' AND discharge_date >= '2026-11-01';
```
Result: 2026-11-14

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.3 s

```sql
SELECT MAX(discharge_date) AS most_recent_discharge FROM gold_decision_ready_admissions WHERE discharge_date <> '';
```
Result: 2026-11-14

### 19. when was P003 first admitted

Dates. Right answer: **2026-10-14**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 2.3 s

```sql
SELECT admit_date FROM gold_decision_ready_admissions WHERE patient_id = 'P003' ORDER BY admit_date ASC LIMIT 1;
```
Result: 2026-10-14

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.3 s

```sql
SELECT MIN(admit_date) AS first_admission_date FROM gold_decision_ready_admissions WHERE patient_id = 'P003';
```
Result: 2026-10-14

### 20. how many admissions started on Commercial coverage and ended on Medicare

Coverage changes. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 4.8 s

```sql
SELECT COUNT(*) AS total_count, admission_id, patient_id, facility_id, admit_date, discharge_date, 'Commercial to Medicare' AS transition_type FROM gold_admission_coverage WHERE coverage_at_admit = 'Commercial' AND coverage_at_discharge = 'Medicare' GROUP BY admission_id, patient_id, facility_id, admit_date, discharge_date ORDER BY total_count DESC LIMIT 1;
```
Result: 1, A006, P004, F003, 2026-10-21, 2026-11-14, Commercial to Medicare

**qwen3.5:4b (revised prompt)**: ✅ correct in 2.7 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE coverage_at_admit = 'Commercial' AND coverage_at_discharge = 'Medicare';
```
Result: 2

