# Ask the data: model comparison

50 questions from `2_PROJECT/tests/ask_questions.json`, run on 2026-12-06 21:52 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

> **Correction after this run:** three sqlcoder replies (questions 28, 35 and 50) ended with a stray `[QUESTION]`
> marker that brain.py didn't remove, so they were blocked as "more than one statement". That is fixed. Run again
> with the fix: question 50 is ✅ correct, and questions 28 and 35 are 💥 SQL errors (empty length_of_stay values).
> **Corrected sqlcoder score: 28 / 50** (5 wrong, 15 SQL errors, 1 blocked, 1 no SQL). qwen3.5's results don't change.

## Result

**qwen3.5:4b** got more right: **37 of 50**. **qwen3.5:4b** was faster (median 7.4 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b | **37 / 50** (74%) | 6 | 6 | 1 | 0 | 7.4 s | 8.1 s | 18.1 s | 6.7 min |
| sqlcoder-chat:latest | **27 / 50** (54%) | 5 | 13 | 4 | 1 | 16.0 s | 17.0 s | 33.0 s | 14.2 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the gold tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## Where they agree

| Both right | Only qwen3.5:4b right | Only sqlcoder-chat:latest right | Both wrong |
|---|---|---|---|
| 23 | 14 | 4 | 9 |

## By kind of question

| Kind | Questions | qwen3.5:4b | sqlcoder-chat:latest |
|---|---|---|---|
| Counts | 10 | 9 / 10 | 9 / 10 |
| Patients | 7 | 5 / 7 | 4 / 7 |
| Most common | 10 | 8 / 10 | 7 / 10 |
| Length of stay | 11 | 5 / 11 | 0 / 11 |
| Dates | 7 | 6 / 7 | 4 / 7 |
| Coverage changes | 5 | 4 / 5 | 3 / 5 |

## Question by question

| # | Question | Right answer | qwen3.5:4b | sqlcoder-chat:latest |
|---|---|---|---|---|
| 1 | how many admissions are there in total | 24 | ✅ 24 (3.7 s) | ✅ 24 (18.0 s) |
| 2 | how many patients are there | 18 | ❌ 24 (3.5 s) | ✅ 18 (4.5 s) |
| 3 | how many times has P004 been admitted | 1 | ✅ 1 (4.4 s) | ✅ 1 (17.3 s) |
| 4 | how many times has P001 been admitted | 5 | ✅ 5 (5.3 s) | ✅ 5 (13.6 s) |
| 5 | how many admissions does P002 have | 2 | ✅ 2 (4.7 s) | ❌ 0 (14.6 s) |
| 6 | how many admissions were at F002 | 9 | ✅ F002, 9 (5.1 s) | ✅ 9 (12.1 s) |
| 7 | how many admissions were at the North Public Medical Center | 8 | ✅ North Public Medical Center, 8 (9.4 s) | ✅ 8 (12.5 s) |
| 8 | how many emergency admissions were there | 7 | ✅ 7 (5.4 s) | ✅ 7 (13.3 s) |
| 9 | how many elective admissions were there at F001 | 4 | ✅ F001, Elective, 4 (8.4 s) | ✅ 4 (13.5 s) |
| 10 | how many urgent admissions were there in F003 | 1 | ✅ F003, Urgent, 1 (8.2 s) | ✅ 1 (19.6 s) |
| 11 | how many patients have Medicaid | 7 | ✅ 7 (5.0 s) | 💥 column gold_admission_coverage.coverage_type does not e (23.9 s) |
| 12 | how many patients have Commercial coverage | 5 | ✅ 5 (5.2 s) | 💥 column gold_admission_coverage.coverage_type does not e (17.5 s) |
| 13 | how many male patients are there | 9 | 🚫 The query uses tables outside the released gold data: g (6.1 s) | ✅ 9 (12.9 s) |
| 14 | how many patients live in the Midwest | 4 | ✅ 4 (6.4 s) | ✅ 4 (12.4 s) |
| 15 | which region do most Medicaid patients live in | Northeast | ✅ Northeast, 4 (16.8 s) | ✅ Northeast, 3 (15.4 s) |
| 16 | who is the oldest patient | P006 | 💥 cannot cast type date to integer (18.1 s) | 💥 column "admission_id" does not exist (17.8 s) |
| 17 | how many patients were born before 1960 | 4 | ✅ 4 (9.0 s) | ✅ 4 (17.7 s) |
| 18 | what is the most common admission type | Elective | ❌ Urgent, 4 (10.6 s) | ✅ Elective, 10 (17.9 s) |
| 19 | which facility had the most admissions | F002 or Central Public Medical Center | ✅ F002, 9 (7.4 s) | ✅ F002, 9 (22.0 s) |
| 20 | which facility had the fewest admissions | F003 or South Public Medical Center | ✅ South Public Medical Center, 7 (11.8 s) | ✅ F003, 7 (25.8 s) |
| 21 | which patient has been admitted the most | P001 | ✅ P001, 5 (4.7 s) | ✅ P001, 5 (25.2 s) |
| 22 | what is the most common coverage type | Medicaid or Commercial | ✅ Medicaid, 7 (11.6 s) | 💥 column "coverage_type" does not exist (13.9 s) |
| 23 | what was the most common coverage at admission | Commercial | ✅ Commercial, 10 (5.4 s) | 💥 column "coverage_at_admission" does not exist (15.0 s) |
| 24 | what is the most common admission type in F001 | Elective | ✅ Elective, 4 (5.5 s) | ✅ Elective, 4 (13.5 s) |
| 25 | what is the most common admission type at F003 | Emergency | ✅ Emergency, 4 (5.6 s) | ✅ Emergency, 4 (15.1 s) |
| 26 | what was the most common coverage at admit in F002 | Commercial | ✅ Commercial, 4 (6.6 s) | ✅ Commercial (21.4 s) |
| 27 | whats the most common admission and cov type in F001 | Elective, Medicaid | 💥 column "coverage_at_admit" does not exist (13.6 s) | 💥 column gold_admission_coverage.coverage_type does not e (26.4 s) |
| 28 | what is the average length of stay | 4.7 | ❌ None (7.6 s) | 🚫 Only one statement is allowed. (16.6 s) |
| 29 | what is the longest hospital stay in days | 24 | ✅ 24 (4.5 s) | ❓ The reply had no SQL in it. (10.5 s) |
| 30 | which admission had the longest stay | A006 | ✅ A006, 24 (6.6 s) | 💥 invalid input syntax for type integer: "" (18.1 s) |
| 31 | which patient had the longest stay | P004 | ✅ P004, 24 (7.3 s) | ❌ P013, 6 (18.6 s) |
| 32 | what is the average length of stay for emergency admissions | 6.4 | 💥 type "double" does not exist (7.7 s) | 💥 invalid input syntax for type integer: "" (15.4 s) |
| 33 | which admission type has the longest average stay | Emergency | 💥 column "gold_decision_ready_admissions.length_of_stay"  (5.8 s) | 💥 function avg(character varying) does not exist (15.3 s) |
| 34 | what is the average length of stay at F002 | 3.1 | 💥 column "gold_decision_ready_admissions.length_of_stay"  (7.4 s) | 💥 invalid input syntax for type integer: "" (18.2 s) |
| 35 | how many admissions lasted more than 5 days | 4 | 💥 column "gold_decision_ready_admissions.length_of_stay"  (7.9 s) | 🚫 Only one statement is allowed. (13.5 s) |
| 36 | how many stays were 0 days long | 7 | ✅ 7 (6.7 s) | 💥 invalid input syntax for type integer: "" (13.1 s) |
| 37 | how many patients are still in hospital | 6 | ❌ 0 (4.4 s) | ❌ 0 (17.7 s) |
| 38 | how many admissions have no discharge date yet | 6 | ✅ 6 (6.0 s) | ❌ 0 (13.6 s) |
| 39 | how many admissions were there in October 2026 | 14 | ✅ 14, October 2026 (12.3 s) | ✅ 14 (16.7 s) |
| 40 | how many admissions were there in November 2026 | 10 | ✅ 10 (10.4 s) | ✅ 10 (15.8 s) |
| 41 | when was the first admission | 2026-10-01 | ❌ 2026-11-03 (9.7 s) | 💥 column gold_admission_coverage.coverage_type does not e (33.0 s) |
| 42 | when was the most recent admission | 2026-11-16 | ✅ 2026-11-16 (10.4 s) | ✅ A022, P021, F003, 2026-11-16, , Emergency,  (24.6 s) |
| 43 | how many admissions were there on 2026-11-16 | 3 | ✅ 3, 2026-11-16 (10.6 s) | ✅ 3 (14.4 s) |
| 44 | when was P001 last admitted | 2026-11-13 | ✅ 2026-11-13 (8.3 s) | 🚫 The query uses tables outside the released gold data: g (27.4 s) |
| 45 | how many admissions were there between November 1 and November 7 2026 | 2 | ✅ 2 (12.4 s) | 💥 column "admission_date" does not exist (16.0 s) |
| 46 | how many admissions had a coverage change during the stay | 2 | ✅ 2, 2 (14.4 s) | ✅ 2 (11.2 s) |
| 47 | how many patients have ever changed coverage | 2 | ❌ P001, 5 (+1 more) (9.1 s) | ✅ 2 (16.0 s) |
| 48 | how many coverage periods does P001 have | 3 | ✅ 3 (7.3 s) | ✅ 3 (12.6 s) |
| 49 | what coverage did P004 have when admitted | Commercial | ✅ Commercial, 1 (11.7 s) | ❌ (no rows) (17.4 s) |
| 50 | what is P001's current coverage | Medicare | ✅ P001, Medicare (7.9 s) | 🚫 Only one statement is allowed. (20.6 s) |

## The SQL each model wrote

### 1. how many admissions are there in total

Counts. Right answer: **24**.

**qwen3.5:4b**: ✅ correct in 3.7 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions;
```
Result: 24

**sqlcoder-chat:latest**: ✅ correct in 18.0 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions;
```
Result: 24

### 2. how many patients are there

Counts. Right answer: **18**.

**qwen3.5:4b**: ❌ wrong answer in 3.5 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_decision_ready_admissions;
```
Result: 24

**sqlcoder-chat:latest**: ✅ correct in 4.5 s

```sql
SELECT COUNT(DISTINCT patient_id) AS total_patients FROM gold_patients;
```
Result: 18

### 3. how many times has P004 been admitted

Counts. Right answer: **1**.

**qwen3.5:4b**: ✅ correct in 4.4 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P004';
```
Result: 1

**sqlcoder-chat:latest**: ✅ correct in 17.3 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P004';
```
Result: 1

### 4. how many times has P001 been admitted

Counts. Right answer: **5**.

**qwen3.5:4b**: ✅ correct in 5.3 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 5

**sqlcoder-chat:latest**: ✅ correct in 13.6 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 5

### 5. how many admissions does P002 have

Counts. Right answer: **2**.

**qwen3.5:4b**: ✅ correct in 4.7 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE patient_id = 'P002';
```
Result: 2

**sqlcoder-chat:latest**: ❌ wrong answer in 14.6 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE patient_id = 'P002' AND facility_id = 'F001';
```
Result: 0

### 6. how many admissions were at F002

Counts. Right answer: **9**.

**qwen3.5:4b**: ✅ correct in 5.1 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY facility_id;
```
Result: F002, 9

**sqlcoder-chat:latest**: ✅ correct in 12.1 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE facility_id = 'F002';
```
Result: 9

### 7. how many admissions were at the North Public Medical Center

Counts. Right answer: **8**.

**qwen3.5:4b**: ✅ correct in 9.4 s

```sql
SELECT facility_name, COUNT(*) AS admission_count FROM gold_facilities f JOIN gold_decision_ready_admissions a ON f.facility_id = a.facility_id WHERE f.facility_name = 'North Public Medical Center' GROUP BY facility_name;
```
Result: North Public Medical Center, 8

**sqlcoder-chat:latest**: ✅ correct in 12.5 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions WHERE facility_id = 'F001';
```
Result: 8

### 8. how many emergency admissions were there

Counts. Right answer: **7**.

**qwen3.5:4b**: ✅ correct in 5.4 s

```sql
SELECT COUNT(*) AS total_emergency_admissions FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency';
```
Result: 7

**sqlcoder-chat:latest**: ✅ correct in 13.3 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' ;
```
Result: 7

### 9. how many elective admissions were there at F001

Counts. Right answer: **4**.

**qwen3.5:4b**: ✅ correct in 8.4 s

```sql
SELECT facility_id, admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F001' AND admission_type = 'Elective' GROUP BY facility_id, admission_type ORDER BY count DESC;
```
Result: F001, Elective, 4

**sqlcoder-chat:latest**: ✅ correct in 13.5 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Elective' AND facility_id = 'F001';
```
Result: 4

### 10. how many urgent admissions were there in F003

Counts. Right answer: **1**.

**qwen3.5:4b**: ✅ correct in 8.2 s

```sql
SELECT facility_id, admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' AND admission_type = 'Urgent' GROUP BY facility_id, admission_type;
```
Result: F003, Urgent, 1

**sqlcoder-chat:latest**: ✅ correct in 19.6 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE admission_type = 'Urgent' AND facility_id = 'F003';
```
Result: 1

### 11. how many patients have Medicaid

Patients. Right answer: **7**.

**qwen3.5:4b**: ✅ correct in 5.0 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE coverage_type = 'Medicaid';
```
Result: 7

**sqlcoder-chat:latest**: 💥 SQL error in 23.9 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_with_medicaid FROM gold_admission_coverage WHERE gold_admission_coverage.coverage_type = 'Medicaid';
```
Why: column gold_admission_coverage.coverage_type does not exist

### 12. how many patients have Commercial coverage

Patients. Right answer: **5**.

**qwen3.5:4b**: ✅ correct in 5.2 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE coverage_type = 'Commercial';
```
Result: 5

**sqlcoder-chat:latest**: 💥 SQL error in 17.5 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_with_commercial_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.coverage_type = 'Commercial';
```
Why: column gold_admission_coverage.coverage_type does not exist

### 13. how many male patients are there

Patients. Right answer: **9**.

**qwen3.5:4b**: 🚫 blocked in 6.1 s

```sql
SELECT COUNT(*) AS total_male_patients FROM gold_patiers WHERE sex = 'M';
```
Why: The query uses tables outside the released gold data: gold_patiers.

**sqlcoder-chat:latest**: ✅ correct in 12.9 s

```sql
SELECT COUNT(*) FROM gold_patients WHERE sex = 'M';
```
Result: 9

### 14. how many patients live in the Midwest

Patients. Right answer: **4**.

**qwen3.5:4b**: ✅ correct in 6.4 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE region = 'Midwest';
```
Result: 4

**sqlcoder-chat:latest**: ✅ correct in 12.4 s

```sql
SELECT COUNT(DISTINCT patient_id) AS number_of_patients FROM gold_patients WHERE region = 'Midwest';
```
Result: 4

### 15. which region do most Medicaid patients live in

Patients. Right answer: **Northeast**.

**qwen3.5:4b**: ✅ correct in 16.8 s

```sql
SELECT p.region, COUNT(*) AS patient_count FROM gold_patients p JOIN gold_admission_coverage a ON p.patient_id = a.patient_id WHERE a.coverage_at_admit = 'Medicaid' GROUP BY p.region ORDER BY patient_count DESC LIMIT 1;
```
Result: Northeast, 4

**sqlcoder-chat:latest**: ✅ correct in 15.4 s

```sql
SELECT region, COUNT(*) AS number_of_patients FROM gold_patients WHERE coverage_type = 'Medicaid' GROUP BY region ORDER BY number_of_patients DESC NULLS LAST LIMIT 1;
```
Result: Northeast, 3

### 16. who is the oldest patient

Patients. Right answer: **P006**.

**qwen3.5:4b**: 💥 SQL error in 18.1 s

```sql
SELECT p.patient_id, p.birth_date, CAST(NULLIF(p.birth_date::date, '2024-12-31') AS INTEGER) - CAST(NULLIF(gold_patients.birth_date::date, '2024-12-31') AS INTEGER) AS age FROM gold_patients p WHERE p.patient_id IN (SELECT patient_id FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01') ORDER BY birth_date DESC LIMIT 1;
```
Why: cannot cast type date to integer

**sqlcoder-chat:latest**: 💥 SQL error in 17.8 s

```sql
SELECT MAX(birth_date) AS oldest_birth_date, MIN(admission_id) AS earliest_admission_id FROM gold_patients;
```
Why: column "admission_id" does not exist

### 17. how many patients were born before 1960

Patients. Right answer: **4**.

**qwen3.5:4b**: ✅ correct in 9.0 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_patients WHERE birth_date < '1960-01-01';
```
Result: 4

**sqlcoder-chat:latest**: ✅ correct in 17.7 s

```sql
SELECT COUNT(*) FROM gold_patients WHERE CAST(birth_date AS DATE) < '1960-01-01';
```
Result: 4

### 18. what is the most common admission type

Most common. Right answer: **Elective**.

**qwen3.5:4b**: ❌ wrong answer in 10.6 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Urgent, 4

**sqlcoder-chat:latest**: ✅ correct in 17.9 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Elective, 10

### 19. which facility had the most admissions

Most common. Right answer: **F002 or Central Public Medical Center**.

**qwen3.5:4b**: ✅ correct in 7.4 s

```sql
SELECT facility_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY facility_id ORDER BY admission_count DESC LIMIT 1;
```
Result: F002, 9

**sqlcoder-chat:latest**: ✅ correct in 22.0 s

```sql
SELECT gold_facilities.facility_id, COUNT(gold_decision_ready_admissions.admission_id) AS number_of_admissions FROM gold_decision_ready_admissions JOIN gold_facilities ON gold_decision_ready_admissions.facility_id = gold_facilities.facility_id GROUP BY gold_facilities.facility_id ORDER BY number_of_admissions DESC NULLS LAST LIMIT 1;
```
Result: F002, 9

### 20. which facility had the fewest admissions

Most common. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b**: ✅ correct in 11.8 s

```sql
SELECT g_facilities.facility_name, COUNT(g_decision_ready_admissions.admission_id) AS admission_count FROM gold_decision_ready_admissions g_decision_ready_admissions JOIN gold_facilities g_facilities ON g_decision_ready_admissions.facility_id = g_facilities.facility_id GROUP BY g_facilities.facility_id, g_facilities.facility_name ORDER BY admission_count ASC LIMIT 1;
```
Result: South Public Medical Center, 7

**sqlcoder-chat:latest**: ✅ correct in 25.8 s

```sql
SELECT gold_facilities.facility_id, COUNT(gold_decision_ready_admissions.admission_id) AS num_admissions FROM gold_decision_ready_admissions JOIN gold_facilities ON gold_decision_ready_admissions.facility_id = gold_facilities.facility_id GROUP BY gold_facilities.facility_id ORDER BY num_admissions ASC NULLS LAST LIMIT 1;
```
Result: F003, 7

### 21. which patient has been admitted the most

Most common. Right answer: **P001**.

**qwen3.5:4b**: ✅ correct in 4.7 s

```sql
SELECT patient_id, COUNT(*) AS admission_count FROM gold_decision_ready_admissions GROUP BY patient_id ORDER BY admission_count DESC LIMIT 1;
```
Result: P001, 5

**sqlcoder-chat:latest**: ✅ correct in 25.2 s

```sql
SELECT gold_patients.patient_id, COUNT(gold_decision_ready_admissions.admission_id) AS number_of_admissions FROM gold_decision_ready_admissions JOIN gold_patients ON gold_decision_ready_admissions.patient_id = gold_patients.patient_id GROUP BY gold_patients.patient_id ORDER BY number_of_admissions DESC NULLS LAST LIMIT 1;
```
Result: P001, 5

### 22. what is the most common coverage type

Most common. Right answer: **Medicaid or Commercial**.

**qwen3.5:4b**: ✅ correct in 11.6 s

```sql
SELECT coverage_type, COUNT(*) AS count FROM gold_scd2_coverage_history WHERE current_flag = '1' GROUP BY coverage_type ORDER BY count DESC LIMIT 1;
```
Result: Medicaid, 7

**sqlcoder-chat:latest**: 💥 SQL error in 13.9 s

```sql
SELECT coverage_type, COUNT(*) AS frequency FROM gold_admission_coverage GROUP BY coverage_type ORDER BY frequency DESC LIMIT 1;
```
Why: column "coverage_type" does not exist

### 23. what was the most common coverage at admission

Most common. Right answer: **Commercial**.

**qwen3.5:4b**: ✅ correct in 5.4 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage GROUP BY coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Result: Commercial, 10

**sqlcoder-chat:latest**: 💥 SQL error in 15.0 s

```sql
SELECT coverage_at_admission FROM gold_admission_coverage GROUP BY coverage_at_admission ORDER BY COUNT(*) DESC LIMIT 1;
```
Why: column "coverage_at_admission" does not exist

### 24. what is the most common admission type in F001

Most common. Right answer: **Elective**.

**qwen3.5:4b**: ✅ correct in 5.5 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Elective, 4

**sqlcoder-chat:latest**: ✅ correct in 13.5 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Elective, 4

### 25. what is the most common admission type at F003

Most common. Right answer: **Emergency**.

**qwen3.5:4b**: ✅ correct in 5.6 s

```sql
SELECT admission_type, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE facility_id = 'F003' GROUP BY admission_type ORDER BY count DESC LIMIT 1;
```
Result: Emergency, 4

**sqlcoder-chat:latest**: ✅ correct in 15.1 s

```sql
SELECT admission_type, COUNT(*) AS frequency FROM gold_decision_ready_admissions WHERE facility_id = 'F003' GROUP BY admission_type ORDER BY frequency DESC LIMIT 1;
```
Result: Emergency, 4

### 26. what was the most common coverage at admit in F002

Most common. Right answer: **Commercial**.

**qwen3.5:4b**: ✅ correct in 6.6 s

```sql
SELECT coverage_at_admit, COUNT(*) AS count FROM gold_admission_coverage WHERE facility_id = 'F002' GROUP BY coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Result: Commercial, 4

**sqlcoder-chat:latest**: ✅ correct in 21.4 s

```sql
SELECT gold_admission_coverage.coverage_at_admit FROM gold_admission_coverage WHERE gold_admission_coverage.facility_id = 'F002' GROUP BY gold_admission_coverage.coverage_at_admit ORDER BY COUNT(gold_admission_coverage.coverage_at_admit) DESC LIMIT 1;
```
Result: Commercial

### 27. whats the most common admission and cov type in F001

Most common. Right answer: **Elective, Medicaid**.

**qwen3.5:4b**: 💥 SQL error in 13.6 s

```sql
SELECT COUNT(*) AS count, admission_type AS "most common admission", coverage_at_admit AS "most common cov type" FROM gold_decision_ready_admissions WHERE facility_id = 'F001' GROUP BY admission_type, coverage_at_admit ORDER BY count DESC LIMIT 1;
```
Why: column "coverage_at_admit" does not exist

**sqlcoder-chat:latest**: 💥 SQL error in 26.4 s

```sql
SELECT gold_decision_ready_admissions.admission_type, gold_admission_coverage.coverage_type FROM gold_decision_ready_admissions JOIN gold_admission_coverage ON gold_decision_ready_admissions.admission_id = gold_admission_coverage.admission_id WHERE gold_decision_ready_admissions.facility_id = 'F001' GROUP BY gold_decision_ready_admissions.admission_type, gold_admission_coverage.coverage_type ORDER BY COUNT(*) DESC LIMIT 1;
```
Why: column gold_admission_coverage.coverage_type does not exist

### 28. what is the average length of stay

Length of stay. Right answer: **4.7**.

**qwen3.5:4b**: ❌ wrong answer in 7.6 s

```sql
SELECT CAST(NULLIF(length_of_stay, '') AS INTEGER) FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND discharge_date IS NOT NULL GROUP BY 1 ORDER BY 1 DESC LIMIT 1;
```
Result: None

**sqlcoder-chat:latest**: 🚫 blocked in 16.6 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay IS NOT NULL; [QUESTION]
```
Why: Only one statement is allowed.

### 29. what is the longest hospital stay in days

Length of stay. Right answer: **24**.

**qwen3.5:4b**: ✅ correct in 4.5 s

```sql
SELECT MAX(CAST(NULLIF(length_of_stay, '') AS INTEGER)) AS longest_stay_days FROM gold_decision_ready_admissions;
```
Result: 24

**sqlcoder-chat:latest**: ❓ no SQL in reply in 10.5 s

```sql
-- no SQL
```
Why: The reply had no SQL in it.

### 30. which admission had the longest stay

Length of stay. Right answer: **A006**.

**qwen3.5:4b**: ✅ correct in 6.6 s

```sql
SELECT admission_id, length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS INTEGER) DESC LIMIT 1;
```
Result: A006, 24

**sqlcoder-chat:latest**: 💥 SQL error in 18.1 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions ORDER BY CAST(gold_decision_ready_admissions.length_of_stay AS INTEGER) DESC NULLS LAST LIMIT 1;
```
Why: invalid input syntax for type integer: ""

