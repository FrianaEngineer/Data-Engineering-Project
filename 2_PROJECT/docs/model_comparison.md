# Ask the data: model comparison

50 questions from `2_PROJECT/tests/ask_questions.json`, run on 2026-12-20 17:28 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

## Result

**qwen3.5:4b (revised prompt)** got more right: **43 of 50**. **qwen3.5:4b (revised prompt)** was faster (median 7.2 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b (baseline prompt) | **36 / 50** (72%) | 6 | 7 | 1 | 0 | 7.8 s | 8.4 s | 19.0 s | 7.0 min |
| qwen3.5:4b (revised prompt) | **43 / 50** (86%) | 1 | 5 | 1 | 0 | 7.2 s | 8.4 s | 18.5 s | 7.0 min |
| sqlcoder-chat:latest | **28 / 50** (56%) | 5 | 15 | 1 | 1 | 8.2 s | 10.6 s | 25.3 s | 8.8 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the gold tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## Prompt change: qwen3.5:4b, baseline against revised

| Prompt | ✅ Correct | Median time | Average time | Total time |
|---|---|---|---|---|
| qwen3.5:4b (baseline prompt) | **36 / 50** (72%) | 7.8 s | 8.4 s | 7.0 min |
| qwen3.5:4b (revised prompt) | **43 / 50** (86%) | 7.2 s | 8.4 s | 7.0 min |

**Newly correct** with the revised prompt: 11. **Regressions** (right before, wrong now): 4. Wrong with both: 3.

**Newly correct**

| # | Question | Baseline | Revised |
|---|---|---|---|
| 2 | how many patients are there | ❌ wrong answer | ✅ correct |
| 13 | how many male patients are there | 🚫 blocked | ✅ correct |
| 18 | what is the most common admission type | ❌ wrong answer | ✅ correct |
| 28 | what is the average length of stay | ❌ wrong answer | ✅ correct |
| 32 | what is the average length of stay for emergency admissions | 💥 SQL error | ✅ correct |
| 33 | which admission type has the longest average stay | 💥 SQL error | ✅ correct |
| 34 | what is the average length of stay at F002 | 💥 SQL error | ✅ correct |
| 35 | how many admissions lasted more than 5 days | 💥 SQL error | ✅ correct |
| 37 | how many patients are still in hospital | ❌ wrong answer | ✅ correct |
| 41 | when was the first admission | ❌ wrong answer | ✅ correct |
| 47 | how many patients have ever changed coverage | ❌ wrong answer | ✅ correct |

**Regressions**

| # | Question | Baseline | Revised |
|---|---|---|---|
| 15 | which region do most Medicaid patients live in | ✅ correct | 💥 SQL error |
| 29 | what is the longest hospital stay in days | ✅ correct | 💥 SQL error |
| 31 | which patient had the longest stay | ✅ correct | 💥 SQL error |
| 49 | what coverage did P004 have when admitted | ✅ correct | ❌ wrong answer |

**Wrong with both**

| # | Question | Baseline | Revised |
|---|---|---|---|
| 16 | who is the oldest patient | 💥 SQL error | 💥 SQL error |
| 22 | what is the most common coverage type | 💥 SQL error | 🚫 blocked |
| 27 | whats the most common admission and cov type in F001 | 💥 SQL error | 💥 SQL error |

## By kind of question

| Kind | Questions | qwen3.5:4b (baseline prompt) | qwen3.5:4b (revised prompt) | sqlcoder-chat:latest |
|---|---|---|---|---|
| Counts | 10 | 9 / 10 | 10 / 10 | 9 / 10 |
| Patients | 7 | 5 / 7 | 5 / 7 | 4 / 7 |
| Most common | 10 | 7 / 10 | 8 / 10 | 7 / 10 |
| Length of stay | 11 | 5 / 11 | 9 / 11 | 0 / 11 |
| Dates | 7 | 6 / 7 | 7 / 7 | 4 / 7 |
| Coverage changes | 5 | 4 / 5 | 4 / 5 | 4 / 5 |

## Question by question

| # | Question | Right answer | qwen3.5:4b (baseline prompt) | qwen3.5:4b (revised prompt) | sqlcoder-chat:latest |
|---|---|---|---|---|---|
| 1 | how many admissions are there in total | 24 | ✅ 24 (11.6 s) | ✅ 24 (11.2 s) | ✅ 24 (12.8 s) |
| 2 | how many patients are there | 18 | ❌ 24 (3.8 s) | ✅ 18 (5.4 s) | ✅ 18 (3.8 s) |
| 3 | how many times has P004 been admitted | 1 | ✅ 1 (5.2 s) | ✅ 1 (7.6 s) | ✅ 1 (17.3 s) |
| 4 | how many times has P001 been admitted | 5 | ✅ 5 (5.4 s) | ✅ 5 (7.0 s) | ✅ 5 (17.9 s) |
| 5 | how many admissions does P002 have | 2 | ✅ 2 (5.6 s) | ✅ 2 (6.2 s) | ❌ 0 (20.6 s) |
| 6 | how many admissions were at F002 | 9 | ✅ F002, 9 (6.2 s) | ✅ 9 (6.6 s) | ✅ 9 (14.3 s) |
| 7 | how many admissions were at the North Public Medical Center | 8 | ✅ North Public Medical Center, 8 (9.5 s) | ✅ 8 (10.3 s) | ✅ 8 (15.3 s) |
| 8 | how many emergency admissions were there | 7 | ✅ 7 (5.3 s) | ✅ 7 (4.7 s) | ✅ 7 (14.7 s) |
| 9 | how many elective admissions were there at F001 | 4 | ✅ F001, Elective, 4 (8.6 s) | ✅ 4 (7.3 s) | ✅ 4 (17.4 s) |
| 10 | how many urgent admissions were there in F003 | 1 | ✅ F003, Urgent, 1 (9.3 s) | ✅ 1 (7.2 s) | ✅ 1 (18.9 s) |
| 11 | how many patients have Medicaid | 7 | ✅ 7 (5.8 s) | ✅ 7 (6.0 s) | 💥 column gold_admission_coverage.coverage_type does not e (25.2 s) |
| 12 | how many patients have Commercial coverage | 5 | ✅ 5 (5.6 s) | ✅ 5 (5.7 s) | 💥 column gold_admission_coverage.coverage_type does not e (25.3 s) |
| 13 | how many male patients are there | 9 | 🚫 The query uses tables outside the released gold data: g (5.8 s) | ✅ 9 (6.0 s) | ✅ 9 (19.2 s) |
| 14 | how many patients live in the Midwest | 4 | ✅ 4 (6.1 s) | ✅ 4 (5.9 s) | ✅ 4 (21.7 s) |
| 15 | which region do most Medicaid patients live in | Northeast | ✅ Northeast, 4 (19.0 s) | 💥 missing FROM-clause entry for table "r" (17.1 s) | ✅ Northeast, 3 (6.3 s) |
| 16 | who is the oldest patient | P006 | 💥 cannot cast type date to integer (18.2 s) | 💥 column "gold_patients.birth_date" must appear in the GR (8.0 s) | 💥 column "admission_id" does not exist (5.4 s) |
| 17 | how many patients were born before 1960 | 4 | ✅ 4 (9.5 s) | ✅ 4 (8.0 s) | ✅ 4 (5.5 s) |
| 18 | what is the most common admission type | Elective | ❌ Urgent, 4 (11.5 s) | ✅ Elective, 10 (6.8 s) | ✅ Elective, 10 (5.7 s) |
| 19 | which facility had the most admissions | F002 or Central Public Medical Center | ✅ F002, 9 (6.0 s) | ✅ F002, 9 (6.6 s) | ✅ F002, 9 (9.0 s) |
| 20 | which facility had the fewest admissions | F003 or South Public Medical Center | ✅ South Public Medical Center, 7 (+2 more) (12.1 s) | ✅ F003, 7 (7.0 s) | ✅ F003, 7 (8.8 s) |
| 21 | which patient has been admitted the most | P001 | ✅ P001, 5 (6.4 s) | ✅ P001, 5 (8.1 s) | ✅ P001, 5 (9.1 s) |
| 22 | what is the most common coverage type | Medicaid or Commercial | 💥 operator does not exist: character varying = integer (6.4 s) | 🚫 Only one statement is allowed. (18.5 s) | 💥 column "coverage_type" does not exist (5.3 s) |
| 23 | what was the most common coverage at admission | Commercial | ✅ Commercial, 10 (7.1 s) | ✅ Commercial, 10 (7.1 s) | 💥 column "coverage_at_admission" does not exist (5.4 s) |
| 24 | what is the most common admission type in F001 | Elective | ✅ Elective, 4 (7.0 s) | ✅ Elective, 4 (9.2 s) | ✅ Elective, 4 (6.0 s) |
| 25 | what is the most common admission type at F003 | Emergency | ✅ Emergency, 4 (7.1 s) | ✅ Emergency, 4 (9.1 s) | ✅ Emergency, 4 (6.0 s) |
| 26 | what was the most common coverage at admit in F002 | Commercial | ✅ Commercial, 4 (8.3 s) | ✅ Commercial, 4 (9.9 s) | ✅ Commercial (8.2 s) |
| 27 | whats the most common admission and cov type in F001 | Elective, Medicaid | 💥 column "coverage_at_admit" does not exist (11.5 s) | 💥 column g1.coverage_at_admit does not exist (17.6 s) | 💥 column gold_admission_coverage.coverage_type does not e (10.6 s) |
| 28 | what is the average length of stay | 4.7 | ❌ None (8.9 s) | ✅ 4.7 (7.6 s) | 💥 invalid input syntax for type integer: "" (6.1 s) |
| 29 | what is the longest hospital stay in days | 24 | ✅ 24 (5.3 s) | 💥 column "gold_decision_ready_admissions.length_of_stay"  (16.9 s) | ❓ The reply had no SQL in it. (4.2 s) |
| 30 | which admission had the longest stay | A006 | ✅ A006, 24 (5.8 s) | ✅ A006, 24 (9.5 s) | 💥 invalid input syntax for type integer: "" (7.5 s) |
| 31 | which patient had the longest stay | P004 | ✅ P004, 24 (7.7 s) | 💥 column "gold_decision_ready_admissions.length_of_stay"  (13.9 s) | ❌ P013, 6 (7.9 s) |
| 32 | what is the average length of stay for emergency admissions | 6.4 | 💥 type "double" does not exist (10.5 s) | ✅ 6.4 (9.1 s) | 💥 invalid input syntax for type integer: "" (6.3 s) |
| 33 | which admission type has the longest average stay | Emergency | 💥 column "gold_decision_ready_admissions.length_of_stay"  (6.8 s) | ✅ 6.4, Emergency (10.7 s) | 💥 function avg(character varying) does not exist (6.8 s) |
| 34 | what is the average length of stay at F002 | 3.1 | 💥 column "gold_decision_ready_admissions.length_of_stay"  (9.3 s) | ✅ 3.1 (9.2 s) | 💥 invalid input syntax for type integer: "" (8.5 s) |
| 35 | how many admissions lasted more than 5 days | 4 | 💥 column "gold_decision_ready_admissions.length_of_stay"  (10.5 s) | ✅ 4 (6.8 s) | 💥 invalid input syntax for type integer: "" (6.6 s) |
| 36 | how many stays were 0 days long | 7 | ✅ 7 (8.0 s) | ✅ 7 (7.0 s) | 💥 invalid input syntax for type integer: "" (6.3 s) |
| 37 | how many patients are still in hospital | 6 | ❌ 0 (5.3 s) | ✅ 6 (7.6 s) | ❌ 0 (7.3 s) |
| 38 | how many admissions have no discharge date yet | 6 | ✅ 6 (6.8 s) | ✅ 6 (6.2 s) | ❌ 0 (6.9 s) |
| 39 | how many admissions were there in October 2026 | 14 | ✅ 14, October 2026 (9.8 s) | ✅ 14 (11.4 s) | ✅ 14 (8.6 s) |
| 40 | how many admissions were there in November 2026 | 10 | ✅ 10 (9.4 s) | ✅ 10 (10.8 s) | ✅ 10 (8.0 s) |
| 41 | when was the first admission | 2026-10-01 | ❌ 2026-11-03 (7.3 s) | ✅ 2026-10-01 (5.0 s) | 💥 column gold_admission_coverage.coverage_type does not e (16.2 s) |
| 42 | when was the most recent admission | 2026-11-16 | ✅ 2026-11-16 (8.5 s) | ✅ 2026-11-16 (6.2 s) | ✅ A022, P021, F003, 2026-11-16, , Emergency,  (12.6 s) |
| 43 | how many admissions were there on 2026-11-16 | 3 | ✅ 3, 2026-11-16 (8.8 s) | ✅ 3 (7.2 s) | ✅ 3 (7.4 s) |
| 44 | when was P001 last admitted | 2026-11-13 | ✅ 2026-11-13 (6.7 s) | ✅ 2026-11-13 (6.7 s) | 🚫 The query uses tables outside the released gold data: g (16.1 s) |
| 45 | how many admissions were there between November 1 and November 7 2026 | 2 | ✅ 2 (11.1 s) | ✅ 2 (8.4 s) | 💥 column "admission_date" does not exist (7.7 s) |
| 46 | how many admissions had a coverage change during the stay | 2 | ✅ 2, 2 (13.9 s) | ✅ 2 (5.1 s) | ✅ 2 (6.7 s) |
| 47 | how many patients have ever changed coverage | 2 | ❌ P001, 5 (+1 more) (9.5 s) | ✅ 2 (4.7 s) | ✅ 2 (8.3 s) |
| 48 | how many coverage periods does P001 have | 3 | ✅ 3 (9.0 s) | ✅ 3 (6.2 s) | ✅ 3 (7.6 s) |
| 49 | what coverage did P004 have when admitted | Commercial | ✅ Commercial, 1 (10.4 s) | ❌ (no rows) (8.6 s) | ❌ (no rows) (8.3 s) |
| 50 | what is P001's current coverage | Medicare | ✅ P001, Medicare (5.5 s) | ✅ Medicare (4.1 s) | ✅ Medicare (+3 more) (10.2 s) |

## The SQL each model wrote

### 1. how many admissions are there in total

Counts. Right answer: **24**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 11.6 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions;
```
Result: 24

**qwen3.5:4b (revised prompt)**: ✅ correct in 11.2 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions;
```
Result: 24

**sqlcoder-chat:latest**: ✅ correct in 12.8 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions;
```
Result: 24

### 2. how many patients are there

Counts. Right answer: **18**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 3.8 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_decision_ready_admissions;
```
Result: 24

**qwen3.5:4b (revised prompt)**: ✅ correct in 5.4 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_patients;
```
Result: 18

**sqlcoder-chat:latest**: ✅ correct in 3.8 s

```sql
SELECT COUNT(DISTINCT patient_id) AS total_patients FROM gold_patients;
```
Result: 18

### 3. how many times has P004 been admitted

Counts. Right answer: **1**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.2 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P004';
```
Result: 1

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.6 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE patient_id = 'P004';
```
Result: 1

**sqlcoder-chat:latest**: ✅ correct in 17.3 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P004';
```
Result: 1

### 4. how many times has P001 been admitted

Counts. Right answer: **5**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.4 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 5

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.0 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 5

**sqlcoder-chat:latest**: ✅ correct in 17.9 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 5

### 5. how many admissions does P002 have

Counts. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.6 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P002';
```
Result: 2

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.2 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE patient_id = 'P002';
```
Result: 2

**sqlcoder-chat:latest**: ❌ wrong answer in 20.6 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P002' AND facility_id = 'F001';
```
Result: 0

### 6. how many admissions were at F002

Counts. Right answer: **9**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.2 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY facility_id;
```
Result: F002, 9

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.6 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F002';
```
Result: 9

**sqlcoder-chat:latest**: ✅ correct in 14.3 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F002';
```
Result: 9

### 7. how many admissions were at the North Public Medical Center

Counts. Right answer: **8**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.5 s

```sql
SELECT facility_name, COUNT(*) AS admission_count FROM gold_facilities f JOIN gold_decision_ready_admissions a ON f.facility_id = a.facility_id WHERE f.facility_name = 'North Public Medical Center' GROUP BY facility_name;
```
Result: North Public Medical Center, 8

**qwen3.5:4b (revised prompt)**: ✅ correct in 10.3 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions a JOIN gold_facilities f ON a.facility_id = f.facility_id WHERE f.facility_name = 'North Public Medical Center';
```
Result: 8

**sqlcoder-chat:latest**: ✅ correct in 15.3 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions WHERE facility_id = 'F001';
```
Result: 8

### 8. how many emergency admissions were there

Counts. Right answer: **7**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.3 s

```sql
SELECT COUNT(*) AS total_emergency_admissions FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency';
```
Result: 7

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.7 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency';
```
Result: 7

**sqlcoder-chat:latest**: ✅ correct in 14.7 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' ;
```
Result: 7

### 9. how many elective admissions were there at F001

Counts. Right answer: **4**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 8.6 s

```sql
SELECT facility_id, admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F001' AND admission_type = 'Elective' GROUP BY facility_id, admission_type ORDER BY count DESC;
```
Result: F001, Elective, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.3 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F001' AND admission_type = 'Elective';
```
Result: 4

**sqlcoder-chat:latest**: ✅ correct in 17.4 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Elective' AND facility_id = 'F001';
```
Result: 4

### 10. how many urgent admissions were there in F003

Counts. Right answer: **1**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.3 s

```sql
SELECT facility_id, admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND admission_type = 'Urgent' GROUP BY facility_id, admission_type;
```
Result: F003, Urgent, 1

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.2 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND admission_type = 'Urgent';
```
Result: 1

**sqlcoder-chat:latest**: ✅ correct in 18.9 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent' AND facility_id = 'F003';
```
Result: 1

### 11. how many patients have Medicaid

Patients. Right answer: **7**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.8 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE coverage_type = 'Medicaid';
```
Result: 7

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.0 s

```sql
SELECT COUNT(DISTINCT p.patient_id) FROM gold_patients p WHERE p.coverage_type = 'Medicaid';
```
Result: 7

**sqlcoder-chat:latest**: 💥 SQL error in 25.2 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_with_medicaid FROM gold_admission_coverage WHERE gold_admission_coverage.coverage_type = 'Medicaid';
```
Why: column gold_admission_coverage.coverage_type does not exist

### 12. how many patients have Commercial coverage

Patients. Right answer: **5**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.6 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE coverage_type = 'Commercial';
```
Result: 5

**qwen3.5:4b (revised prompt)**: ✅ correct in 5.7 s

```sql
SELECT COUNT(DISTINCT p.patient_id) FROM gold_patients p WHERE p.coverage_type = 'Commercial';
```
Result: 5

**sqlcoder-chat:latest**: 💥 SQL error in 25.3 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_with_commercial_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.coverage_type = 'Commercial';
```
Why: column gold_admission_coverage.coverage_type does not exist

### 13. how many male patients are there

Patients. Right answer: **9**.

**qwen3.5:4b (baseline prompt)**: 🚫 blocked in 5.8 s

```sql
SELECT COUNT(*) AS total_male_patients FROM gold_patiers WHERE sex = 'M';
```
Why: The query uses tables outside the released gold data: gold_patiers.

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.0 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_patients WHERE sex = 'M';
```
Result: 9

**sqlcoder-chat:latest**: ✅ correct in 19.2 s

```sql
SELECT COUNT(*) FROM gold_patients WHERE sex = 'M';
```
Result: 9

### 14. how many patients live in the Midwest

Patients. Right answer: **4**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.1 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE region = 'Midwest';
```
Result: 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 5.9 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_patients WHERE region = 'Midwest';
```
Result: 4

**sqlcoder-chat:latest**: ✅ correct in 21.7 s

```sql
SELECT COUNT(DISTINCT patient_id) AS number_of_patients FROM gold_patients WHERE region = 'Midwest';
```
Result: 4

### 15. which region do most Medicaid patients live in

Patients. Right answer: **Northeast**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 19.0 s

```sql
SELECT p.region, COUNT(*) AS patient_count FROM gold_patients p JOIN gold_admission_coverage a ON p.patient_id = a.patient_id WHERE a.coverage_at_admit = 'Medicaid' GROUP BY p.region ORDER BY patient_count DESC LIMIT 1;
```
Result: Northeast, 4

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 17.1 s

```sql
SELECT r.region, COUNT(DISTINCT p.patient_id) AS patient_count FROM gold_patients p JOIN gold_decision_ready_admissions a ON p.patient_id = a.patient_id WHERE p.coverage_type = 'Medicaid' GROUP BY r.region ORDER BY patient_count DESC LIMIT 1;
```
Why: missing FROM-clause entry for table "r"

**sqlcoder-chat:latest**: ✅ correct in 6.3 s

```sql
SELECT region, COUNT(*) AS number_of_patients FROM gold_patients WHERE coverage_type = 'Medicaid' GROUP BY region ORDER BY number_of_patients DESC NULLS LAST LIMIT 1;
```
Result: Northeast, 3

### 16. who is the oldest patient

Patients. Right answer: **P006**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 18.2 s

```sql
SELECT p.patient_id, p.birth_date, CAST(NULLIF(p.birth_date::date, '2024-12-31') AS INTEGER) - CAST(NULLIF(gold_patients.birth_date::date, '2024-12-31') AS INTEGER) AS age FROM gold_patients p WHERE p.patient_id IN (SELECT patient_id FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01') ORDER BY birth_date DESC LIMIT 1;
```
Why: cannot cast type date to integer

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 8.0 s

```sql
SELECT MAX(birth_date) AS oldest_birth_date, patient_id FROM gold_patients GROUP BY patient_id ORDER BY birth_date DESC NULLS LAST LIMIT 1;
```
Why: column "gold_patients.birth_date" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: 💥 SQL error in 5.4 s

```sql
SELECT MAX(birth_date) AS oldest_birth_date, MIN(admission_id) AS earliest_admission_id FROM gold_patients;
```
Why: column "admission_id" does not exist

### 17. how many patients were born before 1960

Patients. Right answer: **4**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.5 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE birth_date < '1960-01-01';
```
Result: 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 8.0 s

```sql
SELECT COUNT(*) FROM gold_patients WHERE birth_date < '1960-01-01';
```
Result: 4

**sqlcoder-chat:latest**: ✅ correct in 5.5 s

```sql
SELECT COUNT(*) FROM gold_patients WHERE CAST(birth_date AS DATE) < '1960-01-01';
```
Result: 4

### 18. what is the most common admission type

Most common. Right answer: **Elective**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 11.5 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Urgent, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.8 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY COUNT(*) DESC LIMIT 1;
```
Result: Elective, 10

**sqlcoder-chat:latest**: ✅ correct in 5.7 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Elective, 10

### 19. which facility had the most admissions

Most common. Right answer: **F002 or Central Public Medical Center**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.0 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY facility_id ORDER BY admission_count DESC LIMIT 1;
```
Result: F002, 9

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.6 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY facility_id ORDER BY COUNT(*) DESC LIMIT 1;
```
Result: F002, 9

**sqlcoder-chat:latest**: ✅ correct in 9.0 s

```sql
SELECT gold_facilities.facility_id, COUNT(gold_decision_ready_admissions.admission_id) AS number_of_admissions FROM gold_decision_ready_admissions JOIN gold_facilities ON gold_decision_ready_admissions.facility_id = gold_facilities.facility_id GROUP BY gold_facilities.facility_id ORDER BY number_of_admissions DESC NULLS LAST LIMIT 1;
```
Result: F002, 9

### 20. which facility had the fewest admissions

Most common. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 12.1 s

```sql
SELECT g_facilities.facility_name, COUNT(g_decision_ready_admissions.admission_id) AS admission_count FROM gold_decision_ready_admissions g_decision_ready_admissions JOIN gold_facilities g_facilities ON g_decision_ready_admissions.facility_id = g_facilities.facility_id GROUP BY g_facilities.facility_id, g_facilities.facility_name ORDER BY admission_count ASC;
```
Result: South Public Medical Center, 7 / North Public Medical Center, 8 / Central Public Medical Center, 9

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.0 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY facility_id ORDER BY admission_count ASC LIMIT 1;
```
Result: F003, 7

**sqlcoder-chat:latest**: ✅ correct in 8.8 s

```sql
SELECT gold_facilities.facility_id, COUNT(gold_decision_ready_admissions.admission_id) AS num_admissions FROM gold_decision_ready_admissions JOIN gold_facilities ON gold_decision_ready_admissions.facility_id = gold_facilities.facility_id GROUP BY gold_facilities.facility_id ORDER BY num_admissions ASC NULLS LAST LIMIT 1;
```
Result: F003, 7

### 21. which patient has been admitted the most

Most common. Right answer: **P001**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.4 s

```sql
SELECT patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY patient_id ORDER BY admission_count DESC LIMIT 1;
```
Result: P001, 5

**qwen3.5:4b (revised prompt)**: ✅ correct in 8.1 s

```sql
SELECT patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY patient_id ORDER BY COUNT(*) DESC NULLS LAST LIMIT 1;
```
Result: P001, 5

**sqlcoder-chat:latest**: ✅ correct in 9.1 s

```sql
SELECT gold_patients.patient_id, COUNT(gold_decision_ready_admissions.admission_id) AS number_of_admissions FROM gold_decision_ready_admissions JOIN gold_patients ON gold_decision_ready_admissions.patient_id = gold_patients.patient_id GROUP BY gold_patients.patient_id ORDER BY number_of_admissions DESC NULLS LAST LIMIT 1;
```
Result: P001, 5

### 22. what is the most common coverage type

Most common. Right answer: **Medicaid or Commercial**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 6.4 s

```sql
SELECT coverage_type, COUNT(*) AS count FROM gold_scd2_coverage_history WHERE current_flag = 1 GROUP BY coverage_type ORDER BY count DESC LIMIT 1;
```
Why: operator does not exist: character varying = integer

**qwen3.5:4b (revised prompt)**: 🚫 blocked in 18.5 s

```sql
SELECT (SELECT coverage_type FROM gold_scd2_coverage_history WHERE current_flag = '1' GROUP BY coverage_type ORDER BY COUNT(*) DESC LIMIT 1) AS most_common_coverage, (SELECT COUNT(*) FROM gold_scd2_coverage_history WHERE current_flag = '1') AS count_current; SELECT (SELECT coverage_type FROM gold_patients GROUP BY coverage_type ORDER BY COUNT(*) DESC LIMIT 1) AS most_common_patient_coverage, (SELECT COUNT(*) FROM gold_patients) AS count_patients;
```
Why: Only one statement is allowed.

**sqlcoder-chat:latest**: 💥 SQL error in 5.3 s

```sql
SELECT coverage_type, COUNT(*) AS frequency FROM gold_admission_coverage GROUP BY coverage_type ORDER BY frequency DESC LIMIT 1;
```
Why: column "coverage_type" does not exist

### 23. what was the most common coverage at admission

Most common. Right answer: **Commercial**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 7.1 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage GROUP BY coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Result: Commercial, 10

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.1 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage GROUP BY coverage_at_admit ORDER BY COUNT(*) DESC LIMIT 1;
```
Result: Commercial, 10

**sqlcoder-chat:latest**: 💥 SQL error in 5.4 s

```sql
SELECT coverage_at_admission FROM gold_admission_coverage GROUP BY coverage_at_admission ORDER BY COUNT(*) DESC LIMIT 1;
```
Why: column "coverage_at_admission" does not exist

### 24. what is the most common admission type in F001

Most common. Right answer: **Elective**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 7.0 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Elective, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.2 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Elective, 4

**sqlcoder-chat:latest**: ✅ correct in 6.0 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Elective, 4

### 25. what is the most common admission type at F003

Most common. Right answer: **Emergency**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 7.1 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Emergency, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.1 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Emergency, 4

**sqlcoder-chat:latest**: ✅ correct in 6.0 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions WHERE facility_id = 'F003' GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Emergency, 4

### 26. what was the most common coverage at admit in F002

Most common. Right answer: **Commercial**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 8.3 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage WHERE facility_id = 'F002' GROUP BY coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Result: Commercial, 4

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.9 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage WHERE facility_id = 'F002' GROUP BY coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Result: Commercial, 4

**sqlcoder-chat:latest**: ✅ correct in 8.2 s

```sql
SELECT gold_admission_coverage.coverage_at_admit FROM gold_admission_coverage WHERE gold_admission_coverage.facility_id = 'F002' GROUP BY gold_admission_coverage.coverage_at_admit ORDER BY COUNT(gold_admission_coverage.coverage_at_admit) DESC LIMIT 1;
```
Result: Commercial

### 27. whats the most common admission and cov type in F001

Most common. Right answer: **Elective, Medicaid**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 11.5 s

```sql
SELECT COUNT(*) AS count, admission_type AS "most common admission", coverage_at_admit AS "most common cov type" FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type, coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Why: column "coverage_at_admit" does not exist

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 17.6 s

```sql
SELECT COUNT(DISTINCT g1.admission_id) AS count, g1.admission_type, g1.coverage_at_admit FROM gold_decision_ready_admissions g1 JOIN gold_admission_coverage g2 ON g1.admission_id = g2.admission_id WHERE g1.facility_id = 'F001' GROUP BY g1.admission_type, g1.coverage_at_admit ORDER BY COUNT(DISTINCT g1.admission_id) DESC LIMIT 1;
```
Why: column g1.coverage_at_admit does not exist

**sqlcoder-chat:latest**: 💥 SQL error in 10.6 s

```sql
SELECT gold_decision_ready_admissions.admission_type, gold_admission_coverage.coverage_type FROM gold_decision_ready_admissions JOIN gold_admission_coverage ON gold_decision_ready_admissions.admission_id = gold_admission_coverage.admission_id WHERE gold_decision_ready_admissions.facility_id = 'F001' GROUP BY gold_decision_ready_admissions.admission_type, gold_admission_coverage.coverage_type ORDER BY COUNT(*) DESC LIMIT 1;
```
Why: column gold_admission_coverage.coverage_type does not exist

### 28. what is the average length of stay

Length of stay. Right answer: **4.7**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 8.9 s

```sql
SELECT CAST(NULLIF(length_of_stay, '') AS INTEGER) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND discharge_date IS NOT NULL GROUP BY 1 ORDER BY 1 DESC LIMIT 1;
```
Result: None

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.6 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions;
```
Result: 4.7

**sqlcoder-chat:latest**: 💥 SQL error in 6.1 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay IS NOT NULL;
```
Why: invalid input syntax for type integer: ""

### 29. what is the longest hospital stay in days

Length of stay. Right answer: **24**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.3 s

```sql
SELECT MAX(CAST(NULLIF(length_of_stay, '') AS INTEGER)) AS longest_stay_days FROM gold_decision_ready_admissions;
```
Result: 24

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 16.9 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) DESC NULLS LAST LIMIT 1;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: ❓ no SQL in reply in 4.2 s

```sql
-- no SQL
```
Why: The reply had no SQL in it.

### 30. which admission had the longest stay

Length of stay. Right answer: **A006**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.8 s

```sql
SELECT admission_id, length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS INTEGER) DESC LIMIT 1;
```
Result: A006, 24

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.5 s

```sql
SELECT admission_id, length_of_stay FROM gold_decision_ready_admissions ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) DESC NULLS LAST LIMIT 1;
```
Result: A006, 24

**sqlcoder-chat:latest**: 💥 SQL error in 7.5 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions ORDER BY CAST(gold_decision_ready_admissions.length_of_stay AS INTEGER) DESC NULLS LAST LIMIT 1;
```
Why: invalid input syntax for type integer: ""

### 31. which patient had the longest stay

Length of stay. Right answer: **P004**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 7.7 s

```sql
SELECT patient_id, length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS INTEGER) DESC LIMIT 1;
```
Result: P004, 24

**qwen3.5:4b (revised prompt)**: 💥 SQL error in 13.9 s

```sql
SELECT patient_id, MAX(admit_date) AS first_admission, CAST(NULLIF(length_of_stay, '') AS NUMERIC) AS longest_stay FROM gold_decision_ready_admissions WHERE discharge_date = '' GROUP BY patient_id ORDER BY CAST(NULLIF(length_of_stay, '') AS NUMERIC) DESC NULLS LAST LIMIT 1;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: ❌ wrong answer in 7.9 s

