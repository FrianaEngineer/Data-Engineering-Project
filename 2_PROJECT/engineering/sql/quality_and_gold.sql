-- Pack 1: SQL-first relational checks (run with engineering/sql/run_sql_file.py, DuckDB)
-- BR-01-02 / RULE-01-RELEASE
-- Each query lists rows that FAIL a rule, so 0 rows means the rule passes.

-- Patients: duplicate patient_id (a NULL patient_id shows up as its own group)
SELECT patient_id, COUNT(*) AS n
FROM patients
GROUP BY patient_id
HAVING COUNT(*) > 1;

-- Patients: any required column (data_contract.json required_columns) is NULL or blank
SELECT *
FROM patients
WHERE NULLIF(TRIM(patient_id), '') IS NULL
   OR NULLIF(TRIM(birth_date), '') IS NULL
   OR NULLIF(TRIM(sex), '') IS NULL
   OR NULLIF(TRIM(region), '') IS NULL
   OR NULLIF(TRIM(coverage_type), '') IS NULL
   OR NULLIF(TRIM(source_run_id), '') IS NULL;

SELECT a.admission_id
FROM admissions a
LEFT JOIN patients p ON p.patient_id=a.patient_id
WHERE p.patient_id IS NULL;

-- Admissions: duplicate admission_id
SELECT admission_id, COUNT(*) AS n
FROM admissions
GROUP BY admission_id
HAVING COUNT(*) > 1;

-- Admissions: discharge date before admit date
SELECT *
FROM admissions
WHERE TRY_CAST(discharge_date AS DATE) < TRY_CAST(admit_date AS DATE);

SELECT facility_id, COUNT(*) AS n
FROM facilities
GROUP BY facility_id
HAVING COUNT(*) > 1;
