-- Views on the core schema. Portable: the same file runs on DuckDB and Postgres.
-- The first group is what people and the app read. The v_staging_* group is used by engineering/core_rules.py
-- while an upload is being applied (it only sees staged rows not yet decided, disposition IS NULL).
-- Fields compared between two copies of a patient's row:
--   birth_date, sex, region, coverage_type, facility_id, admission_type
-- 1 field different = likely entry error; 2 or more = human review.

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
-- Values come from the trusted patients record. Anyone discharged has no open admission, so drops out.
CREATE OR REPLACE VIEW core.daily_prefill AS
SELECT p.patient_id, a.admission_id, p.birth_date, p.sex, p.region, p.coverage_type,
       a.facility_id, a.admission_type,
       CAST(COALESCE((SELECT max(extract_date) FROM core.daily_rows), CURRENT_DATE) + INTERVAL '1 day' AS DATE)
           AS extract_date
FROM core.admissions a
JOIN core.patients p ON p.patient_id = a.patient_id
WHERE a.discharge_date IS NULL;

-- What a person needs to look at.
CREATE OR REPLACE VIEW core.open_reviews AS
SELECT review_id, extract_date, patient_id, kind, stage, fields_differ, stored_values, incoming_values,
       suggested_fix, detail, upload_id, created_at
FROM core.review_items
WHERE status = 'open';

-- ---- used while applying an upload ----------------------------------------------------------------------

-- Copies of the same patient in one upload, each compared with the first copy.
-- max_n = most fields any copy differs by; rk = 1 marks the copy that differs most.
CREATE OR REPLACE VIEW core.v_staging_dup_rows AS
SELECT x.*,
       max(x.n) OVER (PARTITION BY x.upload_id, x.patient_id) AS max_n,
       row_number() OVER (PARTITION BY x.upload_id, x.patient_id ORDER BY x.n DESC, x.row_num) AS rk
FROM (
    SELECT s.upload_id, s.patient_id, s.extract_date, s.row_num, g.first_row,
           CAST(s.birth_date     IS DISTINCT FROM f.birth_date     AS INTEGER)
         + CAST(s.sex            IS DISTINCT FROM f.sex            AS INTEGER)
         + CAST(s.region         IS DISTINCT FROM f.region         AS INTEGER)
         + CAST(s.coverage_type  IS DISTINCT FROM f.coverage_type  AS INTEGER)
         + CAST(s.facility_id    IS DISTINCT FROM f.facility_id    AS INTEGER)
         + CAST(s.admission_type IS DISTINCT FROM f.admission_type AS INTEGER) AS n,
           concat_ws(', ',
               CASE WHEN s.birth_date     IS DISTINCT FROM f.birth_date     THEN 'birth_date' END,
               CASE WHEN s.sex            IS DISTINCT FROM f.sex            THEN 'sex' END,
               CASE WHEN s.region         IS DISTINCT FROM f.region         THEN 'region' END,
               CASE WHEN s.coverage_type  IS DISTINCT FROM f.coverage_type  THEN 'coverage_type' END,
               CASE WHEN s.facility_id    IS DISTINCT FROM f.facility_id    THEN 'facility_id' END,
               CASE WHEN s.admission_type IS DISTINCT FROM f.admission_type THEN 'admission_type' END) AS fields,
           concat_ws('; ',
               CASE WHEN s.birth_date     IS DISTINCT FROM f.birth_date     THEN 'birth_date=' || CAST(f.birth_date AS VARCHAR) END,
               CASE WHEN s.sex            IS DISTINCT FROM f.sex            THEN 'sex=' || f.sex END,
               CASE WHEN s.region         IS DISTINCT FROM f.region         THEN 'region=' || f.region END,
               CASE WHEN s.coverage_type  IS DISTINCT FROM f.coverage_type  THEN 'coverage_type=' || f.coverage_type END,
               CASE WHEN s.facility_id    IS DISTINCT FROM f.facility_id    THEN 'facility_id=' || f.facility_id END,
               CASE WHEN s.admission_type IS DISTINCT FROM f.admission_type THEN 'admission_type=' || f.admission_type END) AS first_values,
           concat_ws('; ',
               CASE WHEN s.birth_date     IS DISTINCT FROM f.birth_date     THEN 'birth_date=' || CAST(s.birth_date AS VARCHAR) END,
               CASE WHEN s.sex            IS DISTINCT FROM f.sex            THEN 'sex=' || s.sex END,
               CASE WHEN s.region         IS DISTINCT FROM f.region         THEN 'region=' || s.region END,
               CASE WHEN s.coverage_type  IS DISTINCT FROM f.coverage_type  THEN 'coverage_type=' || s.coverage_type END,
               CASE WHEN s.facility_id    IS DISTINCT FROM f.facility_id    THEN 'facility_id=' || s.facility_id END,
               CASE WHEN s.admission_type IS DISTINCT FROM f.admission_type THEN 'admission_type=' || s.admission_type END) AS copy_values
    FROM core.daily_staging s
    JOIN (SELECT upload_id, patient_id, min(row_num) AS first_row
          FROM core.daily_staging WHERE disposition IS NULL
          GROUP BY upload_id, patient_id HAVING count(*) > 1) g
      ON g.upload_id = s.upload_id AND g.patient_id = s.patient_id
    JOIN core.daily_staging f ON f.upload_id = g.upload_id AND f.row_num = g.first_row
    WHERE s.disposition IS NULL AND s.row_num <> g.first_row
) x;

