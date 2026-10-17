-- Leakage-safe 30-day readmission label: only next admission after index discharge.
WITH sequenced AS (
  SELECT patient_id, admission_id, admit_date, discharge_date,
         LEAD(admit_date) OVER (PARTITION BY patient_id ORDER BY admit_date) AS next_admit
  FROM admissions
)
SELECT *,
  CASE WHEN date_diff('day', TRY_CAST(discharge_date AS DATE), TRY_CAST(next_admit AS DATE)) BETWEEN 0 AND 30 THEN 1 ELSE 0 END AS readmitted_30d
FROM sequenced;