### 31. which patient had the longest stay

Length of stay. Right answer: **P004**.

**qwen3.5:4b**: ✅ correct in 7.3 s

```sql
SELECT patient_id, length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' ORDER BY CAST(NULLIF(length_of_stay, '') AS INTEGER) DESC LIMIT 1;
```
Result: P004, 24

**sqlcoder-chat:latest**: ❌ wrong answer in 18.6 s

```sql
SELECT gold_decision_ready_admissions.patient_id, MAX(gold_decision_ready_admissions.length_of_stay) AS max_length_of_stay FROM gold_decision_ready_admissions GROUP BY gold_decision_ready_admissions.patient_id ORDER BY max_length_of_stay DESC LIMIT 1;
```
Result: P013, 6

### 32. what is the average length of stay for emergency admissions

Length of stay. Right answer: **6.4**.

**qwen3.5:4b**: 💥 SQL error in 7.7 s

```sql
SELECT CAST(NULLIF(length_of_stay, '') AS INTEGER) / COUNT(*)::DOUBLE AS avg_length_of_stay, COUNT(*) AS count FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' AND discharge_date != '' GROUP BY 1 ORDER BY 1 DESC LIMIT 1
```
Why: type "double" does not exist

**sqlcoder-chat:latest**: 💥 SQL error in 15.4 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE admission_type = 'Emergency' ;
```
Why: invalid input syntax for type integer: ""

### 33. which admission type has the longest average stay

Length of stay. Right answer: **Emergency**.

**qwen3.5:4b**: 💥 SQL error in 5.8 s

```sql
SELECT admission_type, CAST(NULLIF(length_of_stay, '') AS INTEGER) as avg_length_of_stay FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY avg_length_of_stay DESC LIMIT 1;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: 💥 SQL error in 15.3 s

