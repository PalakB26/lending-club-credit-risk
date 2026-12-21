-- Stage 1, step 2: apply the scope filters one at a time, record the row
-- count after each, and build the base loan table.
--
-- Each filter is its own view built on the previous one, so the waterfall
-- and the final table cannot disagree.

-- 1. Drop the 33 summary lines. Real loans have a numeric id.
CREATE OR REPLACE TEMP VIEW scope_1_loans AS
SELECT *
FROM raw_accepted
WHERE TRY_CAST(id AS BIGINT) IS NOT NULL;

-- 2. Keep 36-month loans. The raw value has a leading space (' 36 months').
CREATE OR REPLACE TEMP VIEW scope_2_term36 AS
SELECT *
FROM scope_1_loans
WHERE trim(term) = '36 months';

-- 3. Keep loans issued 2007-2015. The data snapshot runs to early 2019, so a
--    36-month loan issued by December 2015 has had time to finish.
CREATE OR REPLACE TEMP VIEW scope_3_issued_2007_2015 AS
SELECT *
FROM scope_2_term36
WHERE year(strptime(issue_d, '%b-%Y')) BETWEEN 2007 AND 2015;

-- 4. Drop loans approved outside LendingClub's later credit policy
--    (all issued 2007-2010).
CREATE OR REPLACE TEMP VIEW scope_4_within_policy AS
SELECT *
FROM scope_3_issued_2007_2015
WHERE loan_status NOT LIKE 'Does not meet the credit policy%';

-- 5. Keep loans with a final outcome. The few still open (Current, In Grace
--    Period, Late) are mostly from Oct-Dec 2015.
CREATE OR REPLACE TEMP VIEW scope_5_closed AS
SELECT *
FROM scope_4_within_policy
WHERE loan_status IN ('Fully Paid', 'Charged Off');


-- Row-count waterfall.
CREATE OR REPLACE TABLE scope_waterfall AS
WITH counts AS (
    SELECT 0 AS step, 'Raw file' AS filter,
           (SELECT count(*) FROM raw_accepted) AS rows_left
    UNION ALL
    SELECT 1, 'Drop summary rows (non-numeric id)',
           (SELECT count(*) FROM scope_1_loans)
    UNION ALL
    SELECT 2, 'Keep 36-month loans',
           (SELECT count(*) FROM scope_2_term36)
    UNION ALL
    SELECT 3, 'Keep issue years 2007-2015',
           (SELECT count(*) FROM scope_3_issued_2007_2015)
    UNION ALL
    SELECT 4, 'Drop policy-exception loans',
           (SELECT count(*) FROM scope_4_within_policy)
    UNION ALL
    SELECT 5, 'Drop loans still open',
           (SELECT count(*) FROM scope_5_closed)
)
SELECT
    step,
    filter,
    rows_left,
    lag(rows_left) OVER (ORDER BY step) - rows_left AS rows_dropped
FROM counts
ORDER BY step;


-- Base loan table: one row per in-scope loan.
-- Derived columns come first, then all 151 original columns. The id and the
-- money fields are cast to numbers in place; every other original column
-- stays as text until the leakage audit (Stage 2) decides which ones survive.
CREATE OR REPLACE TABLE loans_base AS
WITH dated AS (
    SELECT
        *,
        CAST(strptime(issue_d, '%b-%Y') AS DATE) AS issue_date
    FROM scope_5_closed
)
SELECT
    issue_date,
    year(issue_date)                                        AS issue_year,
    year(issue_date) || '-Q' || quarter(issue_date)         AS issue_quarter,
    CAST(regexp_extract(term, '(\d+)', 1) AS INTEGER)       AS term_months,
    CASE WHEN loan_status = 'Charged Off' THEN 1 ELSE 0 END AS is_bad,
    -- Sample labels. Many of the strongest credit-bureau fields were only
    -- recorded from 2012 (complete from October 2012), so the scorecard is
    -- trained on 2013-2014 and tested on 2015. Loans from 2007-2012 are kept
    -- for history charts only.
    CASE
        WHEN year(issue_date) <= 2012 THEN 'early'
        WHEN year(issue_date) <= 2014 THEN 'train'
        ELSE 'test'
    END                                                     AS sample,
    * EXCLUDE (issue_date)
      REPLACE (
        CAST(id AS BIGINT)                      AS id,
        CAST(loan_amnt AS DOUBLE)               AS loan_amnt,
        CAST(funded_amnt AS DOUBLE)             AS funded_amnt,
        CAST(total_pymnt AS DOUBLE)             AS total_pymnt,
        CAST(total_rec_prncp AS DOUBLE)         AS total_rec_prncp,
        CAST(total_rec_int AS DOUBLE)           AS total_rec_int,
        CAST(total_rec_late_fee AS DOUBLE)      AS total_rec_late_fee,
        CAST(recoveries AS DOUBLE)              AS recoveries,
        CAST(collection_recovery_fee AS DOUBLE) AS collection_recovery_fee
      )
FROM dated;