```sql
SELECT gold_decision_ready_admissions.patient_id, MAX(gold_decision_ready_admissions.length_of_stay) AS max_length_of_stay FROM gold_decision_ready_admissions GROUP BY gold_decision_ready_admissions.patient_id ORDER BY max_length_of_stay DESC LIMIT 1;
```
Result: P013, 6

### 32. what is the average length of stay for emergency admissions

Length of stay. Right answer: **6.4**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 10.5 s

```sql
SELECT CAST(NULLIF(length_of_stay, '') AS INTEGER) / COUNT(*)::DOUBLE AS avg_length_of_stay, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' AND discharge_date != '' GROUP BY 1 ORDER BY 1 DESC LIMIT 1
```
Why: type "double" does not exist

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.1 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency';
```
Result: 6.4

**sqlcoder-chat:latest**: 💥 SQL error in 6.3 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' ;
```
Why: invalid input syntax for type integer: ""

### 33. which admission type has the longest average stay

Length of stay. Right answer: **Emergency**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 6.8 s

```sql
SELECT admission_type, CAST(NULLIF(length_of_stay, '') AS INTEGER) as avg_length_of_stay FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY avg_length_of_stay DESC LIMIT 1;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**qwen3.5:4b (revised prompt)**: ✅ correct in 10.7 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) AS avg_length_of_stay, admission_type FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)) DESC NULLS LAST LIMIT 1;
```
Result: 6.4, Emergency

