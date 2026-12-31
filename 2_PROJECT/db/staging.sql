-- Where one upload's rows are typed and compared before they go in (engineering/core_rules.py). Temporary: each connection
-- has its own, and it is emptied after every upload, so no copy of the rows is kept here. A row that is accepted ends up in
-- core.daily_rows and one that has to wait in held_rows (engineering/stored_rows.py). The views only see rows not yet
-- decided (disposition IS NULL). Portable: DuckDB and Postgres.
-- Fields compared between two copies of a patient's row:
--   birth_date, sex, region, coverage_type, facility_id, admission_type
-- 1 field different = likely entry error; 2 or more = human review.
CREATE TEMP TABLE staged_rows (
    upload_id       INTEGER NOT NULL,
    row_num         INTEGER NOT NULL,
    patient_id      VARCHAR NOT NULL,
    admission_id    VARCHAR,
    birth_date      DATE    NOT NULL,
    sex             TEXT    NOT NULL,
    region          TEXT    NOT NULL,
    coverage_type   TEXT    NOT NULL,
    facility_id     VARCHAR NOT NULL,
    admission_type  TEXT    NOT NULL,
    extract_date    DATE    NOT NULL,
    run_date        VARCHAR,
    city            VARCHAR,
    disposition     VARCHAR CHECK (disposition IN ('loaded', 'unchanged', 'held', 'duplicate_copy'))
);

-- Copies of the same patient in one upload, each compared with the first copy.
-- max_n = most fields any copy differs by; rk = 1 marks the copy that differs most.
CREATE OR REPLACE TEMP VIEW staged_dup_rows AS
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
    FROM staged_rows s
    JOIN (SELECT upload_id, patient_id, min(row_num) AS first_row
          FROM staged_rows WHERE disposition IS NULL
          GROUP BY upload_id, patient_id HAVING count(*) > 1) g
      ON g.upload_id = s.upload_id AND g.patient_id = s.patient_id
    JOIN staged_rows f ON f.upload_id = g.upload_id AND f.row_num = g.first_row
    WHERE s.disposition IS NULL AND s.row_num <> g.first_row
) x;

-- A staged row for a patient who already has a row on that extract_date (the same day uploaded again).
CREATE OR REPLACE TEMP VIEW staged_vs_day AS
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
FROM staged_rows s
JOIN core.daily_rows r ON r.extract_date = s.extract_date AND r.patient_id = s.patient_id
WHERE s.disposition IS NULL;

-- A staged row for a known patient, compared with the trusted record in patient_master (identity fields only).
CREATE OR REPLACE TEMP VIEW staged_vs_patient AS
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
FROM staged_rows s
JOIN core.patient_master p ON p.patient_id = s.patient_id
WHERE s.disposition IS NULL;
