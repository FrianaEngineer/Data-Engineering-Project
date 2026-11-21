-- The rules for applying one daily CSV upload. Portable SQL (DuckDB and Postgres), one statement per
-- '-- name:' block, with :named parameters. engineering/core_rules.py runs them in this order inside one
-- transaction, so either the whole upload applies or nothing does:
--   1  same file for the same extract_date again            -> no_change, nothing else runs
--   2  facility_id not in facilities                        -> unknown_facility review, row held (error in daily csv)
--   3  same patient twice in the file                       -> identical: keep one; 1 field differs: entry_error;
--                                                              2+ fields: human_review (all copies held)
--   4  patient already has a row on this extract_date       -> identical: unchanged; 1 field: entry_error;
--                                                              2+: human_review (stored row kept)
--   5  extract_date older than the latest day loaded         -> new rows for that past day go to human_review
--   6  patient was already discharged on this date           -> human_review, row held
--   7  known patient whose details differ from patients      -> entry_error / human_review; row still loads,
--                                                              the patients record is never overwritten
--   8  new patient_id                                       -> added to patients
--   9  admission_id in the file isn't the open admission    -> entry_error review (the real one is used)
--  10  per row (core_rules.py): no open admission -> open one; same facility -> continue it;
--      different facility -> close the old one on the last day seen and open one at the new facility (transfer)
--  11  invariants.sql; then the upload's status
-- Compared fields: birth_date, sex, region, coverage_type, facility_id, admission_type
-- (identity check in 7 uses only birth_date, sex, region, coverage_type).

-- name: same_file_loaded
SELECT count(*) FROM core.day_uploads WHERE extract_date = :d AND sha256 = :sha;

-- name: insert_upload
INSERT INTO core.day_uploads (upload_id, extract_date, file_name, sha256, uploaded_by, uploaded_role, uploaded_at, status, row_count)
VALUES (:u, :d, :file_name, :sha, :actor, :role, :now, :status, :row_count);

-- name: next_upload_id
SELECT nextval('core.upload_seq');

-- name: stage_row
INSERT INTO core.daily_staging (upload_id, row_num, patient_id, admission_id, birth_date, sex, region, coverage_type,
                                facility_id, admission_type, extract_date)
VALUES (:u, :row, :patient_id, :admission_id, :birth_date, :sex, :region, :coverage_type, :facility_id, :admission_type, :d);

-- name: latest_known_date
SELECT max(x) FROM (
    SELECT max(extract_date) AS x FROM core.daily_rows
    UNION ALL SELECT max(admit_date) FROM core.admissions
    UNION ALL SELECT max(discharge_date) FROM core.admissions) dates;

-- name: review_row
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
VALUES (nextval('core.review_seq'), :u, :d, :patient_id, :kind, :stage, :fields, :stored, :incoming, :fix, :detail, :now);

-- 2 ------------------------------------------------------------------------------------------------------
-- name: review_unknown_facility
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, incoming_values,
                               suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'unknown_facility', 'row_check',
       'facility_id=' || s.facility_id,
       'Correct facility_id in the daily csv and re-upload, or ask an admin to add the facility',
       'Row ' || CAST(s.row_num AS VARCHAR) || ': facility_id ' || s.facility_id
           || ' is not in facilities, so the daily csv has an error',
       :now
FROM core.daily_staging s
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.facilities f WHERE f.facility_id = s.facility_id);

-- name: hold_unknown_facility
UPDATE core.daily_staging SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND facility_id NOT IN (SELECT facility_id FROM core.facilities);

-- 3 ------------------------------------------------------------------------------------------------------
-- name: review_in_file_duplicates
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), d.upload_id, d.extract_date, d.patient_id,
       CASE WHEN d.n = 1 THEN 'entry_error' ELSE 'human_review' END, 'in_file', d.fields,
       d.first_values, d.copy_values,
       CASE WHEN d.n = 1
            THEN 'Likely a typo in ' || d.fields || ': keep the copy that matches the patient and re-upload'
            ELSE 'A person must decide which copy is correct' END,
       'Patient ' || d.patient_id || ' appears more than once in this file (rows '
           || CAST(d.first_row AS VARCHAR) || ' and ' || CAST(d.row_num AS VARCHAR) || ')',
       :now
