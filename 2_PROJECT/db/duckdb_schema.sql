-- Core hospital schema, DuckDB version. Same tables and columns as postgres_schema.sql.
-- DuckDB has no partial indexes, EXCLUDE constraints, roles or ON DELETE clauses, so:
--   one open admission per patient, no overlapping stays  -> checked by invariants.sql after every ingest
--   a referenced facility can't be deleted                -> DuckDB's FKs already refuse the delete
--   admin-only facility changes                           -> enforced by engineering/core_rules.py
--   admission IDs                                         -> next A### from the highest existing ID (core_rules.py)
-- Apply with:  uv run python 2_PROJECT/engineering/db_init.py   (DB_BACKEND=duckdb)
CREATE SCHEMA IF NOT EXISTS core;

CREATE SEQUENCE IF NOT EXISTS core.upload_seq START 1;
CREATE SEQUENCE IF NOT EXISTS core.review_seq START 1;

CREATE TABLE IF NOT EXISTS core.facilities (
    facility_id    VARCHAR PRIMARY KEY CHECK (regexp_full_match(facility_id, 'F[0-9]{3,}')),
    facility_name  TEXT    NOT NULL UNIQUE CHECK (trim(facility_name) <> ''),
    source_run_id  VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS core.patients (
    patient_id     VARCHAR PRIMARY KEY CHECK (regexp_full_match(patient_id, 'P[0-9]{3,}')),
    birth_date     DATE    NOT NULL,   -- not in the future: checked by core_rules.py (DuckDB CHECKs can't use CURRENT_DATE)
    sex            TEXT    NOT NULL CHECK (sex IN ('M', 'F')),
    region         TEXT    NOT NULL CHECK (trim(region) <> ''),
    coverage_type  TEXT    NOT NULL CHECK (trim(coverage_type) <> ''),
    source_run_id  VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS core.admissions (
    admission_id    VARCHAR PRIMARY KEY CHECK (regexp_full_match(admission_id, 'A[0-9]{3,}')),
    patient_id      VARCHAR NOT NULL REFERENCES core.patients (patient_id),
    facility_id     VARCHAR NOT NULL REFERENCES core.facilities (facility_id),
    admit_date      DATE    NOT NULL,
    discharge_date  DATE,
    admission_type  TEXT    NOT NULL CHECK (trim(admission_type) <> ''),
    length_of_stay  INTEGER,
    source_run_id   VARCHAR NOT NULL,
    CONSTRAINT discharge_after_admit CHECK (discharge_date IS NULL OR discharge_date >= admit_date),
    CONSTRAINT length_of_stay_matches CHECK (
        (discharge_date IS NULL AND length_of_stay IS NULL)
        OR length_of_stay = discharge_date - admit_date)
);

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

CREATE TABLE IF NOT EXISTS core.daily_staging (
    upload_id       INTEGER NOT NULL REFERENCES core.day_uploads (upload_id),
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
    disposition     VARCHAR CHECK (disposition IN ('loaded', 'unchanged', 'held', 'duplicate_copy')),
    PRIMARY KEY (upload_id, row_num)
);

CREATE TABLE IF NOT EXISTS core.daily_rows (
    patient_id      VARCHAR NOT NULL REFERENCES core.patients (patient_id),
    admission_id    VARCHAR NOT NULL REFERENCES core.admissions (admission_id),
    birth_date      DATE    NOT NULL,
    sex             TEXT    NOT NULL CHECK (sex IN ('M', 'F')),
    region          TEXT    NOT NULL,
    coverage_type   TEXT    NOT NULL,
    facility_id     VARCHAR NOT NULL REFERENCES core.facilities (facility_id),
    admission_type  TEXT    NOT NULL,
    extract_date    DATE    NOT NULL,
    upload_id       INTEGER NOT NULL REFERENCES core.day_uploads (upload_id),
    PRIMARY KEY (extract_date, patient_id)
);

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
