-- Stage 2, step 2: build the model input table.
--
-- This is a template. src/run_stage2.py fills the placeholder in the SELECT
-- list with one typed expression per column marked use_in_model = yes in
-- config/column_labels.csv. No other raw column can reach this table.
--
-- Rows: the train (2013-2014) and test (2015) samples only. The early
-- sample is left out because many inputs were not recorded before 2012.

CREATE OR REPLACE TABLE model_input AS
SELECT
    id,
    issue_date,
    issue_year,
    sample,
    is_bad,
    {input_columns}
FROM loans_base
WHERE sample IN ('train', 'test');
