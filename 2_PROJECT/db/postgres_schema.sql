-- Core hospital schema, Postgres version. Same tables and columns as duckdb_schema.sql, plus the rules only
-- Postgres can enforce in the database: one open admission per patient (partial unique index), no overlapping
-- stays (EXCLUDE), and admin-only facility changes (roles). On DuckDB those run as queries in invariants.sql.
-- Apply with:  uv run python 2_PROJECT/engineering/db_init.py   (DB_BACKEND=postgres)
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE SCHEMA IF NOT EXISTS core;

CREATE SEQUENCE IF NOT EXISTS core.upload_seq START 1;
CREATE SEQUENCE IF NOT EXISTS core.review_seq START 1;

-- Facilities: set up once by the admin, changed rarely. A facility any admission or daily row points at
-- can't be deleted (RESTRICT); rename it instead.
CREATE TABLE IF NOT EXISTS core.facilities (
    facility_id    VARCHAR PRIMARY KEY CHECK (facility_id ~ '^F[0-9]{3,}$'),
    facility_name  TEXT    NOT NULL UNIQUE CHECK (btrim(facility_name) <> ''),
    source_run_id  VARCHAR NOT NULL
);

-- The master patient table: one row per patient with everything about them.
--   birth_date .. coverage_type   the trusted record. New patients are added from the daily file; existing ones are never
--                                 overwritten by an upload (differences go to review_items)
--   city                          the last one entered for them (optional, never held for review when it changes)
--   the rest                      worked out from the admissions, the accepted daily rows, the flags and the coverage
--                                 cases by engineering/patient_master.py, whenever one of those changes
-- length of stay counts the way admissions does: total_days_in_hospital is the sum of each stay's length, a stay still
-- open counted up to the last day seen. coverage_history is a JSON list of {coverage_type, from, to}.
CREATE TABLE IF NOT EXISTS core.patient_master (
    patient_id     VARCHAR PRIMARY KEY CHECK (patient_id ~ '^P[0-9]{3,}$'),
    birth_date     DATE    NOT NULL CHECK (birth_date <= CURRENT_DATE),
    sex            TEXT    NOT NULL CHECK (sex IN ('M', 'F')),
    region         TEXT    NOT NULL CHECK (region IN ('Northeast', 'South', 'Midwest', 'West')),
    coverage_type  TEXT    NOT NULL CHECK (coverage_type IN ('Medicare', 'Medicaid', 'Commercial')),
    coverage_since         DATE,
    coverage_history       TEXT,
    in_hospital            BOOLEAN,
    current_facility_id    VARCHAR,
    current_admission_id   VARCHAR,
    first_admit_date       DATE,
    last_admit_date        DATE,
    last_discharge_date    DATE,
    total_admissions       INTEGER,
    total_days_in_hospital INTEGER,
    last_seen_on           DATE,
    open_flags             INTEGER,
    last_coverage_case     VARCHAR,
    source_run_id  VARCHAR NOT NULL,
    updated_at     TIMESTAMP,
    city           VARCHAR
);