```sql
SELECT admission_type, AVG(length_of_stay) AS average_length_of_stay FROM gold_decision_ready_admissions GROUP BY admission_type ORDER BY average_length_of_stay DESC LIMIT 1;
```
Why: function avg(character varying) does not exist

### 34. what is the average length of stay at F002

Length of stay. Right answer: **3.1**.

**qwen3.5:4b**: 💥 SQL error in 7.4 s

```sql
SELECT facility_id, CAST(NULLIF(length_of_stay, '') AS INTEGER) * 1.0 / COUNT(*) AS avg_length_of_stay FROM gold_decision_ready_admissions WHERE facility_id = 'F002' GROUP BY facility_id;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: 💥 SQL error in 18.2 s

```sql
SELECT AVG(cast(length_of_stay AS integer)) AS average_length_of_stay FROM gold_decision_ready_admissions WHERE facility_id = 'F002' AND admission_id IN (SELECT admission_id FROM gold_admission_coverage WHERE coverage_at_admit = 'Medicare' AND coverage_at_discharge = 'Medicare') ;
```
Why: invalid input syntax for type integer: ""

### 35. how many admissions lasted more than 5 days

Length of stay. Right answer: **4**.

**qwen3.5:4b**: 💥 SQL error in 7.9 s

```sql
SELECT COUNT(*) AS admission_count, CAST(NULLIF(length_of_stay, '') AS INTEGER) AS length_of_stay FROM gold_decision_ready_admissions WHERE length_of_stay != '' AND CAST(NULLIF(length_of_stay, '') AS INTEGER) > 5;
```
Why: column "gold_decision_ready_admissions.length_of_stay" must appear in the GROUP BY clause or be used in an aggregate function

**sqlcoder-chat:latest**: 🚫 blocked in 13.5 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(length_of_stay AS INTEGER) > 5; [QUESTION]
```
Why: Only one statement is allowed.