FROM core.v_staging_dup_rows d
WHERE d.upload_id = :u AND d.rk = 1 AND d.max_n > 0;

-- name: hold_in_file_duplicates
UPDATE core.daily_staging SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND patient_id IN (SELECT patient_id FROM core.v_staging_dup_rows WHERE upload_id = :u AND max_n > 0);

-- name: drop_identical_copies
UPDATE core.daily_staging SET disposition = 'duplicate_copy'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM core.v_staging_dup_rows WHERE upload_id = :u AND max_n = 0);

-- 4 ------------------------------------------------------------------------------------------------------
-- name: unchanged_same_day
UPDATE core.daily_staging SET disposition = 'unchanged'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM core.v_staging_vs_day WHERE upload_id = :u AND n = 0);

-- name: review_same_day
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), v.upload_id, v.extract_date, v.patient_id,
       CASE WHEN v.n = 1 THEN 'entry_error' ELSE 'human_review' END, 'same_day', v.fields,
       v.stored_values, v.incoming_values,
       CASE WHEN v.n = 1
            THEN 'Stored row kept. Likely a typo in ' || v.fields || ': check which value is right'
            ELSE 'Stored row kept. A person must decide which version of this day is right' END,
       'This day was already loaded, and patient ' || v.patient_id || ' now has different values',
       :now
FROM core.v_staging_vs_day v
WHERE v.upload_id = :u AND v.n > 0;

-- name: hold_same_day
UPDATE core.daily_staging SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM core.v_staging_vs_day WHERE upload_id = :u AND n > 0);

-- 5 ------------------------------------------------------------------------------------------------------
-- name: review_past_day
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'human_review', 'past_day',
       'Check the admissions table and add the stay by hand if it is real',
       'Patient ' || s.patient_id || ' is new on ' || CAST(s.extract_date AS VARCHAR)
           || ', but later days are already loaded',
       :now
FROM core.daily_staging s
WHERE s.upload_id = :u AND s.disposition IS NULL;

-- name: hold_past_day
UPDATE core.daily_staging SET disposition = 'held' WHERE upload_id = :u AND disposition IS NULL;

-- 6 ------------------------------------------------------------------------------------------------------
-- name: review_already_discharged
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'human_review', 'same_day',
       'Check whether admission ' || a.admission_id || ' was discharged too early',
       'Patient ' || s.patient_id || ' is in the file for ' || CAST(s.extract_date AS VARCHAR)
           || ', but admission ' || a.admission_id || ' already covers that date and is discharged',
       :now
FROM core.daily_staging s
JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NOT NULL
                      AND a.admit_date <= s.extract_date AND a.discharge_date >= s.extract_date
WHERE s.upload_id = :u AND s.disposition IS NULL;

-- name: hold_already_discharged
UPDATE core.daily_staging SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND patient_id IN (SELECT a.patient_id FROM core.admissions a
                     WHERE a.discharge_date IS NOT NULL AND a.admit_date <= :d AND a.discharge_date >= :d);

-- 7 ------------------------------------------------------------------------------------------------------
-- name: review_identity
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), v.upload_id, v.extract_date, v.patient_id,
       CASE WHEN v.n = 1 THEN 'entry_error' ELSE 'human_review' END, 'identity', v.fields,
       v.stored_values, v.incoming_values,
       CASE WHEN v.n = 1
            THEN 'Patient record kept. Likely a typo in ' || v.fields || '; accept to update the patient record instead'
            ELSE 'Patient record kept. 2 or more details differ: check this is the same person' END,
       'Patient ' || v.patient_id || ' differs from the patients table',
       :now
FROM core.v_staging_vs_patient v
WHERE v.upload_id = :u AND v.n > 0;

-- 8 ------------------------------------------------------------------------------------------------------
-- name: insert_new_patients
INSERT INTO core.patients (patient_id, birth_date, sex, region, coverage_type, source_run_id)
SELECT s.patient_id, s.birth_date, s.sex, s.region, s.coverage_type, :run
FROM core.daily_staging s
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.patients p WHERE p.patient_id = s.patient_id);

