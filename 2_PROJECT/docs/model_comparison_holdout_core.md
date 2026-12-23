# Ask the data: model comparison

19 questions from `2_PROJECT/tests/ask_questions_holdout.json`, run on 2026-12-22 10:06 against the last released run (RUN_20261205_101523, GREEN) on Postgres. Made by `2_PROJECT/app/compare_models.py`; run it again to refresh this page.

Left out: questions [7], because the instructions (`brain.EXAMPLES`) give their answer.

## Result

**qwen3.5:4b (core prompt)** got more right: **17 of 19**. **qwen3.5:4b (core prompt)** was faster (median 4.7 s per question).

| Model | ✅ Correct | ❌ Wrong answer | 💥 SQL error | 🚫 Blocked | ❓ No SQL | Median time | Average time | Slowest | Total time |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b (core prompt) | **17 / 19** (89%) | 2 | 0 | 0 | 0 | 4.7 s | 4.6 s | 6.5 s | 1.4 min |

Correct = the right answer is in the first row of the result. Wrong answer = the query ran but returned something else. SQL error = the database refused the query. Blocked = the safety check refused it (not one SELECT on the allowed tables), so it never ran. No SQL = the reply had no query in it. Times are how long the model took to write the query (it was already loaded).

## By kind of question

| Kind | Questions | qwen3.5:4b (core prompt) |
|---|---|---|
| Counts | 3 | 2 / 3 |
| Patients | 3 | 3 / 3 |
| Most common | 3 | 3 / 3 |
| Length of stay | 6 | 6 / 6 |
| Dates | 3 | 2 / 3 |
| Coverage changes | 1 | 1 / 1 |

## Question by question

| # | Question | Right answer | qwen3.5:4b (core prompt) |
|---|---|---|---|
| 1 | how many urgent admissions were there in total | 7 | ✅ 7 (3.9 s) |
| 2 | how many emergency admissions were there at the south hospital | 4 | ❌ 0 (5.2 s) |
| 3 | how many admissions had Medicare coverage when the patient was admitted | 6 | ✅ 6 (5.2 s) |
| 4 | how many patients were born in the 1970s | 3 | ✅ 3 (4.8 s) |
| 5 | how many different patients have been admitted | 18 | ✅ 18 (2.4 s) |
| 6 | how many patients were admitted to F002 | 5 | ✅ 5 (4.7 s) |
| 8 | which facility had the most emergency admissions | F003 or South Public Medical Center | ✅ South Public Medical Center, 4 (5.5 s) |
| 9 | which patient has the most coverage periods | P001 | ✅ P001 (3.8 s) |
| 10 | which patient has the most admissions at F002 | P001 | ✅ P001, 4 (5.8 s) |
| 11 | what is the shortest hospital stay in days | 0 | ✅ 0 (2.9 s) |
| 12 | what is the average length of stay for urgent admissions | 2.0 | ✅ 2.0 (4.0 s) |
| 13 | which facility has the longest average stay | F003 or South Public Medical Center | ✅ South Public Medical Center, 11.8 (6.4 s) |
| 14 | which admission at F002 had the longest stay | A014 | ✅ A014 (6.1 s) |
| 15 | how many admissions lasted 3 days or less | 12 | ✅ 12 (3.0 s) |
| 16 | how many patients at F003 are still in hospital | 3 | ✅ 3 (6.0 s) |
| 17 | how many admissions were there in the first week of October 2026 | 2 | ❌ 13 (4.4 s) |
| 18 | when was the most recent discharge | 2026-11-14 | ✅ 2026-11-14 (3.1 s) |
| 19 | when was P003 first admitted | 2026-10-14 | ✅ 2026-10-14 (3.0 s) |
| 20 | how many admissions started on Commercial coverage and ended on Medicare | 2 | ✅ 2 (6.5 s) |

## The SQL each model wrote

### 1. how many urgent admissions were there in total

Counts. Right answer: **7**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.9 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admission_type = 'Urgent'
```
Result: 7

### 2. how many emergency admissions were there at the south hospital

Counts. Right answer: **4**.

**qwen3.5:4b (core prompt)**: ❌ wrong answer in 5.2 s

```sql
SELECT COUNT(*) FROM core.admissions a JOIN core.facilities f ON a.facility_id = f.facility_id WHERE a.admission_type = 'Emergency' AND f.facility_name IN ('North', 'Central', 'South')
```
Result: 0

### 3. how many admissions had Medicare coverage when the patient was admitted

Counts. Right answer: **6**.

**qwen3.5:4b (core prompt)**: ✅ correct in 5.2 s

```sql
SELECT COUNT(*) FROM core.admissions a JOIN gold_admission_coverage g ON g.patient_id = a.patient_id AND g.admit_date = CAST(a.admit_date AS TEXT) WHERE g.coverage_at_admit = 'Medicare'
```
Result: 6

### 4. how many patients were born in the 1970s

Patients. Right answer: **3**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.8 s

```sql
SELECT COUNT(*) FROM core.patients WHERE birth_date >= '1970-01-01' AND birth_date < '1980-01-01'
```
Result: 3

### 5. how many different patients have been admitted

Patients. Right answer: **18**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.4 s

```sql
SELECT COUNT(DISTINCT patient_id) FROM core.admissions
```
Result: 18

### 6. how many patients were admitted to F002

Patients. Right answer: **5**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.7 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_id = 'F002'
```
Result: 5