**sqlcoder-chat:latest**: 💥 SQL error in 6.8 s

```sql
SELECT admission_type, AVG(length_of_stay) AS average_length_of_stay FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY average_length_of_stay DESC LIMIT 1;
```
Why: function avg(character varying) does not exist

### 34. what is the average length of stay at F002

Length of stay. Right answer: **3.1**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 9.3 s

```sql
SELECT facility_id, CAST(NULLIF(length_of_stay, '') AS INTEGER) * 1.0 / COUNT(*) AS avg_length_of_stay FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY facility_id;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**qwen3.5:4b (revised prompt)**: ✅ correct in 9.2 s

```sql
SELECT ROUND(AVG(CAST(NULLIF(length_of_stay, '') AS NUMERIC)), 1) FROM gold_decision_ready_admissions WHERE facility_id = 'F002';
```
Result: 3.1

**sqlcoder-chat:latest**: 💥 SQL error in 8.5 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE facility_id = 'F002' AND admission_id IN (SELECT admission_id FROM gold_admission_coverage WHERE coverage_at_admit = 'Medicare' AND coverage_at_discharge = 'Medicare') ;
```
Why: invalid input syntax for type integer: ""

### 35. how many admissions lasted more than 5 days

Length of stay. Right answer: **4**.

**qwen3.5:4b (baseline prompt)**: 💥 SQL error in 10.5 s