### 36. how many stays were 0 days long

Length of stay. Right answer: **7**.

**qwen3.5:4b**: ✅ correct in 6.7 s

```sql
SELECT COUNT(*) AS stay_count FROM gold_decision_ready_admissions WHERE CAST(NULLIF(length_of_stay, '') AS INTEGER) = 0;
```
Result: 7

**sqlcoder-chat:latest**: 💥 SQL error in 13.1 s

```sql
SELECT COUNT(*) FROM gold_decision_ready_admissions WHERE CAST(length_of_stay AS INTEGER) = 0;
```
Why: invalid input syntax for type integer: ""

### 37. how many patients are still in hospital

Length of stay. Right answer: **6**.

**qwen3.5:4b**: ❌ wrong answer in 4.4 s

```sql
SELECT COUNT(*) AS patient_count FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

**sqlcoder-chat:latest**: ❌ wrong answer in 17.7 s

```sql
SELECT COUNT(admission_id) AS number_of_patients_still_in_hospital FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

### 38. how many admissions have no discharge date yet

Length of stay. Right answer: **6**.

**qwen3.5:4b**: ✅ correct in 6.0 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE discharge_date = '' OR discharge_date IS NULL;
```
Result: 6

**sqlcoder-chat:latest**: ❌ wrong answer in 13.6 s

```sql
SELECT COUNT(admission_id) AS num_admissions_without_discharge_date FROM gold_decision_ready_admissions WHERE discharge_date IS NULL;
```
Result: 0

### 39. how many admissions were there in October 2026

Dates. Right answer: **14**.

**qwen3.5:4b**: ✅ correct in 12.3 s

```sql
SELECT COUNT(*) AS total_admissions, 'October 2026' AS period FROM gold_decision_ready_admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'
```
Result: 14, October 2026

**sqlcoder-chat:latest**: ✅ correct in 16.7 s

```sql
SELECT COUNT(*) AS total_admissions FROM gold_decision_ready_admissions WHERE CAST(admit_date AS DATE) BETWEEN '2026-10-01' AND '2026-10-31';
```
Result: 14

### 40. how many admissions were there in November 2026

Dates. Right answer: **10**.

**qwen3.5:4b**: ✅ correct in 10.4 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-12-01';
```
Result: 10

