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
--   7  known patient whose details differ from the master      -> entry_error / human_review; row still loads,
--                                                              the patient's record is never overwritten
--   8  new patient_id                                       -> added to patient_master
--   9  admission_id in the file isn't the open admission    -> entry_error review (the real one is used)
--  10  per row (core_rules.py): no open admission -> open one; same facility -> continue it;
--      different facility -> close the old one on the last day seen and open one at the new facility (transfer)
--  11  invariants.sql; then the upload's status
-- Compared fields: birth_date, sex, region, coverage_type, facility_id, admission_type
-- (city is stored but not compared; identity check in 7 uses only birth_date, sex, region, coverage_type).

-- name: same_file_loaded
SELECT count(*) FROM core.day_uploads WHERE extract_date = :d AND sha256 = :sha;

-- name: insert_upload
INSERT INTO core.day_uploads (upload_id, extract_date, file_name, sha256, uploaded_by, uploaded_role, uploaded_at, status, row_count)
VALUES (:u, :d, :file_name, :sha, :actor, :role, :now, :status, :row_count);

-- name: next_upload_id
SELECT nextval('core.upload_seq');

-- name: stage_row
INSERT INTO staged_rows (upload_id, row_num, patient_id, admission_id, birth_date, sex, region, coverage_type,
                                facility_id, admission_type, extract_date, run_date, city)
VALUES (:u, :row, :patient_id, :admission_id, :birth_date, :sex, :region, :coverage_type, :facility_id, :admission_type, :d,
        :run_date, :city);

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
FROM staged_rows s
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.facilities f WHERE f.facility_id = s.facility_id);

-- name: hold_unknown_facility
UPDATE staged_rows SET disposition = 'held'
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
FROM staged_dup_rows d
WHERE d.upload_id = :u AND d.rk = 1 AND d.max_n > 0;

-- name: hold_in_file_duplicates
UPDATE staged_rows SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND patient_id IN (SELECT patient_id FROM staged_dup_rows WHERE upload_id = :u AND max_n > 0);

-- name: drop_identical_copies
UPDATE staged_rows SET disposition = 'duplicate_copy'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM staged_dup_rows WHERE upload_id = :u AND max_n = 0);

-- 4 ------------------------------------------------------------------------------------------------------
-- name: unchanged_same_day
UPDATE staged_rows SET disposition = 'unchanged'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM staged_vs_day WHERE upload_id = :u AND n = 0);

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
FROM staged_vs_day v
WHERE v.upload_id = :u AND v.n > 0;

-- name: hold_same_day
UPDATE staged_rows SET disposition = 'held'
WHERE upload_id = :u AND disposition IS NULL
  AND row_num IN (SELECT row_num FROM staged_vs_day WHERE upload_id = :u AND n > 0);

-- 5 ------------------------------------------------------------------------------------------------------
-- name: review_past_day
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'human_review', 'past_day',
       'Check the admissions table and add the stay by hand if it is real',
       'Patient ' || s.patient_id || ' is new on ' || CAST(s.extract_date AS VARCHAR)
           || ', but later days are already loaded',
       :now
FROM staged_rows s
WHERE s.upload_id = :u AND s.disposition IS NULL;

-- name: hold_past_day
UPDATE staged_rows SET disposition = 'held' WHERE upload_id = :u AND disposition IS NULL;

-- 6 ------------------------------------------------------------------------------------------------------
-- name: review_already_discharged
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'human_review', 'same_day',
       'Check whether admission ' || a.admission_id || ' was discharged too early',
       'Patient ' || s.patient_id || ' is in the file for ' || CAST(s.extract_date AS VARCHAR)
           || ', but admission ' || a.admission_id || ' already covers that date and is discharged',
       :now
FROM staged_rows s
JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NOT NULL
                      AND a.admit_date <= s.extract_date AND a.discharge_date >= s.extract_date
WHERE s.upload_id = :u AND s.disposition IS NULL;

-- name: hold_already_discharged
UPDATE staged_rows SET disposition = 'held'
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
FROM staged_vs_patient v
WHERE v.upload_id = :u AND v.n > 0
  -- raised once per difference: not again while it is open, nor after it was rejected
  AND NOT EXISTS (SELECT 1 FROM core.review_items o
                  WHERE o.stage = 'identity' AND o.status IN ('open', 'rejected')
                    AND o.patient_id = v.patient_id AND o.incoming_values = v.incoming_values);