```sql
SELECT COUNT(*) AS admission_count, CAST(NULLIF(length_of_stay, '') AS INTEGER) AS length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' AND CAST(NULLIF(length_of_stay, '') AS INTEGER) > 5;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.8 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(NULLIF(length_of_stay, '') AS NUMERIC) > 5;
```
Result: 4

**sqlcoder-chat:latest**: 💥 SQL error in 6.6 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(length_of_stay AS INTEGER) > 5;
```
Why: invalid input syntax for type integer: ""

### 36. how many stays were 0 days long

Length of stay. Right answer: **7**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 8.0 s

```sql
SELECT COUNT(*) AS stay_count FROM gold_decision_ready_admissions WHERE CAST(NULLIF(length_of_stay, '') AS INTEGER) = 0;
```
Result: 7

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.0 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE length_of_stay = '0';
```
Result: 7

**sqlcoder-chat:latest**: 💥 SQL error in 6.3 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(length_of_stay AS INTEGER) = 0;
```
Why: invalid input syntax for type integer: ""

### 37. how many patients are still in hospital

Length of stay. Right answer: **6**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 5.3 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.6 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_decision_ready_admissions WHERE discharge_date = '';
```
Result: 6

**sqlcoder-chat:latest**: ❌ wrong answer in 7.3 s