-- A staged row for a patient who already has a row on that extract_date (the same day uploaded again).
CREATE OR REPLACE VIEW core.v_staging_vs_day AS
SELECT s.upload_id, s.row_num, s.patient_id, s.extract_date,
       CAST(s.birth_date     IS DISTINCT FROM r.birth_date     AS INTEGER)
     + CAST(s.sex            IS DISTINCT FROM r.sex            AS INTEGER)
     + CAST(s.region         IS DISTINCT FROM r.region         AS INTEGER)
     + CAST(s.coverage_type  IS DISTINCT FROM r.coverage_type  AS INTEGER)
     + CAST(s.facility_id    IS DISTINCT FROM r.facility_id    AS INTEGER)
     + CAST(s.admission_type IS DISTINCT FROM r.admission_type AS INTEGER) AS n,
       concat_ws(', ',
           CASE WHEN s.birth_date     IS DISTINCT FROM r.birth_date     THEN 'birth_date' END,
           CASE WHEN s.sex            IS DISTINCT FROM r.sex            THEN 'sex' END,
           CASE WHEN s.region         IS DISTINCT FROM r.region         THEN 'region' END,
           CASE WHEN s.coverage_type  IS DISTINCT FROM r.coverage_type  THEN 'coverage_type' END,
           CASE WHEN s.facility_id    IS DISTINCT FROM r.facility_id    THEN 'facility_id' END,
           CASE WHEN s.admission_type IS DISTINCT FROM r.admission_type THEN 'admission_type' END) AS fields,
       concat_ws('; ',
           CASE WHEN s.birth_date     IS DISTINCT FROM r.birth_date     THEN 'birth_date=' || CAST(r.birth_date AS VARCHAR) END,
           CASE WHEN s.sex            IS DISTINCT FROM r.sex            THEN 'sex=' || r.sex END,
           CASE WHEN s.region         IS DISTINCT FROM r.region         THEN 'region=' || r.region END,
           CASE WHEN s.coverage_type  IS DISTINCT FROM r.coverage_type  THEN 'coverage_type=' || r.coverage_type END,
           CASE WHEN s.facility_id    IS DISTINCT FROM r.facility_id    THEN 'facility_id=' || r.facility_id END,
           CASE WHEN s.admission_type IS DISTINCT FROM r.admission_type THEN 'admission_type=' || r.admission_type END) AS stored_values,
       concat_ws('; ',
           CASE WHEN s.birth_date     IS DISTINCT FROM r.birth_date     THEN 'birth_date=' || CAST(s.birth_date AS VARCHAR) END,
           CASE WHEN s.sex            IS DISTINCT FROM r.sex            THEN 'sex=' || s.sex END,
           CASE WHEN s.region         IS DISTINCT FROM r.region         THEN 'region=' || s.region END,
           CASE WHEN s.coverage_type  IS DISTINCT FROM r.coverage_type  THEN 'coverage_type=' || s.coverage_type END,
           CASE WHEN s.facility_id    IS DISTINCT FROM r.facility_id    THEN 'facility_id=' || s.facility_id END,
           CASE WHEN s.admission_type IS DISTINCT FROM r.admission_type THEN 'admission_type=' || s.admission_type END) AS incoming_values
FROM core.daily_staging s
JOIN core.daily_rows r ON r.extract_date = s.extract_date AND r.patient_id = s.patient_id
WHERE s.disposition IS NULL;

-- A staged row for a known patient, compared with the trusted patients record (identity fields only).
CREATE OR REPLACE VIEW core.v_staging_vs_patient AS
SELECT s.upload_id, s.row_num, s.patient_id, s.extract_date,
       CAST(s.birth_date    IS DISTINCT FROM p.birth_date    AS INTEGER)
     + CAST(s.sex           IS DISTINCT FROM p.sex           AS INTEGER)
     + CAST(s.region        IS DISTINCT FROM p.region        AS INTEGER)
     + CAST(s.coverage_type IS DISTINCT FROM p.coverage_type AS INTEGER) AS n,
       concat_ws(', ',
           CASE WHEN s.birth_date    IS DISTINCT FROM p.birth_date    THEN 'birth_date' END,
           CASE WHEN s.sex           IS DISTINCT FROM p.sex           THEN 'sex' END,
           CASE WHEN s.region        IS DISTINCT FROM p.region        THEN 'region' END,
           CASE WHEN s.coverage_type IS DISTINCT FROM p.coverage_type THEN 'coverage_type' END) AS fields,
       concat_ws('; ',
           CASE WHEN s.birth_date    IS DISTINCT FROM p.birth_date    THEN 'birth_date=' || CAST(p.birth_date AS VARCHAR) END,
           CASE WHEN s.sex           IS DISTINCT FROM p.sex           THEN 'sex=' || p.sex END,
           CASE WHEN s.region        IS DISTINCT FROM p.region        THEN 'region=' || p.region END,
           CASE WHEN s.coverage_type IS DISTINCT FROM p.coverage_type THEN 'coverage_type=' || p.coverage_type END) AS stored_values,
       concat_ws('; ',
           CASE WHEN s.birth_date    IS DISTINCT FROM p.birth_date    THEN 'birth_date=' || CAST(s.birth_date AS VARCHAR) END,
           CASE WHEN s.sex           IS DISTINCT FROM p.sex           THEN 'sex=' || s.sex END,
           CASE WHEN s.region        IS DISTINCT FROM p.region        THEN 'region=' || s.region END,
           CASE WHEN s.coverage_type IS DISTINCT FROM p.coverage_type THEN 'coverage_type=' || s.coverage_type END) AS incoming_values
FROM core.daily_staging s
JOIN core.patients p ON p.patient_id = s.patient_id
WHERE s.disposition IS NULL;