-- 9 ------------------------------------------------------------------------------------------------------
-- name: review_admission_id_mismatch
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'entry_error', 'admission_id',
       'admission_id', 'admission_id=' || COALESCE(a.admission_id, '(none open)'), 'admission_id=' || s.admission_id,
       'The open admission was used; fix the prefilled admission_id if this patient is someone else',
       'admission_id ' || s.admission_id || ' in the file is not patient ' || s.patient_id || '''s open admission',
       :now
FROM core.daily_staging s
LEFT JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NULL
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND s.admission_id IS NOT NULL AND s.admission_id IS DISTINCT FROM a.admission_id;

-- 10 -----------------------------------------------------------------------------------------------------
-- name: pending_rows
SELECT s.row_num, s.patient_id, s.facility_id, s.admission_type,
       a.admission_id AS open_admission, a.facility_id AS open_facility, a.admit_date AS open_admit
FROM core.daily_staging s
LEFT JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NULL
WHERE s.upload_id = :u AND s.disposition IS NULL
ORDER BY s.row_num;

-- name: next_admission_number
SELECT COALESCE(max(CAST(substr(admission_id, 2) AS INTEGER)), 0) + 1 FROM core.admissions;

-- Last day the admission's patient was in a daily file before :before (NULL for a seeded admission with no
-- daily rows yet; core_rules.py then uses the day before, never earlier than admit_date).
-- name: last_seen
SELECT max(r.extract_date) FROM core.daily_rows r WHERE r.admission_id = :a AND r.extract_date < :before;

-- name: close_admission
UPDATE core.admissions
SET discharge_date = :discharge_date, length_of_stay = :discharge_date - admit_date
WHERE admission_id = :a AND discharge_date IS NULL;

-- name: open_admission
INSERT INTO core.admissions (admission_id, patient_id, facility_id, admit_date, discharge_date, admission_type,
                             length_of_stay, source_run_id)
VALUES (:a, :patient_id, :facility_id, :d, NULL, :admission_type, NULL, :run);

-- name: log_event
INSERT INTO core.admission_events (admission_id, patient_id, facility_id, event, event_date, upload_id, actor, logged_at)
VALUES (:a, :patient_id, :facility_id, :event, :on, :u, :actor, :now);

-- name: insert_daily_row
INSERT INTO core.daily_rows (patient_id, admission_id, birth_date, sex, region, coverage_type, facility_id,
                             admission_type, extract_date, upload_id)
SELECT s.patient_id, :a, s.birth_date, s.sex, s.region, s.coverage_type, s.facility_id, s.admission_type,
       s.extract_date, s.upload_id
FROM core.daily_staging s
WHERE s.upload_id = :u AND s.row_num = :row;

-- name: set_disposition
UPDATE core.daily_staging SET disposition = :disposition WHERE upload_id = :u AND row_num = :row;

-- 11 -----------------------------------------------------------------------------------------------------
-- name: set_upload_status
UPDATE core.day_uploads
SET status = CASE WHEN EXISTS (SELECT 1 FROM core.review_items v WHERE v.upload_id = :u)
                  THEN 'has_errors' ELSE 'applied' END
WHERE upload_id = :u;

-- ---- after the upload: discharge pop-up and review decisions -------------------------------------------
-- name: open_admission_row
SELECT admission_id, patient_id, facility_id, admit_date FROM core.admissions
WHERE admission_id = :a AND discharge_date IS NULL;

-- name: latest_day
SELECT max(extract_date) FROM core.daily_rows;

-- name: get_review
SELECT review_id, upload_id, patient_id, stage, status FROM core.review_items WHERE review_id = :id;

-- name: decide_review
UPDATE core.review_items SET status = :status, decided_by = :actor, decided_at = :now WHERE review_id = :id;

-- name: accept_identity
UPDATE core.patients
SET birth_date = s.birth_date, sex = s.sex, region = s.region, coverage_type = s.coverage_type
FROM core.daily_staging s
WHERE s.upload_id = :u AND s.patient_id = :patient_id AND s.disposition = 'loaded'
  AND core.patients.patient_id = s.patient_id;
