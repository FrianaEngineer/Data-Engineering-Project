-- Checks run at the end of every upload and discharge (engineering/core_rules.py). Each query returns the
-- rows that break a rule; any row returned rolls the whole change back. Portable SQL. On Postgres the first
-- two are also enforced by the one_open_admission index and the no_overlapping_stays constraint.

-- name: two_open_admissions
SELECT patient_id, count(*) AS open_admissions
FROM core.admissions WHERE discharge_date IS NULL
GROUP BY patient_id HAVING count(*) > 1;

-- name: overlapping_stays
SELECT a.patient_id, a.admission_id, b.admission_id AS overlaps_with
FROM core.admissions a
JOIN core.admissions b
  ON a.patient_id = b.patient_id AND a.admission_id < b.admission_id
 AND a.admit_date <= COALESCE(b.discharge_date, DATE '9999-12-31')
 AND b.admit_date <= COALESCE(a.discharge_date, DATE '9999-12-31');

-- name: daily_row_outside_its_admission
SELECT r.extract_date, r.patient_id, r.admission_id
FROM core.daily_rows r
JOIN core.admissions a ON a.admission_id = r.admission_id
WHERE r.patient_id <> a.patient_id
   OR r.facility_id <> a.facility_id
   OR r.extract_date < a.admit_date
   OR r.extract_date > COALESCE(a.discharge_date, DATE '9999-12-31');

-- name: admission_facility_unknown
SELECT a.admission_id, a.facility_id
FROM core.admissions a
WHERE NOT EXISTS (SELECT 1 FROM core.facilities f WHERE f.facility_id = a.facility_id);