### 8. which facility had the most emergency admissions

Most common. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (core prompt)**: ✅ correct in 5.5 s

```sql
SELECT f.facility_name, COUNT(*) AS n FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE a.admission_type = 'Emergency' GROUP BY f.facility_name ORDER BY n DESC LIMIT 1
```
Result: South Public Medical Center, 4

### 9. which patient has the most coverage periods

Most common. Right answer: **P001**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.8 s

```sql
SELECT patient_id FROM gold_scd2_coverage_history GROUP BY patient_id ORDER BY COUNT(*) DESC NULLS LAST LIMIT 1
```
Result: P001

### 10. which patient has the most admissions at F002

Most common. Right answer: **P001**.

**qwen3.5:4b (core prompt)**: ✅ correct in 5.8 s

```sql
SELECT p.patient_id, COUNT(*) AS n FROM core.admissions a JOIN core.patients p ON p.patient_id = a.patient_id WHERE a.facility_id = 'F002' GROUP BY p.patient_id ORDER BY n DESC LIMIT 1
```
Result: P001, 4

### 11. what is the shortest hospital stay in days

Length of stay. Right answer: **0**.

**qwen3.5:4b (core prompt)**: ✅ correct in 2.9 s

```sql
SELECT MIN(length_of_stay) FROM core.admissions WHERE length_of_stay IS NOT NULL
```
Result: 0

### 12. what is the average length of stay for urgent admissions

Length of stay. Right answer: **2.0**.

**qwen3.5:4b (core prompt)**: ✅ correct in 4.0 s

```sql
SELECT ROUND(AVG(length_of_stay), 1) FROM core.admissions WHERE admission_type = 'Urgent'
```
Result: 2.0

### 13. which facility has the longest average stay

Length of stay. Right answer: **F003 or South Public Medical Center**.

**qwen3.5:4b (core prompt)**: ✅ correct in 6.4 s

```sql
SELECT f.facility_name, ROUND(AVG(a.length_of_stay), 1) AS avg_length_of_stay FROM core.admissions a JOIN core.facilities f ON a.facility_id = f.facility_id GROUP BY f.facility_name ORDER BY AVG(a.length_of_stay) DESC NULLS LAST LIMIT 1;
```
Result: South Public Medical Center, 11.8

### 14. which admission at F002 had the longest stay

Length of stay. Right answer: **A014**.

**qwen3.5:4b (core prompt)**: ✅ correct in 6.1 s

```sql
SELECT a.admission_id FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_id = 'F002' ORDER BY a.length_of_stay DESC NULLS LAST LIMIT 1
```
Result: A014

### 15. how many admissions lasted 3 days or less

Length of stay. Right answer: **12**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.0 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE length_of_stay <= 3
```
Result: 12

### 16. how many patients at F003 are still in hospital

Length of stay. Right answer: **3**.

**qwen3.5:4b (core prompt)**: ✅ correct in 6.0 s

```sql
SELECT COUNT(DISTINCT a.patient_id) FROM core.admissions a JOIN core.facilities f ON f.facility_id = a.facility_id WHERE f.facility_id = 'F003' AND a.discharge_date IS NULL
```
Result: 3

### 17. how many admissions were there in the first week of October 2026

Dates. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ❌ wrong answer in 4.4 s

```sql
SELECT COUNT(*) FROM core.admissions WHERE admit_date >= '2026-10-01' AND admit_date < '2026-10-31'
```
Result: 13

### 18. when was the most recent discharge

Dates. Right answer: **2026-11-14**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.1 s

```sql
SELECT MAX(discharge_date) FROM core.admissions WHERE discharge_date IS NOT NULL
```
Result: 2026-11-14

### 19. when was P003 first admitted

Dates. Right answer: **2026-10-14**.

**qwen3.5:4b (core prompt)**: ✅ correct in 3.0 s

```sql
SELECT MIN(admit_date) FROM core.admissions WHERE patient_id = 'P003'
```
Result: 2026-10-14

### 20. how many admissions started on Commercial coverage and ended on Medicare

Coverage changes. Right answer: **2**.

**qwen3.5:4b (core prompt)**: ✅ correct in 6.5 s

```sql
SELECT COUNT(*) FROM core.admissions a JOIN gold_admission_coverage g ON g.patient_id = a.patient_id AND g.admit_date = CAST(a.admit_date AS TEXT) WHERE g.coverage_at_admit = 'Commercial' AND g.coverage_at_discharge = 'Medicare'
```
Result: 2

