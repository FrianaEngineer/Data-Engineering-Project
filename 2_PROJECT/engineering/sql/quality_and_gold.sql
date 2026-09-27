-- Pack 1: SQL-first relational checks (SQLite compatible examples)
-- BR-01-02 / RULE-01-RELEASE
SELECT patient_id, COUNT(*) AS n
FROM patients
GROUP BY patient_id
HAVING COUNT(*) > 1;

SELECT a.admission_id
FROM admissions a
LEFT JOIN patients p ON p.patient_id=a.patient_id
WHERE p.patient_id IS NULL;

SELECT facility_id, COUNT(*) AS n
FROM facilities
GROUP BY facility_id
HAVING COUNT(*) > 1;