```sql
SELECT COUNT(admission_id) AS number_of_patients_still_in_hospital FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

### 38. how many admissions have no discharge date yet

Length of stay. Right answer: **6**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.8 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE discharge_date = '' OR discharge_date IS NULL;
```
Result: 6

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.2 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE discharge_date = '';
```
Result: 6

**sqlcoder-chat:latest**: ❌ wrong answer in 6.9 s

```sql
SELECT COUNT(admission_id) AS num_admissions_without_discharge_date FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

### 39. how many admissions were there in October 2026

Dates. Right answer: **14**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.8 s

```sql
SELECT COUNT(*) AS total_admissions, 'October 2026' AS period FROM gold_decision_ready_admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'
```
Result: 14, October 2026

**qwen3.5:4b (revised prompt)**: ✅ correct in 11.4 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'
```
Result: 14

**sqlcoder-chat:latest**: ✅ correct in 8.6 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions WHERE CAST(admit_date AS DATE) BETWEEN '2026-10-01' AND '2026-10-31';
```
Result: 14

### 40. how many admissions were there in November 2026

Dates. Right answer: **10**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.4 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-12-01';
```
Result: 10

**qwen3.5:4b (revised prompt)**: ✅ correct in 10.8 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-12-01';
```
Result: 10

**sqlcoder-chat:latest**: ✅ correct in 8.0 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE CAST(admit_date AS DATE) BETWEEN '2026-11-01' AND '2026-11-30';
```
Result: 10

### 41. when was the first admission

Dates. Right answer: **2026-10-01**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 7.3 s

```sql
SELECT MIN(admit_date) AS first_admission_date FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01';
```
Result: 2026-11-03

**qwen3.5:4b (revised prompt)**: ✅ correct in 5.0 s

```sql
SELECT MIN(admit_date) AS first_admission_date FROM gold_decision_ready_admissions;
```
Result: 2026-10-01

**sqlcoder-chat:latest**: 💥 SQL error in 16.2 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.patient_id, gold_decision_ready_admissions.facility_id, gold_decision_ready_admissions.admit_date, gold_decision_ready_admissions.discharge_date, gold_decision_ready_admissions.admission_type, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions WHERE gold_decision_ready_admissions.admission_id IN (SELECT gold_admission_coverage.admission_id FROM gold_admission_coverage GROUP BY gold_admission_coverage.admission_id HAVING COUNT(DISTINCT gold_admission_coverage.coverage_type) >= 2) ORDER BY gold_decision_ready_admissions.admission_id NULLS LAST;
```
Why: column gold_admission_coverage.coverage_type does not exist

