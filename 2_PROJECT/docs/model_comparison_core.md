# Ask the data: model comparison

46 questions from `2_PROJECT/tests/ask_questions.json`, run on 2026-12-22 10:14 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

Left out: questions [21, 30, 31, 38], because the instructions (`brain.EXAMPLES`) give their answer.

## Result

**qwen3.5:4b (core prompt)** got more right: **46 of 46**. **qwen3.5:4b (core prompt)** was faster (median 3.1 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b (core prompt) | **46 / 46** (100%) | 0 | 0 | 0 | 0 | 3.1 s | 3.9 s | 12.3 s | 3.0 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the allowed tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## By kind of question

| Kind | Questions | qwen3.5:4b (core prompt) |
|---|---|---|
| Counts | 10 | 10 / 10 |
| Patients | 7 | 7 / 7 |
| Most common | 9 | 9 / 9 |
| Length of stay | 8 | 8 / 8 |
| Dates | 7 | 7 / 7 |
| Coverage changes | 5 | 5 / 5 |

## Question by question

| # | Question | Right answer | qwen3.5:4b (core prompt) |
|---|---|---|---|
| 1 | how many admissions are there in total | 24 | ✅ 24 (2.6 s) |
| 2 | how many patients are there | 18 | ✅ 18 (1.7 s) |
| 3 | how many times has P004 been admitted | 1 | ✅ 1 (12.1 s) |
| 4 | how many times has P001 been admitted | 5 | ✅ 5 (2.7 s) |
| 5 | how many admissions does P002 have | 2 | ✅ 2 (12.3 s) |
| 6 | how many admissions were at F002 | 9 | ✅ 9 (2.7 s) |
| 7 | how many admissions were at the North Public Medical Center | 8 | ✅ 8 (4.1 s) |
| 8 | how many emergency admissions were there | 7 | ✅ 7 (2.0 s) |
| 9 | how many elective admissions were there at F001 | 4 | ✅ 4 (4.5 s) |
| 10 | how many urgent admissions were there in F003 | 1 | ✅ 1 (3.1 s) |
| 11 | how many patients have Medicaid | 7 | ✅ 7 (2.4 s) |
| 12 | how many patients have Commercial coverage | 5 | ✅ 5 (2.6 s) |
| 13 | how many male patients are there | 9 | ✅ 9 (1.8 s) |
| 14 | how many patients live in the Midwest | 4 | ✅ 4 (2.1 s) |
| 15 | which region do most Medicaid patients live in | Northeast | ✅ Northeast, 3 (9.4 s) |
| 16 | who is the oldest patient | P006 | ✅ P006 (2.3 s) |
| 17 | how many patients were born before 1960 | 4 | ✅ 4 (2.8 s) |
| 18 | what is the most common admission type | Elective | ✅ Elective, 10 (2.5 s) |
| 19 | which facility had the most admissions | F002 or Central Public Medical Center | ✅ Central Public Medical Center, 9 (4.5 s) |
| 20 | which facility had the fewest admissions | F003 or South Public Medical Center | ✅ South Public Medical Center, 7 (4.1 s) |
| 22 | what is the most common coverage type | Medicaid or Commercial | ✅ Medicaid (3.1 s) |
| 23 | what was the most common coverage at admission | Commercial | ✅ Commercial, 10 (2.8 s) |
| 24 | what is the most common admission type in F001 | Elective | ✅ Elective, 4 (4.2 s) |
| 25 | what is the most common admission type at F003 | Emergency | ✅ Emergency, 4 (4.0 s) |
| 26 | what was the most common coverage at admit in F002 | Commercial | ✅ Commercial, 4 (3.5 s) |
| 27 | whats the most common admission and cov type in F001 | Elective, Medicaid | ✅ Elective, Medicaid (12.3 s) |
| 28 | what is the average length of stay | 4.7 | ✅ 4.7 (2.6 s) |
| 29 | what is the longest hospital stay in days | 24 | ✅ 24.0 (3.7 s) |
| 32 | what is the average length of stay for emergency admissions | 6.4 | ✅ 6.4 (3.2 s) |
| 33 | which admission type has the longest average stay | Emergency | ✅ Emergency, 6.4 (4.6 s) |
| 34 | what is the average length of stay at F002 | 3.1 | ✅ 3.1 (3.7 s) |
| 35 | how many admissions lasted more than 5 days | 4 | ✅ 4 (2.8 s) |
| 36 | how many stays were 0 days long | 7 | ✅ 7 (2.8 s) |
| 37 | how many patients are still in hospital | 6 | ✅ 6 (2.9 s) |
| 39 | how many admissions were there in October 2026 | 14 | ✅ 14 (4.2 s) |
| 40 | how many admissions were there in November 2026 | 10 | ✅ 10 (4.2 s) |
| 41 | when was the first admission | 2026-10-01 | ✅ 2026-10-01 (1.9 s) |
| 42 | when was the most recent admission | 2026-11-16 | ✅ 2026-11-16 (1.9 s) |
| 43 | how many admissions were there on 2026-11-16 | 3 | ✅ 3 (3.4 s) |
| 44 | when was P001 last admitted | 2026-11-13 | ✅ 2026-11-13 (2.5 s) |
| 45 | how many admissions were there between November 1 and November 7 2026 | 2 | ✅ 2 (4.1 s) |
| 46 | how many admissions had a coverage change during the stay | 2 | ✅ 2 (3.4 s) |
| 47 | how many patients have ever changed coverage | 2 | ✅ 2 (4.2 s) |
| 48 | how many coverage periods does P001 have | 3 | ✅ 3 (2.9 s) |
| 49 | what coverage did P004 have when admitted | Commercial | ✅ Commercial (2.8 s) |
| 50 | what is P001's current coverage | Medicare | ✅ Medicare (3.1 s) |

## The SQL each model wrote

### 1. how many admissions are there in total

Counts. Right answer: **24**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.6 s

```sql
SELECT COUNT(*) FROM core.admissions
```
Result: 24

### 2. how many patients are there

Counts. Right answer: **18**.

**qwen3.5:4b (core prompt)**: ✅ correct in 1.7 s

```sql
SELECT COUNT(*) FROM core.patients
```
Result: 18

### 3. how many times has P004 been admitted

Counts. Right answer: **1**.

**qwen3.5:4b (core prompt)**: ✅ correct in 12.1 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE patient_id = 'P004'
```
Result: 1

### 4. how many times has P001 been admitted

Counts. Right answer: **5**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.7 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE patient_id = 'P001'
```
Result: 5

### 5. how many admissions does P002 have

Counts. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ✅ correct in 12.3 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE patient_id = 'P002'
```
Result: 2

### 6. how many admissions were at F002

Counts. Right answer: **9**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.7 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE facility_id = 'F002'
```
Result: 9

### 7. how many admissions were at the North Public Medical Center

Counts. Right answer: **8**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.1 s

```sql
SELECT COUNT(*) FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_name = 'North Public Medical Center'
```
Result: 8

### 8. how many emergency admissions were there

Counts. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.0 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admission_type = 'Emergency'
```
Result: 7

### 9. how many elective admissions were there at F001

Counts. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.5 s

```sql
SELECT COUNT(*) FROM core.admissions a JOIN core.facilities f ON a.facility_id = f.facility_id WHERE a.admission_type = 'Elective' AND f.facility_id = 'F001'
```
Result: 4

### 10. how many urgent admissions were there in F003

Counts. Right answer: **1**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.1 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admission_type = 'Urgent' AND facility_id = 'F003'
```
Result: 1

### 11. how many patients have Medicaid

Patients. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.4 s

```sql
SELECT COUNT(*) FROM core.patients WHERE coverage_type = 'Medicaid'
```
Result: 7

### 12. how many patients have Commercial coverage

Patients. Right answer: **5**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.6 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM core.patients WHERE coverage_type = 'Commercial'
```
Result: 5

### 13. how many male patients are there

Patients. Right answer: **9**.

**qwen3.5:4b (core prompt)**: ✅ correct in 1.8 s

```sql
SELECT COUNT(*) FROM core.patients WHERE sex = 'M'
```
Result: 9

### 14. how many patients live in the Midwest

Patients. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.1 s

```sql
SELECT COUNT(*) FROM core.patients WHERE region = 'Midwest'
```
Result: 4

### 15. which region do most Medicaid patients live in

Patients. Right answer: **Northeast**.

**qwen3.5:4b (core prompt)**: ✅ correct in 9.4 s

```sql
SELECT p.region, COUNT(*) AS n FROM core.patients p WHERE p.coverage_type = 'Medicaid' GROUP BY p.region ORDER BY n DESC LIMIT 1
```
Result: Northeast, 3

### 16. who is the oldest patient

Patients. Right answer: **P006**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.3 s

```sql
SELECT patient_id FROM core.patients ORDER BY birth_date ASC LIMIT 1
```
Result: P006

### 17. how many patients were born before 1960

Patients. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT COUNT(*) FROM core.patients WHERE birth_date < '1960-01-01'
```
Result: 4

### 18. what is the most common admission type

Most common. Right answer: **Elective**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.5 s

```sql
SELECT admission_type, COUNT(*) AS n FROM core.admissions GROUP BY admission_type ORDER BY n DESC LIMIT 1
```
Result: Elective, 10

### 19. which facility had the most admissions

Most common. Right answer: **F002 or Central Public Medical Center**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.5 s

```sql
SELECT f.facility_name, COUNT(*) AS n FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id GROUP BY f.facility_name ORDER BY n DESC LIMIT 1
```
Result: Central Public Medical Center, 9

### 20. which facility had the fewest admissions

Most common. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.1 s

```sql
SELECT f.facility_name, COUNT(*) AS n FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id GROUP BY f.facility_name ORDER BY n ASC NULLS LAST LIMIT 1
```
Result: South Public Medical Center, 7

### 22. what is the most common coverage type

Most common. Right answer: **Medicaid or Commercial**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.1 s

```sql
SELECT (SELECT coverage_type FROM gold_scd2_coverage_history WHERE current_flag = '1' GROUP BY coverage_type ORDER BY COUNT(*) DESC LIMIT 1) AS most_common_coverage
```
Result: Medicaid

### 23. what was the most common coverage at admission

Most common. Right answer: **Commercial**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT coverage_at_admit, COUNT(*) AS n FROM gold_admission_coverage GROUP BY coverage_at_admit ORDER BY n DESC LIMIT 1
```
Result: Commercial, 10

### 24. what is the most common admission type in F001

Most common. Right answer: **Elective**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.2 s

```sql
SELECT admission_type, COUNT(*) AS n FROM core.admissions a JOIN core.facilities f ON a.facility_id = f.facility_id WHERE f.facility_id = 'F001' GROUP BY admission_type ORDER BY n DESC LIMIT 1
```
Result: Elective, 4

### 25. what is the most common admission type at F003

Most common. Right answer: **Emergency**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.0 s

```sql
SELECT admission_type, COUNT(*) AS n FROM core.admissions a JOIN core.facilities f ON a.facility_id = f.facility_id WHERE f.facility_id = 'F003' GROUP BY admission_type ORDER BY n DESC LIMIT 1
```
Result: Emergency, 4

### 26. what was the most common coverage at admit in F002

Most common. Right answer: **Commercial**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.5 s

```sql
SELECT coverage_at_admit, COUNT(*) AS n FROM gold_admission_coverage WHERE facility_id = 'F002' GROUP BY coverage_at_admit ORDER BY n DESC LIMIT 1
```
Result: Commercial, 4

### 27. whats the most common admission and cov type in F001

Most common. Right answer: **Elective, Medicaid**.

**qwen3.5:4b (core prompt)**: ✅ correct in 12.3 s

```sql
SELECT (SELECT admission_type FROM core.admissions a JOIN gold_admission_coverage g ON g.patient_id = a.patient_id AND g.facility_id = 'F001' WHERE g.admit_date = CAST(a.admit_date AS TEXT) GROUP BY admission_type ORDER BY COUNT(*) DESC LIMIT 1) AS most_common_admission, (SELECT coverage_at_admit FROM core.admissions a JOIN gold_admission_coverage g ON g.patient_id = a.patient_id AND g.facility_id = 'F001' WHERE g.admit_date = CAST(a.admit_date AS TEXT) GROUP BY coverage_at_admit ORDER BY COUNT(*) DESC LIMIT 1) AS most_common_cov_type
```
Result: Elective, Medicaid

### 28. what is the average length of stay

Length of stay. Right answer: **4.7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.6 s

```sql
SELECT ROUND(AVG(length_of_stay), 1) FROM core.admissions WHERE discharge_date IS NOT NULL
```
Result: 4.7

### 29. what is the longest hospital stay in days

Length of stay. Right answer: **24**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.7 s

```sql
SELECT ROUND(MAX(length_of_stay), 1) FROM core.admissions WHERE length_of_stay IS NOT NULL
```
Result: 24.0

### 32. what is the average length of stay for emergency admissions

Length of stay. Right answer: **6.4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.2 s

```sql
SELECT ROUND(AVG(length_of_stay), 1) FROM core.admissions WHERE admission_type = 'Emergency'
```
Result: 6.4

### 33. which admission type has the longest average stay

Length of stay. Right answer: **Emergency**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.6 s

```sql
SELECT admission_type, ROUND(AVG(length_of_stay), 1) AS avg_length FROM core.admissions GROUP BY admission_type ORDER BY AVG(length_of_stay) DESC NULLS LAST LIMIT 1
```
Result: Emergency, 6.4

### 34. what is the average length of stay at F002

Length of stay. Right answer: **3.1**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.7 s

```sql
SELECT ROUND(AVG(length_of_stay), 1) FROM core.admissions WHERE facility_id = 'F002'
```
Result: 3.1

### 35. how many admissions lasted more than 5 days

Length of stay. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE length_of_stay > 5
```
Result: 4

### 36. how many stays were 0 days long

Length of stay. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE length_of_stay = 0
```
Result: 7

### 37. how many patients are still in hospital

Length of stay. Right answer: **6**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.9 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE discharge_date IS NULL
```
Result: 6

### 39. how many admissions were there in October 2026

Dates. Right answer: **14**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.2 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'
```
Result: 14

### 40. how many admissions were there in November 2026

Dates. Right answer: **10**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.2 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-12-01'
```
Result: 10

### 41. when was the first admission

Dates. Right answer: **2026-10-01**.

**qwen3.5:4b (core prompt)**: ✅ correct in 1.9 s

```sql
SELECT MIN(admit_date) FROM core.admissions
```
Result: 2026-10-01

### 42. when was the most recent admission

Dates. Right answer: **2026-11-16**.

**qwen3.5:4b (core prompt)**: ✅ correct in 1.9 s

```sql
SELECT MAX(admit_date) FROM core.admissions
```
Result: 2026-11-16

### 43. how many admissions were there on 2026-11-16

Dates. Right answer: **3**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admit_date = '2026-11-16'
```
Result: 3

### 44. when was P001 last admitted

Dates. Right answer: **2026-11-13**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.5 s

```sql
SELECT MAX(admit_date) FROM core.admissions WHERE patient_id = 'P001'
```
Result: 2026-11-13

### 45. how many admissions were there between November 1 and November 7 2026

Dates. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.1 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admit_date >= '2026-11-01' AND admit_date < '2026-11-08'
```
Result: 2

### 46. how many admissions had a coverage change during the stay

Coverage changes. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(*) FROM gold_admission_coverage WHERE changed_during_stay = 'yes'
```
Result: 2

### 47. how many patients have ever changed coverage

Coverage changes. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.2 s

```sql
SELECT COUNT(*) FROM (SELECT DISTINCT patient_id FROM gold_admission_coverage WHERE changed_during_stay = 'yes') AS t
```
Result: 2

### 48. how many coverage periods does P001 have

Coverage changes. Right answer: **3**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.9 s

```sql
SELECT COUNT(*) FROM gold_scd2_coverage_history WHERE patient_id = 'P001'
```
Result: 3

### 49. what coverage did P004 have when admitted

Coverage changes. Right answer: **Commercial**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT g.coverage_at_admit FROM gold_admission_coverage g WHERE g.patient_id = 'P004' LIMIT 1
```
Result: Commercial

### 50. what is P001's current coverage

Coverage changes. Right answer: **Medicare**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.1 s

```sql
SELECT p.coverage_type FROM core.patients p WHERE p.patient_id = 'P001'
```
Result: Medicare