**sqlcoder-chat:latest**: ✅ correct in 15.8 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE CAST(admit_date AS DATE) BETWEEN '2026-11-01' AND '2026-11-30';
```
Result: 10

### 41. when was the first admission

Dates. Right answer: **2026-10-01**.

**qwen3.5:4b**: ❌ wrong answer in 9.7 s

```sql
SELECT MIN(admit_date) AS first_admission_date FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01';
```
Result: 2026-11-03

**sqlcoder-chat:latest**: 💥 SQL error in 33.0 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.patient_id, gold_decision_ready_admissions.facility_id, gold_decision_ready_admissions.admit_date, gold_decision_ready_admissions.discharge_date, gold_decision_ready_admissions.admission_type, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions WHERE gold_decision_ready_admissions.admission_id IN (SELECT gold_admission_coverage.admission_id FROM gold_admission_coverage GROUP BY gold_admission_coverage.admission_id HAVING COUNT(DISTINCT gold_admission_coverage.coverage_type) >= 2) ORDER BY gold_decision_ready_admissions.admission_id NULLS LAST;
```
Why: column gold_admission_coverage.coverage_type does not exist

### 42. when was the most recent admission

Dates. Right answer: **2026-11-16**.

**qwen3.5:4b**: ✅ correct in 10.4 s

