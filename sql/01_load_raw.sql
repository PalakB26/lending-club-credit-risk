-- Stage 1, step 1: load the raw accepted-loans file exactly as delivered.
--
-- Every column is read as text (all_varchar). The file contains 33 summary
-- lines ("Total amount funded in policy code ...") mixed in with the loans,
-- which would break automatic type detection. Types are cast deliberately in
-- 02_scope.sql, and only for the columns Stage 1 needs.
--
-- raw_path is set by src/run_stage1.py with SET VARIABLE.

CREATE OR REPLACE TABLE raw_accepted AS
SELECT *
FROM read_csv(
    getvariable('raw_path'),
    header = true,
    all_varchar = true
);