### 42. when was the most recent admission

Dates. Right answer: **2026-11-16**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 8.5 s

```sql
SELECT MAX(admit_date) AS most_recent_admission FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01';
```
Result: 2026-11-16

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.2 s

```sql
SELECT MAX(admit_date) AS most_recent_admission FROM gold_decision_ready_admissions;
```
Result: 2026-11-16

**sqlcoder-chat:latest**: ✅ correct in 12.6 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.patient_id, gold_decision_ready_admissions.facility_id, gold_decision_ready_admissions.admit_date, gold_decision_ready_admissions.discharge_date, gold_decision_ready_admissions.admission_type, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions ORDER BY gold_decision_ready_admissions.admit_date DESC LIMIT 1;
```
Result: A022, P021, F003, 2026-11-16, , Emergency, 

### 43. how many admissions were there on 2026-11-16

Dates. Right answer: **3**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 8.8 s

```sql
SELECT COUNT(*) AS admission_count, '2026-11-16' AS date FROM gold_decision_ready_admissions WHERE admit_date = '2026-11-16';
```
Result: 3, 2026-11-16

**qwen3.5:4b (revised prompt)**: ✅ correct in 7.2 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admit_date = '2026-11-16';
```
Result: 3

**sqlcoder-chat:latest**: ✅ correct in 7.4 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE admit_date = '2026-11-16';
```
Result: 3

### 44. when was P001 last admitted

Dates. Right answer: **2026-11-13**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 6.7 s

```sql
SELECT MAX(admit_date) AS last_admission_date FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 2026-11-13

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.7 s