```sql
SELECT MAX(admit_date) AS most_recent_admission FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01';
```
Result: 2026-11-16

**sqlcoder-chat:latest**: ✅ correct in 24.6 s

```sql
SELECT gold_decision_ready_admissions.admission_id, gold_decision_ready_admissions.patient_id, gold_decision_ready_admissions.facility_id, gold_decision_ready_admissions.admit_date, gold_decision_ready_admissions.discharge_date, gold_decision_ready_admissions.admission_type, gold_decision_ready_admissions.length_of_stay FROM gold_decision_ready_admissions ORDER BY gold_decision_ready_admissions.admit_date DESC LIMIT 1;
```
Result: A022, P021, F003, 2026-11-16, , Emergency, 

### 43. how many admissions were there on 2026-11-16

Dates. Right answer: **3**.

**qwen3.5:4b**: ✅ correct in 10.6 s

```sql
SELECT COUNT(*) AS admission_count, '2026-11-16' AS date FROM gold_decision_ready_admissions WHERE admit_date = '2026-11-16';
```
Result: 3, 2026-11-16

**sqlcoder-chat:latest**: ✅ correct in 14.4 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE admit_date = '2026-11-16';
```
Result: 3

### 44. when was P001 last admitted

Dates. Right answer: **2026-11-13**.

**qwen3.5:4b**: ✅ correct in 8.3 s

```sql
SELECT MAX(admit_date) AS last_admission_date FROM gold_decision_ready_admissions WHERE patient_id = 'P001';
```
Result: 2026-11-13

**sqlcoder-chat:latest**: 🚫 blocked in 27.4 s

```sql
SELECT gdr.admission_date, gdr.coverage_at_admission, gdc.coverage_at_discharge FROM gold_decision_ready_admissions gdr JOIN gold_admission_coverage gac ON gdr.admission_id = gac.admission_id JOIN gold_coverage_history gch ON gac.patient_id = gch.patient_id AND gac.coverage_type = gch.coverage_type AND gac.effective_from <= gdr.admission_date AND (gac.effective_to >= gdr.admission_date OR gac.effective_to IS NULL) WHERE gdr.patient_id = 'P001' ORDER BY gdr.admission_date NULLS LAST;
```
Why: The query uses tables outside the released gold data: gold_coverage_history.

### 45. how many admissions were there between November 1 and November 7 2026

Dates. Right answer: **2**.

**qwen3.5:4b**: ✅ correct in 12.4 s

```sql
SELECT COUNT(*) AS admission_count FROM gold_decision_ready_admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-11-08';
```
Result: 2

**sqlcoder-chat:latest**: 💥 SQL error in 16.0 s

```sql
SELECT COUNT(*) AS number_of_admissions FROM gold_decision_ready_admissions WHERE admission_date BETWEEN '2026-11-01' AND '2026-11-07';
```
Why: column "admission_date" does not exist

### 46. how many admissions had a coverage change during the stay

Coverage changes. Right answer: **2**.

**qwen3.5:4b**: ✅ correct in 14.4 s

```sql
SELECT COUNT(*) AS total_admissions, SUM(CASE WHEN changed_during_stay = 'yes' THEN 1 ELSE 0 END) AS count_with_change FROM gold_decision_ready_admissions a JOIN gold_admission_coverage c ON a.admission_id = c.admission_id WHERE a.length_of_stay != '' AND c.changed_during_stay = 'yes';
```
Result: 2, 2

**sqlcoder-chat:latest**: ✅ correct in 11.2 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes'
```
Result: 2