-- Admissions: one stay at one facility. discharge_date NULL = still admitted. A transfer closes one
-- admission and opens another at the new facility.
CREATE TABLE IF NOT EXISTS core.admissions (
    admission_id    VARCHAR PRIMARY KEY CHECK (admission_id ~ '^A[0-9]{3,}$'),
    patient_id      VARCHAR NOT NULL REFERENCES core.patient_master (patient_id) ON DELETE RESTRICT,
    facility_id     VARCHAR NOT NULL REFERENCES core.facilities (facility_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    admit_date      DATE    NOT NULL,
    discharge_date  DATE,
    admission_type  TEXT    NOT NULL CHECK (admission_type IN ('Elective', 'Emergency', 'Urgent')),
    length_of_stay  INTEGER,
    source_run_id   VARCHAR NOT NULL,
    CONSTRAINT discharge_after_admit CHECK (discharge_date IS NULL OR discharge_date >= admit_date),
    CONSTRAINT length_of_stay_matches CHECK (
        (discharge_date IS NULL AND length_of_stay IS NULL)
        OR length_of_stay = discharge_date - admit_date),
    CONSTRAINT no_overlapping_stays EXCLUDE USING gist (
        patient_id WITH =, daterange(admit_date, discharge_date, '[]') WITH &&)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_admission
    ON core.admissions (patient_id) WHERE discharge_date IS NULL;
CREATE INDEX IF NOT EXISTS admissions_facility ON core.admissions (facility_id) WHERE discharge_date IS NULL;

-- One row per upload of a daily CSV (several uploads can share an extract_date).
CREATE TABLE IF NOT EXISTS core.day_uploads (
    upload_id      INTEGER PRIMARY KEY,
    extract_date   DATE      NOT NULL,
    file_name      VARCHAR   NOT NULL,
    sha256         VARCHAR   NOT NULL,
    uploaded_by    VARCHAR   NOT NULL,
    uploaded_role  VARCHAR   NOT NULL,
    uploaded_at    TIMESTAMP NOT NULL,
    status         VARCHAR   NOT NULL CHECK (status IN ('applied', 'no_change', 'has_errors')),
    row_count      INTEGER   NOT NULL
);

-- The accepted daily CSV: one row per patient per day.
CREATE TABLE IF NOT EXISTS core.daily_rows (
    patient_id      VARCHAR NOT NULL REFERENCES core.patient_master (patient_id) DEFERRABLE INITIALLY DEFERRED,
    admission_id    VARCHAR NOT NULL REFERENCES core.admissions (admission_id) DEFERRABLE INITIALLY DEFERRED,
    birth_date      DATE    NOT NULL,
    sex             TEXT    NOT NULL CHECK (sex IN ('M', 'F')),
    region          TEXT    NOT NULL CHECK (region IN ('Northeast', 'South', 'Midwest', 'West')),
    coverage_type   TEXT    NOT NULL CHECK (coverage_type IN ('Medicare', 'Medicaid', 'Commercial')),
    facility_id     VARCHAR NOT NULL REFERENCES core.facilities (facility_id) ON DELETE RESTRICT,
    admission_type  TEXT    NOT NULL CHECK (admission_type IN ('Elective', 'Emergency', 'Urgent')),
    extract_date    DATE    NOT NULL,
    upload_id       INTEGER NOT NULL REFERENCES core.day_uploads (upload_id),
    row_num         INTEGER NOT NULL,   -- its place in the day's file
    run_date        VARCHAR,            -- when it was entered (daily_inputs.RUN_DATE)
    city            VARCHAR DEFAULT '', -- optional: blank when it wasn't entered
    PRIMARY KEY (extract_date, patient_id)
);
CREATE INDEX IF NOT EXISTS daily_rows_patient ON core.daily_rows (patient_id, extract_date);

-- Movement log: when patients arrive, transfer and leave.
CREATE TABLE IF NOT EXISTS core.admission_events (
    admission_id  VARCHAR   NOT NULL REFERENCES core.admissions (admission_id),
    patient_id    VARCHAR   NOT NULL,
    facility_id   VARCHAR   NOT NULL,
    event         VARCHAR   NOT NULL CHECK (event IN ('admitted', 'discharged', 'transferred_out', 'transferred_in')),
    event_date    DATE      NOT NULL,
    upload_id     INTEGER,
    actor         VARCHAR   NOT NULL,
    logged_at     TIMESTAMP NOT NULL
);

-- Everything a person has to look at. stage says which check raised it.
CREATE TABLE IF NOT EXISTS core.review_items (
    review_id        INTEGER PRIMARY KEY,
    upload_id        INTEGER,
    extract_date     DATE,
    patient_id       VARCHAR,
    kind             VARCHAR NOT NULL CHECK (kind IN ('unknown_facility', 'invalid_row', 'entry_error',
                                                      'human_review', 'missing_from_day')),
    stage            VARCHAR NOT NULL CHECK (stage IN ('row_check', 'in_file', 'same_day', 'past_day',
                                                       'identity', 'admission_id', 'discharge')),
    fields_differ    VARCHAR,
    stored_values    VARCHAR,
    incoming_values  VARCHAR,
    suggested_fix    VARCHAR,
    detail           VARCHAR,
    status           VARCHAR NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'accepted', 'rejected')),
    created_at       TIMESTAMP NOT NULL,
    decided_by       VARCHAR,
    decided_at       TIMESTAMP
);
CREATE INDEX IF NOT EXISTS review_open ON core.review_items (extract_date, patient_id) WHERE status = 'open';

-- Decisions on review items, kept by what the review was about (not its id), so a rebuild from the stored days
-- (db_init.build) re-applies them: signature = extract_date|patient_id|kind|stage|fields_differ|incoming_values.
-- chosen_values: for a duplicate, the copy that was used; for a rejected same-day change, the values kept.
CREATE TABLE IF NOT EXISTS core.review_decisions (
    signature      VARCHAR   PRIMARY KEY,
    decision       VARCHAR   NOT NULL CHECK (decision IN ('accepted', 'rejected')),
    chosen_values  VARCHAR,
    decided_by     VARCHAR   NOT NULL,
    decided_at     TIMESTAMP NOT NULL
);

-- Answers to "were these patients discharged?", which rebuilds use instead of discharging automatically.
CREATE TABLE IF NOT EXISTS core.discharge_answers (
    patient_id   VARCHAR   NOT NULL,
    missing_on   DATE      NOT NULL,
    answer       VARCHAR   NOT NULL CHECK (answer IN ('discharged', 'still_admitted')),
    answered_by  VARCHAR   NOT NULL,
    answered_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (patient_id, missing_on)
);

-- Roles: only app_admin may change facilities. Staff (receptionists) upload days and read everything.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_admin') THEN CREATE ROLE app_admin NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_staff') THEN CREATE ROLE app_staff NOLOGIN; END IF;
END $$;
GRANT USAGE ON SCHEMA core TO app_admin, app_staff;
GRANT SELECT ON ALL TABLES IN SCHEMA core TO app_staff;
GRANT INSERT, UPDATE ON core.patient_master, core.admissions, core.day_uploads, core.daily_rows,
    core.admission_events, core.review_items, core.review_decisions, core.discharge_answers TO app_staff;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA core TO app_admin, app_staff;
GRANT ALL ON ALL TABLES IN SCHEMA core TO app_admin;