```sql
SELECT MAX(admit_date) AS last_admission_date FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 2026-11-13

**sqlcoder-chat:latest**: 🚫 blocked in 16.1 s

```sql
SELECT gdr.admission_date, gdr.coverage_at_admission, gdc.coverage_at_discharge FROM gold_decision_ready_admissions gdr JOIN gold_admission_coverage gac ON gdr.admission_id = gac.admission_id JOIN gold_coverage_history gch ON gac.patient_id = gch.patient_id AND gac.coverage_type = gch.coverage_type AND gac.effective_from <= gdr.admission_date AND (gac.effective_to >= gdr.admission_date OR gac.effective_to IS NULL) WHERE gdr.patient_id = 'P001' ORDER BY gdr.admission_date NULLS LAST;
```
Why: The query uses tables outside the released gold data: gold_coverage_history.

### 45. how many admissions were there between November 1 and November 7 2026

Dates. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 11.1 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-11-08';
```
Result: 2

**qwen3.5:4b (revised prompt)**: ✅ correct in 8.4 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-11-08'
```
Result: 2

**sqlcoder-chat:latest**: 💥 SQL error in 7.7 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE admission_date BETWEEN '2026-11-01' AND '2026-11-07';
```
Why: column "admission_date" does not exist

### 46. how many admissions had a coverage change during the stay