-- 8 ------------------------------------------------------------------------------------------------------
-- name: insert_new_patients
INSERT INTO core.patient_master (patient_id, birth_date, sex, region, coverage_type, source_run_id)
SELECT s.patient_id, s.birth_date, s.sex, s.region, s.coverage_type, :run
FROM staged_rows s
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.patient_master p WHERE p.patient_id = s.patient_id);

-- 9 ------------------------------------------------------------------------------------------------------
-- name: review_admission_id_mismatch
INSERT INTO core.review_items (review_id, upload_id, extract_date, patient_id, kind, stage, fields_differ,
                               stored_values, incoming_values, suggested_fix, detail, created_at)
SELECT nextval('core.review_seq'), s.upload_id, s.extract_date, s.patient_id, 'entry_error', 'admission_id',
       'admission_id', 'admission_id=' || COALESCE(a.admission_id, '(none open)'), 'admission_id=' || s.admission_id,
       'The open admission was used; fix the prefilled admission_id if this patient is someone else',
       'admission_id ' || s.admission_id || ' in the file is not patient ' || s.patient_id || '''s open admission',
       :now
FROM staged_rows s
LEFT JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NULL
WHERE s.upload_id = :u AND s.disposition IS NULL
  AND s.admission_id IS NOT NULL AND s.admission_id IS DISTINCT FROM a.admission_id;

-- 10 -----------------------------------------------------------------------------------------------------
-- name: pending_rows
SELECT s.row_num, s.patient_id, s.facility_id, s.admission_type,
       a.admission_id AS open_admission, a.facility_id AS open_facility, a.admit_date AS open_admit
FROM staged_rows s
LEFT JOIN core.admissions a ON a.patient_id = s.patient_id AND a.discharge_date IS NULL
WHERE s.upload_id = :u AND s.disposition IS NULL
ORDER BY s.row_num;

-- name: next_admission_number
SELECT COALESCE(max(CAST(substr(admission_id, 2) AS INTEGER)), 0) + 1 FROM core.admissions;

-- The number the released run gave the patient's stay that covers :d, unless another core admission already has it. The
-- gold table's dates are text (YYYY-MM-DD), with discharge_date blank for a stay that is still open.
-- name: released_number
SELECT g.admission_id FROM gold_decision_ready_admissions g
WHERE g.patient_id = :patient_id AND CAST(g.admit_date AS VARCHAR) <= :d
  AND (COALESCE(CAST(g.discharge_date AS VARCHAR), '') = '' OR CAST(g.discharge_date AS VARCHAR) >= :d)
  AND NOT EXISTS (SELECT 1 FROM core.admissions a WHERE a.admission_id = g.admission_id);

-- name: last_released_number
SELECT COALESCE(max(CAST(substr(admission_id, 2) AS INTEGER)), 0) FROM gold_decision_ready_admissions;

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
                             admission_type, extract_date, upload_id, row_num, run_date, city)
SELECT s.patient_id, :a, s.birth_date, s.sex, s.region, s.coverage_type, s.facility_id, s.admission_type,
       s.extract_date, s.upload_id, s.row_num, s.run_date, s.city
FROM staged_rows s
WHERE s.upload_id = :u AND s.row_num = :row;

-- name: set_disposition
UPDATE staged_rows SET disposition = :disposition WHERE upload_id = :u AND row_num = :row;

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
SELECT review_id, upload_id, patient_id, stage, status, kind, extract_date, fields_differ, incoming_values,
       stored_values
FROM core.review_items WHERE review_id = :id;

-- name: decide_review
UPDATE core.review_items SET status = :status, decided_by = :actor, decided_at = :now WHERE review_id = :id;

-- ---- applying an accepted review (core_rules.apply_held_row) ----------------------------------------------
-- name: held_rows
SELECT row_num FROM staged_rows
WHERE upload_id = :u AND patient_id = :patient_id AND disposition = 'held' ORDER BY row_num;

-- name: staged_row
SELECT s.patient_id, s.facility_id, s.admission_type, s.extract_date, s.disposition, u.file_name
FROM staged_rows s JOIN core.day_uploads u ON u.upload_id = s.upload_id
WHERE s.upload_id = :u AND s.row_num = :row;

-- name: insert_patient_row
INSERT INTO core.patient_master (patient_id, birth_date, sex, region, coverage_type, source_run_id)
SELECT s.patient_id, s.birth_date, s.sex, s.region, s.coverage_type, :run
FROM staged_rows s
WHERE s.upload_id = :u AND s.row_num = :row
  AND NOT EXISTS (SELECT 1 FROM core.patient_master p WHERE p.patient_id = s.patient_id);

-- name: patient_from_row
UPDATE core.patient_master
SET birth_date = s.birth_date, sex = s.sex, region = s.region, coverage_type = s.coverage_type
FROM staged_rows s
WHERE s.upload_id = :u AND s.row_num = :row AND core.patient_master.patient_id = s.patient_id;

-- The admission that covers a date for a patient (open or discharged).
-- name: admission_covering
SELECT admission_id, facility_id, admit_date, discharge_date FROM core.admissions
WHERE patient_id = :patient_id AND admit_date <= :d AND (discharge_date IS NULL OR discharge_date >= :d);

-- name: open_admission_for
SELECT admission_id, facility_id, admit_date FROM core.admissions
WHERE patient_id = :patient_id AND discharge_date IS NULL;

-- name: rows_after
SELECT count(*) FROM core.daily_rows WHERE admission_id = :a AND extract_date > :d;

-- name: set_discharge
UPDATE core.admissions
SET discharge_date = :discharge_date, length_of_stay = :discharge_date - admit_date
WHERE admission_id = :a;

-- name: insert_admission
INSERT INTO core.admissions (admission_id, patient_id, facility_id, admit_date, discharge_date, admission_type,
                             length_of_stay, source_run_id)
VALUES (:a, :patient_id, :facility_id, :d, :discharge_date, :admission_type, :los, :run);

-- name: correct_admission
UPDATE core.admissions SET facility_id = :facility_id, admission_type = :admission_type WHERE admission_id = :a;

-- name: daily_row_exists
SELECT count(*) FROM core.daily_rows WHERE extract_date = :d AND patient_id = :patient_id;

-- name: replace_daily_row
UPDATE core.daily_rows
SET admission_id = :a, birth_date = s.birth_date, sex = s.sex, region = s.region, coverage_type = s.coverage_type,
    facility_id = s.facility_id, admission_type = s.admission_type, upload_id = s.upload_id,
    row_num = s.row_num, run_date = s.run_date, city = s.city
FROM staged_rows s
WHERE s.upload_id = :u AND s.row_num = :row
  AND core.daily_rows.extract_date = s.extract_date AND core.daily_rows.patient_id = s.patient_id;

-- The row an accepted one is about to replace, when it came from another day file with the same date: it is still in that
-- file, so it is kept with the held rows.
-- name: keep_replaced_row
INSERT INTO held_rows (file_name, row_num, patient_id, birth_date, sex, region, coverage_type, facility_id, admission_type,
                       extract_date, run_date, city, upload_id, status, reason, held_since)
SELECT o.file_name, r.row_num, r.patient_id, CAST(r.birth_date AS VARCHAR), r.sex, r.region, r.coverage_type, r.facility_id,
       r.admission_type, CAST(r.extract_date AS VARCHAR), r.run_date, r.city, r.upload_id, 'copy', 'replaced by an accepted row', :now
FROM core.daily_rows r
JOIN core.day_uploads o ON o.upload_id = r.upload_id
JOIN core.day_uploads n ON n.upload_id = :u
WHERE r.extract_date = :d AND r.patient_id = :patient_id AND o.file_name <> n.file_name
  AND NOT EXISTS (SELECT 1 FROM held_rows h WHERE h.file_name = o.file_name AND h.row_num = r.row_num);

-- name: patient_latest_day
SELECT max(extract_date) FROM core.daily_rows WHERE patient_id = :patient_id;

-- Open identity reviews a verified coverage change settles (only coverage_type differs, to the verified value).
-- name: coverage_reviews
SELECT review_id FROM core.review_items
WHERE status = 'open' AND stage = 'identity' AND patient_id = :patient_id
  AND fields_differ = 'coverage_type' AND incoming_values = :incoming;

-- ---- decisions that survive a rebuild ----------------------------------------------------------------------
-- name: record_decision
INSERT INTO core.review_decisions (signature, decision, chosen_values, decided_by, decided_at)
VALUES (:signature, :decision, :chosen, :actor, :now)
ON CONFLICT (signature) DO UPDATE SET decision = excluded.decision, chosen_values = excluded.chosen_values,
    decided_by = excluded.decided_by, decided_at = excluded.decided_at;

-- name: get_decision
SELECT decision, chosen_values, decided_by FROM core.review_decisions WHERE signature = :signature;

-- name: upload_reviews
SELECT review_id, extract_date, patient_id, kind, stage, fields_differ, incoming_values
FROM core.review_items WHERE upload_id = :u AND status = 'open' ORDER BY review_id;

-- Same-day changes a reviewer rejected for this day: the values they kept.
-- name: rejected_same_day
SELECT signature, chosen_values FROM core.review_decisions
WHERE decision = 'rejected' AND chosen_values IS NOT NULL AND signature LIKE :prefix;

-- name: staged_values
SELECT row_num, birth_date, sex, region, coverage_type, facility_id, admission_type
FROM staged_rows WHERE upload_id = :u AND patient_id = :patient_id ORDER BY row_num;

-- name: record_discharge_answer
INSERT INTO core.discharge_answers (patient_id, missing_on, answer, answered_by, answered_at)
VALUES (:patient_id, :missing_on, :answer, :actor, :now)
ON CONFLICT (patient_id, missing_on) DO UPDATE SET answer = excluded.answer, answered_by = excluded.answered_by,
    answered_at = excluded.answered_at;

-- name: discharge_answer
SELECT answer FROM core.discharge_answers WHERE patient_id = :patient_id AND missing_on = :missing_on;

-- ---- the stored row behind each staged one (held_rows, engineering/stored_rows.py) -------------------------
-- An accepted row leaves held_rows when core.daily_rows holds exactly what was entered.
-- name: release_loaded
DELETE FROM held_rows WHERE file_name = :file_name AND (upload_id IS NULL OR upload_id = :u)
  AND EXISTS (SELECT 1 FROM staged_rows s
              WHERE s.upload_id = :u AND s.row_num = held_rows.row_num AND s.disposition = 'loaded'
                AND s.patient_id = held_rows.patient_id AND CAST(s.birth_date AS VARCHAR) = held_rows.birth_date
                AND s.sex = held_rows.sex AND s.region = held_rows.region AND s.coverage_type = held_rows.coverage_type
                AND s.facility_id = held_rows.facility_id AND s.admission_type = held_rows.admission_type
                AND CAST(s.extract_date AS VARCHAR) = held_rows.extract_date
                AND s.run_date IS NOT DISTINCT FROM held_rows.run_date
                AND s.city IS NOT DISTINCT FROM held_rows.city);

-- Otherwise (a reviewer kept other values, or a date was written another way) the row as entered stays as a copy.
-- name: keep_as_entered
UPDATE held_rows SET upload_id = :u, status = 'copy', reason = 'accepted with values other than the ones entered',
                     held_since = :now
WHERE file_name = :file_name AND (upload_id IS NULL OR upload_id = :u)
  AND row_num IN (SELECT row_num FROM staged_rows WHERE upload_id = :u AND disposition = 'loaded');

-- Every other one waits there, with why.
-- name: waiting_rows
SELECT s.row_num, s.disposition,
       (SELECT min(CASE WHEN v.kind = 'unknown_facility' THEN v.kind ELSE v.kind || ' (' || v.stage || ')' END)
        FROM core.review_items v
        WHERE v.upload_id = s.upload_id AND v.patient_id = s.patient_id AND v.stage <> 'admission_id') AS reason
FROM staged_rows s WHERE s.upload_id = :u AND s.disposition <> 'loaded' ORDER BY s.row_num;

-- name: mark_waiting
UPDATE held_rows SET upload_id = :u, status = :status, reason = :reason, held_since = :now
WHERE file_name = :file_name AND row_num = :row AND upload_id IS NULL;

-- A file that isn't one of the stored days has no row there yet.
-- name: add_waiting
INSERT INTO held_rows (file_name, row_num, patient_id, birth_date, sex, region, coverage_type, facility_id, admission_type,
                       extract_date, run_date, city, upload_id, status, reason, held_since)
SELECT :file_name, s.row_num, s.patient_id, CAST(s.birth_date AS VARCHAR), s.sex, s.region, s.coverage_type, s.facility_id,
       s.admission_type, CAST(s.extract_date AS VARCHAR), s.run_date, s.city, s.upload_id, :status, :reason, :now
FROM staged_rows s WHERE s.upload_id = :u AND s.row_num = :row;

-- name: upload_held
SELECT h.row_num, h.patient_id, h.birth_date, h.sex, h.region, h.coverage_type, h.facility_id, h.admission_type, h.run_date,
       h.city, u.extract_date
FROM held_rows h JOIN core.day_uploads u ON u.upload_id = h.upload_id
WHERE h.upload_id = :u AND h.status = 'held' ORDER BY h.row_num;
