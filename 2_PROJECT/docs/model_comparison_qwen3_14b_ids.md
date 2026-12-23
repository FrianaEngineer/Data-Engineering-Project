# Ask the data: model comparison

14 questions from `2_PROJECT/tests/ask_questions_ids.json`, run on 2026-12-22 10:28 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

Left out: questions [1, 7, 8, 12, 13, 14, 16, 17, 22, 23], because the instructions (`brain.EXAMPLES`) give their answer.

## Result

**qwen3:14b (core prompt)** got more right: **14 of 14**. **qwen3.5:4b (core prompt)** was faster (median 3.1 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b (core prompt) | **12 / 14** (86%) | 1 | 1 | 0 | 0 | 3.1 s | 3.5 s | 7.3 s | 0.8 min |
| qwen3:14b (core prompt) | **14 / 14** (100%) | 0 | 0 | 0 | 0 | 5.6 s | 5.6 s | 8.2 s | 1.3 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the allowed tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## Mixed up patient and admission IDs

Wrong answers that are exactly what mixing up patient_id and admission_id gives.

| Model | Mix-ups | Questions |
|---|---|---|
| qwen3.5:4b (core prompt) | **0** | none |
| qwen3:14b (core prompt) | **0** | none |

## Where they agree

| Both right | Only qwen3.5:4b (core prompt) right | Only qwen3:14b (core prompt) right | Both wrong |
|---|---|---|---|
| 12 | 0 | 2 | 0 |

## By kind of question

| Kind | Questions | qwen3.5:4b (core prompt) | qwen3:14b (core prompt) |
|---|---|---|---|
| People or visits | 5 | 5 / 5 | 5 / 5 |
| Visits per person | 3 | 2 / 3 | 3 / 3 |
| Which ID | 1 | 1 / 1 | 1 / 1 |
| Joined tables | 4 | 3 / 4 | 4 / 4 |
| Still in hospital | 1 | 1 / 1 | 1 / 1 |

## Question by question

| # | Question | Right answer | qwen3.5:4b (core prompt) | qwen3:14b (core prompt) |
|---|---|---|---|---|
| 2 | how many admissions are there in total | 24 | ✅ 24 (1.8 s) | ✅ 24 (3.4 s) |
| 3 | how many patients were admitted to F001 | 7 | ✅ 7 (3.2 s) | ✅ 7 (4.7 s) |
| 4 | how many admissions were at F002 | 9 | ✅ 9 (6.3 s) | ✅ 9 (4.2 s) |
| 5 | how many patients had an elective admission | 7 | ✅ 7 (2.2 s) | ✅ 7 (4.3 s) |
| 6 | how many patients were admitted in October 2026 | 9 | ✅ 9 (3.4 s) | ✅ 9 (6.9 s) |
| 9 | how many patients have been admitted only once | 15 | ✅ 15 (2.4 s) | ✅ 15 (5.0 s) |
| 10 | what is the average number of admissions per patient | 1.3 | ❌ 5.0 (+17 more) (7.3 s) | ✅ 1.33 (5.6 s) |
| 11 | how many days in total has P001 spent in hospital | 21 | ✅ 21 (2.7 s) | ✅ 21 (4.9 s) |
| 15 | what is the ID of P001's most recent admission | A019 | ✅ A019 (3.4 s) | ✅ A019 (5.6 s) |
| 18 | how many patients from the South have been admitted | 4 | ✅ 4 (2.8 s) | ✅ 4 (6.2 s) |
| 19 | how many Medicare patients have been admitted | 6 | ✅ 6 (2.8 s) | ✅ 6 (6.2 s) |
| 20 | which region had the most admissions | South | 💥 missing FROM-clause entry for table "r" (3.0 s) | ✅ South, 8 (6.2 s) |
| 21 | what is the average length of stay for male patients | 7.1 | ✅ 7.1 (3.3 s) | ✅ 7.1 (6.4 s) |
| 24 | how many patients at F003 are still in hospital | 3 | ✅ 3 (3.9 s) | ✅ 3 (8.2 s) |

## The SQL each model wrote

### 2. how many admissions are there in total

People or visits. Right answer: **24**.

**qwen3.5:4b (core prompt)**: ✅ correct in 1.8 s

```sql
SELECT COUNT(*) FROM core.admissions
```
Result: 24

**qwen3:14b (core prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(*) FROM core.admissions
```
Result: 24

### 3. how many patients were admitted to F001

People or visits. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.2 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_id = 'F001'
```
Result: 7

**qwen3:14b (core prompt)**: ✅ correct in 4.7 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM core.admissions WHERE facility_id = 'F001'
```
Result: 7

### 4. how many admissions were at F002

People or visits. Right answer: **9**.

**qwen3.5:4b (core prompt)**: ✅ correct in 6.3 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE facility_id = 'F002'
```
Result: 9

**qwen3:14b (core prompt)**: ✅ correct in 4.2 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE facility_id = 'F002'
```
Result: 9

### 5. how many patients had an elective admission

People or visits. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.2 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a WHERE a.admission_type = 'Elective'
```
Result: 7

**qwen3:14b (core prompt)**: ✅ correct in 4.3 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM core.admissions WHERE admission_type = 'Elective'
```
Result: 7

### 6. how many patients were admitted in October 2026

People or visits. Right answer: **9**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.4 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a WHERE a.admit_date >= '2026-10-01' AND a.admit_date < '2026-11-01'
```
Result: 9

**qwen3:14b (core prompt)**: ✅ correct in 6.9 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM core.admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-11-01'
```
Result: 9

### 9. how many patients have been admitted only once

Visits per person. Right answer: **15**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.4 s

```sql
SELECT COUNT(*) FROM (SELECT patient_id FROM core.admissions GROUP BY patient_id HAVING COUNT(*) = 1) AS t
```
Result: 15

**qwen3:14b (core prompt)**: ✅ correct in 5.0 s

```sql
SELECT COUNT(*) FROM (SELECT patient_id FROM core.admissions GROUP BY patient_id HAVING COUNT(*) = 1) AS t
```
Result: 15

### 10. what is the average number of admissions per patient

Visits per person. Right answer: **1.3**.

**qwen3.5:4b (core prompt)**: ❌ wrong answer in 7.3 s

```sql
SELECT ROUND(AVG(COUNT(*)) OVER (PARTITION BY patient_id), 1) AS avg_admissions_per_patient FROM core.admissions GROUP BY patient_id
```
Result: 5.0 / 2.0 / 2.0 (+15 more)

**qwen3:14b (core prompt)**: ✅ correct in 5.6 s

```sql
SELECT ROUND(AVG(n), 2) AS average_admissions_per_patient FROM (SELECT COUNT(*) AS n FROM core.admissions GROUP BY patient_id) AS t
```
Result: 1.33

### 11. how many days in total has P001 spent in hospital

Visits per person. Right answer: **21**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.7 s

```sql
SELECT SUM(length_of_stay) FROM core.admissions WHERE patient_id = 'P001';
```
Result: 21

**qwen3:14b (core prompt)**: ✅ correct in 4.9 s

```sql
SELECT SUM(length_of_stay) FROM core.admissions WHERE patient_id = 'P001'
```
Result: 21

### 15. what is the ID of P001's most recent admission

Which ID. Right answer: **A019**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.4 s

```sql
SELECT a.admission_id FROM core.admissions a WHERE a.patient_id = 'P001' ORDER BY a.admit_date DESC NULLS LAST LIMIT 1
```
Result: A019

**qwen3:14b (core prompt)**: ✅ correct in 5.6 s

```sql
SELECT admission_id FROM core.admissions WHERE patient_id = 'P001' ORDER BY admit_date DESC NULLS LAST LIMIT 1
```
Result: A019

### 18. how many patients from the South have been admitted

Joined tables. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id WHERE p.region = 'South'
```
Result: 4

**qwen3:14b (core prompt)**: ✅ correct in 6.2 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patients p ON a.patient_id = p.patient_id WHERE p.region = 'South'
```
Result: 4

### 19. how many Medicare patients have been admitted

Joined tables. Right answer: **6**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.8 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id WHERE p.coverage_type = 'Medicare'
```
Result: 6

**qwen3:14b (core prompt)**: ✅ correct in 6.2 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.patients p ON a.patient_id = p.patient_id WHERE p.coverage_type = 'Medicare'
```
Result: 6

### 20. which region had the most admissions

Joined tables. Right answer: **South**.

**qwen3.5:4b (core prompt)**: 💥 SQL error in 3.0 s

```sql
SELECT r.region, COUNT(*) AS n FROM core.patients p JOIN core.admissions a ON p.patient_id = a.patient_id GROUP BY r.region ORDER BY n DESC LIMIT 1
```
Why: missing FROM-clause entry for table "r"

**qwen3:14b (core prompt)**: ✅ correct in 6.2 s

```sql
SELECT p.region, COUNT(*) AS n FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id GROUP BY p.region ORDER BY n DESC LIMIT 1
```
Result: South, 8

### 21. what is the average length of stay for male patients

Joined tables. Right answer: **7.1**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.3 s

```sql
SELECT ROUND(AVG(a.length_of_stay), 1) FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id WHERE p.sex = 'M'
```
Result: 7.1

**qwen3:14b (core prompt)**: ✅ correct in 6.4 s

```sql
SELECT ROUND(AVG(length_of_stay), 1) FROM core.admissions a JOIN core.patients p ON a.patient_id = p.patient_id WHERE p.sex = 'M'
```
Result: 7.1

### 24. how many patients at F003 are still in hospital

Still in hospital. Right answer: **3**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.9 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_id = 'F003' AND a.discharge_date IS NULL
```
Result: 3

**qwen3:14b (core prompt)**: ✅ correct in 8.2 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a WHERE a.facility_id = 'F003' AND a.discharge_date IS NULL
```
Result: 3