Coverage changes. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 13.9 s

```sql
SELECT COUNT(*) AS total_admissions, SUM(CASE WHEN changed_during_stay = 'yes' THEN 1 ELSE 0 END) AS count_with_change FROM gold_decision_ready_admissions a JOIN gold_admission_coverage c ON a.admission_id = c.admission_id WHERE a.length_of_stay != '' AND c.changed_during_stay = 'yes';
```
Result: 2, 2

**qwen3.5:4b (revised prompt)**: ✅ correct in 5.1 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes';
```
Result: 2

**sqlcoder-chat:latest**: ✅ correct in 6.7 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes'
```
Result: 2

### 47. how many patients have ever changed coverage

Coverage changes. Right answer: **2**.

**qwen3.5:4b (baseline prompt)**: ❌ wrong answer in 9.5 s

```sql
SELECT patient_id, COUNT(*) AS change_count FROM gold_admission_coverage WHERE patient_changed_coverage = 'yes' GROUP BY patient_id ORDER BY change_count DESC;
```
Result: P001, 5 / P004, 1

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.7 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM gold_admission_coverage WHERE patient_changed_coverage = 'yes';
```
Result: 2

**sqlcoder-chat:latest**: ✅ correct in 8.3 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_who_changed_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.patient_changed_coverage = 'yes';
```
Result: 2

### 48. how many coverage periods does P001 have

Coverage changes. Right answer: **3**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 9.0 s

```sql
SELECT COUNT(*) AS coverage_period_count FROM gold_scd2_coverage_history WHERE patient_id = 'P001';
```
Result: 3

**qwen3.5:4b (revised prompt)**: ✅ correct in 6.2 s

```sql
SELECT COUNT(*) FROM gold_scd2_coverage_history WHERE patient_id = 'P001';
```
Result: 3

**sqlcoder-chat:latest**: ✅ correct in 7.6 s

```sql
SELECT COUNT(*) AS number_of_coverage_periods FROM gold_scd2_coverage_history WHERE patient_id = 'P001';
```
Result: 3

### 49. what coverage did P004 have when admitted

Coverage changes. Right answer: **Commercial**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 10.4 s

```sql
SELECT gac.coverage_at_admit, COUNT(*) AS cnt FROM gold_decision_ready_admissions d JOIN gold_admission_coverage gac ON d.admission_id = gac.admission_id WHERE d.patient_id = 'P004' GROUP BY gac.coverage_at_admit ORDER BY cnt DESC;
```
Result: Commercial, 1

**qwen3.5:4b (revised prompt)**: ❌ wrong answer in 8.6 s

```sql
SELECT coverage_at_admit FROM gold_admission_coverage WHERE admission_id = 'A001' AND patient_id = 'P004';
```
Result: (no rows)

**sqlcoder-chat:latest**: ❌ wrong answer in 8.3 s

```sql
SELECT gold_admission_coverage.coverage_at_admit FROM gold_admission_coverage WHERE gold_admission_coverage.patient_id = 'P004' AND gold_admission_coverage.admit_date = '2020-01-01' ;
```
Result: (no rows)

### 50. what is P001's current coverage

Coverage changes. Right answer: **Medicare**.

**qwen3.5:4b (baseline prompt)**: ✅ correct in 5.5 s

```sql
SELECT p.patient_id, p.coverage_type FROM gold_patients p WHERE p.patient_id = 'P001';
```
Result: P001, Medicare

**qwen3.5:4b (revised prompt)**: ✅ correct in 4.1 s

```sql
SELECT p.coverage_type FROM gold_patients p WHERE p.patient_id = 'P001';
```
Result: Medicare

**sqlcoder-chat:latest**: ✅ correct in 10.2 s

```sql
SELECT gold_admission_coverage.current_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.patient_id = 'P001' AND gold_admission_coverage.changed_during_stay = 'no' ORDER BY gold_admission_coverage.admission_id NULLS LAST;
```
Result: Medicare / Medicare / Medicare (+1 more)

