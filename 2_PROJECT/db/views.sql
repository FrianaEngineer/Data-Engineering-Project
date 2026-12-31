-- Views on the core schema. Portable: the same file runs on DuckDB and Postgres.

-- Patients currently in each facility (open admissions). Facilities with nobody show 0.
CREATE OR REPLACE VIEW core.facility_census AS
SELECT f.facility_id, f.facility_name, count(a.admission_id) AS patients_now
FROM core.facilities f
LEFT JOIN core.admissions a ON a.facility_id = f.facility_id AND a.discharge_date IS NULL
GROUP BY f.facility_id, f.facility_name;

-- Patients in each facility on each day a daily file was loaded. A transfer on day 2 counts at the old
-- facility up to day 1 and at the new one from day 2.
CREATE OR REPLACE VIEW core.facility_daily_census AS
SELECT d.extract_date, f.facility_id, f.facility_name, count(a.admission_id) AS patients
FROM (SELECT DISTINCT extract_date FROM core.daily_rows) d
CROSS JOIN core.facilities f
LEFT JOIN core.admissions a
       ON a.facility_id = f.facility_id
      AND a.admit_date <= d.extract_date
      AND (a.discharge_date IS NULL OR a.discharge_date >= d.extract_date)
GROUP BY d.extract_date, f.facility_id, f.facility_name;

-- Still admitted, but missing from the latest daily file: the app asks "mark as discharged?".
-- A patient whose row was held for review that day (or whose discharge was already declined) isn't asked about.
CREATE OR REPLACE VIEW core.pending_discharges AS
SELECT a.admission_id, a.patient_id, a.facility_id, a.admit_date,
       (SELECT max(r.extract_date) FROM core.daily_rows r WHERE r.admission_id = a.admission_id) AS last_seen,
       latest.extract_date AS missing_on
FROM core.admissions a
CROSS JOIN (SELECT max(extract_date) AS extract_date FROM core.daily_rows) latest
WHERE a.discharge_date IS NULL
  AND a.admit_date < latest.extract_date
  AND NOT EXISTS (SELECT 1 FROM core.daily_rows r
                  WHERE r.extract_date = latest.extract_date AND r.patient_id = a.patient_id)
  AND NOT EXISTS (SELECT 1 FROM core.review_items v
                  WHERE v.status = 'open' AND v.extract_date = latest.extract_date AND v.patient_id = a.patient_id);

-- The next daily file, prefilled: one row per open admission with its admission_id, in daily-CSV column order.
-- Values come from the trusted record in patient_master. Anyone discharged has no open admission, so drops out.
CREATE OR REPLACE VIEW core.daily_prefill AS
SELECT p.patient_id, a.admission_id, p.birth_date, p.sex, p.region, p.coverage_type,
       a.facility_id, a.admission_type,
       CAST(COALESCE((SELECT max(extract_date) FROM core.daily_rows), CURRENT_DATE) + INTERVAL '1 day' AS DATE)
           AS extract_date,
       COALESCE(p.city, '') AS city
FROM core.admissions a
JOIN core.patient_master p ON p.patient_id = a.patient_id
WHERE a.discharge_date IS NULL;

-- What a person needs to look at.
CREATE OR REPLACE VIEW core.open_reviews AS
SELECT review_id, extract_date, patient_id, kind, stage, fields_differ, stored_values, incoming_values,
       suggested_fix, detail, upload_id, created_at
FROM core.review_items
WHERE status = 'open';
