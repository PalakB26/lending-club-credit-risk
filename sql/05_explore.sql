-- Stage 3: describe the portfolio. One summary table per question.
--
--   1. explore_quarterly                How did volume and bad rate change over time?
--   2. explore_risk_by_characteristic   Where does risk concentrate?
--   3. explore_maturity_bias            Why does the scope end in December 2015?
--   4. explore_money_by_grade / _year   Where is money made and lost?
--   5. explore_mix_shift, explore_stability_index, explore_sample_averages
--                                       How does the test year differ from training?
--
-- Grade, interest rate and the payment columns are used freely here. They are
-- barred from the model's inputs (Stage 2), not from describing the portfolio.
--
-- Profit = payments received - amount funded - collection fees, over the whole
-- life of the loan. It ignores the time value of money.


-- ---------------------------------------------------------------------------
-- 1. Volume and bad rate by issue quarter (all loans in scope, 2007-2015)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_quarterly AS
SELECT
    issue_quarter,
    min(date_trunc('quarter', issue_date))::DATE AS quarter_start,
    min(sample)                                  AS sample,
    count(*)                                     AS loans,
    round(sum(funded_amnt) / 1e6, 2)             AS funded_musd,
    sum(is_bad)                                  AS bad_loans,
    round(100.0 * avg(is_bad), 2)                AS bad_rate_pct
FROM loans_base
GROUP BY issue_quarter
ORDER BY issue_quarter;


-- ---------------------------------------------------------------------------
-- Shared by questions 2 and 5: one row per loan per characteristic, with the
-- loan's band for that characteristic. Train and test loans only (2013-2015).
-- band_order sorts ordered bands; it is NULL where bands have no natural
-- order, and those are sorted by size later.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW loans_long AS
WITH typed AS (
    SELECT
        id,
        sample,
        is_bad,
        grade,
        sub_grade,
        purpose,
        home_ownership,
        emp_length,
        loan_amnt,
        TRY_CAST(fico_range_low AS INTEGER) AS credit_score,
        TRY_CAST(dti AS DOUBLE)             AS dti,
        TRY_CAST(annual_inc AS DOUBLE)      AS annual_inc
    FROM loans_base
    WHERE sample IN ('train', 'test')
)
SELECT id, sample, is_bad, 'Grade' AS characteristic,
       grade AS band,
       ascii(grade) - 64 AS band_order
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Sub-grade',
       sub_grade,
       (ascii(sub_grade[1]) - 65) * 5 + CAST(sub_grade[2] AS INTEGER)
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Loan purpose',
       purpose,
       NULL
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Home ownership',
       home_ownership,
       NULL
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Employment length',
       coalesce(emp_length, 'Not given'),
       CASE
           WHEN emp_length IS NULL THEN 11
           WHEN emp_length = '< 1 year' THEN 0
           ELSE CAST(regexp_extract(emp_length, '(\d+)', 1) AS INTEGER)
       END
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Credit score',
       CASE
           WHEN credit_score < 660 THEN 'Below 660'
           WHEN credit_score >= 780 THEN '780 and above'
           ELSE (660 + 20 * floor((credit_score - 660) / 20))::INTEGER
                || '-' || (679 + 20 * floor((credit_score - 660) / 20))::INTEGER
       END,
       CASE
           WHEN credit_score < 660 THEN -1
           ELSE least(floor((credit_score - 660) / 20), 6)::INTEGER
       END
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Debt-to-income',
       CASE
           WHEN dti IS NULL THEN 'Not given'
           WHEN dti < 10 THEN 'Under 10'
           WHEN dti < 15 THEN '10-15'
           WHEN dti < 20 THEN '15-20'
           WHEN dti < 25 THEN '20-25'
           WHEN dti < 30 THEN '25-30'
           ELSE '30 and above'
       END,
       CASE
           WHEN dti IS NULL THEN 6
           WHEN dti < 10 THEN 0
           WHEN dti < 15 THEN 1
           WHEN dti < 20 THEN 2
           WHEN dti < 25 THEN 3
           WHEN dti < 30 THEN 4
           ELSE 5
       END
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Annual income',
       CASE
           WHEN annual_inc < 40000 THEN 'Under $40k'
           WHEN annual_inc < 60000 THEN '$40k-60k'
           WHEN annual_inc < 80000 THEN '$60k-80k'
           WHEN annual_inc < 120000 THEN '$80k-120k'
           ELSE '$120k and above'
       END,
       CASE
           WHEN annual_inc < 40000 THEN 0
           WHEN annual_inc < 60000 THEN 1
           WHEN annual_inc < 80000 THEN 2
           WHEN annual_inc < 120000 THEN 3
           ELSE 4
       END
