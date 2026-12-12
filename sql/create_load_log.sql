-- create_load_log.sql
-- One row per CSV file that was loaded. loader.py runs this automatically.
-- It lets the loader skip files it has already loaded, and shows a history of every load.

CREATE TABLE IF NOT EXISTS load_log (
    load_id        SERIAL PRIMARY KEY,
    file_name      VARCHAR(255) NOT NULL,
    file_hash      CHAR(64)     NOT NULL UNIQUE,  -- SHA-256 of the file contents
    rows_read      INT          NOT NULL,
    rows_loaded    INT          NOT NULL,
    rows_skipped   INT          NOT NULL,         -- already in the database
    rows_rejected  INT          NOT NULL,         -- failed validation
    loaded_at      TIMESTAMP    NOT NULL DEFAULT now()
);