### 47. how many patients have ever changed coverage

Coverage changes. Right answer: **2**.

**qwen3.5:4b**: ❌ wrong answer in 9.1 s

```sql
SELECT patient_id, COUNT(*) AS change_count FROM gold_admission_coverage WHERE patient_changed_coverage = 'yes' GROUP BY patient_id ORDER BY change_count DESC;
```
Result: P001, 5 / P004, 1

**sqlcoder-chat:latest**: ✅ correct in 16.0 s

```sql
SELECT COUNT(DISTINCT gold_admission_coverage.patient_id) AS number_of_patients_who_changed_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.patient_changed_coverage = 'yes';
```
Result: 2

### 48. how many coverage periods does P001 have

Coverage changes. Right answer: **3**.

**qwen3.5:4b**: ✅ correct in 7.3 s

```sql
SELECT COUNT(*) AS coverage_period_count FROM gold_scd2_coverage_history WHERE patient_id = 'P001';
```
Result: 3

**sqlcoder-chat:latest**: ✅ correct in 12.6 s

```sql
SELECT COUNT(*) AS number_of_coverage_periods FROM gold_scd2_coverage_history WHERE patient_id = 'P001';
```
Result: 3

### 49. what coverage did P004 have when admitted

Coverage changes. Right answer: **Commercial**.