FROM typed
UNION ALL
SELECT id, sample, is_bad, 'Loan amount',
       CASE
           WHEN loan_amnt < 5000 THEN 'Under $5k'
           WHEN loan_amnt < 10000 THEN '$5k-10k'
           WHEN loan_amnt < 15000 THEN '$10k-15k'
           WHEN loan_amnt < 20000 THEN '$15k-20k'
           WHEN loan_amnt < 25000 THEN '$20k-25k'
           ELSE '$25k and above'
       END,
       least(floor(loan_amnt / 5000), 5)::INTEGER
FROM typed;


-- ---------------------------------------------------------------------------
-- 2. Bad rate by band, one characteristic at a time (2013-2015)
--    risk_index = band bad rate / overall bad rate (2.0 = twice the average)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_risk_by_characteristic AS
WITH by_band AS (
    SELECT
        characteristic,
        band,
        min(band_order) AS band_order,
        count(*)        AS loans,
        sum(is_bad)     AS bad_loans
    FROM loans_long
    GROUP BY characteristic, band
)
SELECT
    characteristic,
    band,
    coalesce(
        band_order,
        row_number() OVER (PARTITION BY characteristic ORDER BY loans DESC)
    )                                                                      AS band_order,
    loans,
    round(100.0 * loans / sum(loans) OVER (PARTITION BY characteristic), 2) AS share_pct,
    bad_loans,
    round(100.0 * bad_loans / loans, 2)                                    AS bad_rate_pct,
    round(
        (bad_loans * 1.0 / loans)
        / (sum(bad_loans) OVER (PARTITION BY characteristic) * 1.0
           / sum(loans) OVER (PARTITION BY characteristic)),
        2
    )                                                                      AS risk_index
FROM by_band
ORDER BY characteristic, band_order;


-- ---------------------------------------------------------------------------
-- 3. Maturity bias: every 36-month loan in the raw file, 2007-2018.
--    Loans still open cannot be judged yet. Defaults happen early and good
--    loans only close at the end, so among the closed loans of a young year
--    the bad ones are over-represented.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_maturity_bias AS
WITH loans AS (
    SELECT
        year(strptime(issue_d, '%b-%Y')) AS issue_year,
        loan_status
    FROM raw_accepted
    WHERE TRY_CAST(id AS BIGINT) IS NOT NULL
      AND trim(term) = '36 months'
      AND loan_status NOT LIKE 'Does not meet the credit policy%'
),
by_year AS (
    SELECT
        issue_year,
        count(*)                                                      AS loans,
        count(*) FILTER (WHERE loan_status = 'Fully Paid')             AS fully_paid,
        count(*) FILTER (WHERE loan_status = 'Charged Off')            AS charged_off,
        count(*) FILTER (WHERE loan_status NOT IN ('Fully Paid', 'Charged Off')) AS still_open
    FROM loans
    GROUP BY issue_year
)
SELECT
    issue_year,
    issue_year <= 2015                                           AS in_scope,
    loans,
    fully_paid,
    charged_off,
    still_open,
    round(100.0 * still_open / loans, 2)                         AS open_share_pct,
    round(100.0 * charged_off / (charged_off + fully_paid), 2)   AS apparent_bad_rate_pct
FROM by_year
ORDER BY issue_year;


-- ---------------------------------------------------------------------------
-- 4. Money by grade (2013-2015) and by issue year (2007-2015)
--    The average interest rate is weighted by the amount funded.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_money_by_grade AS
SELECT
    grade,
    count(*)                                                        AS loans,
    round(100.0 * avg(is_bad), 2)                                   AS bad_rate_pct,
    round(sum(CAST(int_rate AS DOUBLE) * funded_amnt) / sum(funded_amnt), 2) AS avg_int_rate_pct,
    round(sum(funded_amnt) / 1e6, 2)                                AS funded_musd,
    round(sum(total_pymnt) / 1e6, 2)                                AS received_musd,
    round(sum(collection_recovery_fee) / 1e6, 2)                    AS collection_fees_musd,
    round(sum(total_pymnt - funded_amnt - collection_recovery_fee) / 1e6, 2) AS profit_musd,
    round(100.0 * sum(total_pymnt - funded_amnt - collection_recovery_fee)
          / sum(funded_amnt), 2)                                    AS return_pct
FROM loans_base
WHERE sample IN ('train', 'test')
GROUP BY grade
ORDER BY grade;

CREATE OR REPLACE TABLE explore_money_by_year AS
SELECT
    issue_year,
    min(sample)                                                     AS sample,
    count(*)                                                        AS loans,
    round(100.0 * avg(is_bad), 2)                                   AS bad_rate_pct,
    round(sum(CAST(int_rate AS DOUBLE) * funded_amnt) / sum(funded_amnt), 2) AS avg_int_rate_pct,
    round(sum(funded_amnt) / 1e6, 2)                                AS funded_musd,
    round(sum(total_pymnt) / 1e6, 2)                                AS received_musd,
    round(sum(collection_recovery_fee) / 1e6, 2)                    AS collection_fees_musd,
    round(sum(total_pymnt - funded_amnt - collection_recovery_fee) / 1e6, 2) AS profit_musd,
    round(100.0 * sum(total_pymnt - funded_amnt - collection_recovery_fee)
          / sum(funded_amnt), 2)                                    AS return_pct
FROM loans_base
GROUP BY issue_year
ORDER BY issue_year;


-- ---------------------------------------------------------------------------
-- 5a. Mix shift between training (2013-2014) and test (2015)
--
--     A band holding under 0.5% of loans in either sample is merged into
--     'Other and rare' before shares are calculated, so no band is empty in
--     one sample. LendingClub's own 'other' purpose joins the same group.
--     bands_merged lists what went into it.
--
--     If the merged group still has fewer than 30 loans in either sample it
--     is too small to measure and is left out (for example, 2 loans with no
--     debt-to-income value). explore_stability_index reports how many loans
--     were left out.
--
--     psi_term = (test share - train share) * ln(test share / train share)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_mix_shift AS
WITH by_band AS (
    SELECT
        characteristic,
        band,
        min(band_order)                          AS band_order,
        count(*) FILTER (WHERE sample = 'train') AS loans_train,
        count(*) FILTER (WHERE sample = 'test')  AS loans_test
    FROM loans_long
    WHERE characteristic <> 'Sub-grade'
    GROUP BY characteristic, band
),
flagged AS (
    SELECT
        *,
        least(
            loans_train * 1.0 / sum(loans_train) OVER (PARTITION BY characteristic),
            loans_test * 1.0 / sum(loans_test) OVER (PARTITION BY characteristic)
        ) < 0.005 OR lower(band) = 'other' AS is_merged
    FROM by_band
),
merged AS (
    SELECT
        characteristic,
        CASE WHEN is_merged THEN 'Other and rare' ELSE band END             AS band,
        CASE WHEN is_merged THEN 999 ELSE min(band_order) END               AS band_order,
        CASE WHEN is_merged THEN string_agg(band, ', ' ORDER BY loans_train DESC) END AS bands_merged,
        sum(loans_train)                                                    AS loans_train,
        sum(loans_test)                                                     AS loans_test
    FROM flagged
    GROUP BY characteristic, is_merged, CASE WHEN is_merged THEN 'Other and rare' ELSE band END
),
measurable AS (
    SELECT *
    FROM merged
    WHERE NOT (band = 'Other and rare' AND least(loans_train, loans_test) < 30)
),
shares AS (
    SELECT
        *,
        loans_train * 1.0 / sum(loans_train) OVER (PARTITION BY characteristic) AS share_train,
        loans_test * 1.0 / sum(loans_test) OVER (PARTITION BY characteristic)   AS share_test
    FROM measurable
)
SELECT
    characteristic,
    band,
    coalesce(
        band_order,
        row_number() OVER (PARTITION BY characteristic ORDER BY loans_train DESC)
    )                                                                AS band_order,
    bands_merged,
    loans_train,
    loans_test,
    round(100.0 * share_train, 2)                                    AS share_train_pct,
    round(100.0 * share_test, 2)                                     AS share_test_pct,
    round(100.0 * (share_test - share_train), 2)                     AS shift_pp,
    (share_test - share_train) * ln(share_test / share_train)        AS psi_term
FROM shares
ORDER BY characteristic, band_order;


-- ---------------------------------------------------------------------------
-- 5b. Population stability index per characteristic (sum of the psi terms)
--     Convention: under 0.10 little shift, 0.10-0.25 moderate, above 0.25 large
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_stability_index AS
SELECT
    characteristic,
    count(*)                 AS bands,
    round(sum(psi_term), 4)  AS psi,
    CASE
        WHEN sum(psi_term) < 0.10 THEN 'Little shift'
        WHEN sum(psi_term) <= 0.25 THEN 'Moderate shift'
        ELSE 'Large shift'
    END                      AS reading,
    (SELECT count(*) FROM loans_base WHERE sample IN ('train', 'test'))
        - sum(loans_train + loans_test) AS loans_left_out
FROM explore_mix_shift
GROUP BY characteristic
ORDER BY psi DESC;


-- ---------------------------------------------------------------------------
-- 5c. Plain averages per sample
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE explore_sample_averages AS
SELECT
    sample,
    count(*)                                              AS loans,
    round(100.0 * avg(is_bad), 2)                         AS bad_rate_pct,
    round(avg(TRY_CAST(fico_range_low AS DOUBLE)), 1)     AS avg_credit_score,
    round(median(TRY_CAST(dti AS DOUBLE)), 2)             AS median_dti,
    round(median(TRY_CAST(annual_inc AS DOUBLE)), 0)      AS median_annual_income,
    round(avg(loan_amnt), 0)                              AS avg_loan_amount,
    round(avg(CAST(int_rate AS DOUBLE)), 2)               AS avg_int_rate_pct
FROM loans_base
WHERE sample IN ('train', 'test')
GROUP BY sample
ORDER BY sample DESC;