**qwen3.5:4b**: ✅ correct in 11.7 s

```sql
SELECT gac.coverage_at_admit, COUNT(*) AS cnt FROM gold_decision_ready_admissions d JOIN gold_admission_coverage gac ON d.admission_id = gac.admission_id WHERE d.patient_id = 'P004' GROUP BY gac.coverage_at_admit ORDER BY cnt DESC;
```
Result: Commercial, 1

**sqlcoder-chat:latest**: ❌ wrong answer in 17.4 s

```sql
SELECT gold_admission_coverage.coverage_at_admit FROM gold_admission_coverage WHERE gold_admission_coverage.patient_id = 'P004' AND gold_admission_coverage.admit_date = '2020-01-01' ;
```
Result: (no rows)

### 50. what is P001's current coverage

Coverage changes. Right answer: **Medicare**.

**qwen3.5:4b**: ✅ correct in 7.9 s

```sql
SELECT p.patient_id, p.coverage_type FROM gold_patients p WHERE p.patient_id = 'P001';
```
Result: P001, Medicare

**sqlcoder-chat:latest**: 🚫 blocked in 20.6 s

```sql
SELECT gold_admission_coverage.current_coverage FROM gold_admission_coverage WHERE gold_admission_coverage.patient_id = 'P001' AND gold_admission_coverage.changed_during_stay = 'no' ORDER BY gold_admission_coverage.admission_id NULLS LAST; [QUESTION]
```
Why: Only one statement is allowed.

