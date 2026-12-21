-- Stage 4, step 1: the feature table that gets binned.
--
-- Starts from model_input (Stage 2), so only columns approved as known at
-- application can appear here. Every approved input is carried over, with
-- two converted to numbers and three new ones derived from approved inputs:
--
--   earliest_cr_line  ->  credit_history_months  (months from first credit line to issue)
--   emp_length        ->  emp_length_years       (0 = under a year, 10 = ten or more; blank stays missing)
--   loan_to_income_pct          loan amount as % of annual income
--   revol_bal_to_income_pct     revolving balance as % of annual income
--   fico_range_low is carried over unchanged as credit_score for readability
--
-- A zero income would make the ratios infinite, so they are left missing there.

CREATE OR REPLACE TABLE model_features AS
SELECT
    * EXCLUDE (earliest_cr_line, emp_length, fico_range_low),
    fico_range_low                                        AS credit_score,
    date_diff('month', earliest_cr_line, issue_date)      AS credit_history_months,
    CASE
        WHEN emp_length IS NULL THEN NULL
        WHEN emp_length = '< 1 year' THEN 0
        ELSE CAST(regexp_extract(emp_length, '(\d+)', 1) AS INTEGER)
    END                                                   AS emp_length_years,
    CASE WHEN annual_inc > 0 THEN round(100.0 * loan_amnt / annual_inc, 2) END  AS loan_to_income_pct,
    CASE WHEN annual_inc > 0 THEN round(100.0 * revol_bal / annual_inc, 2) END  AS revol_bal_to_income_pct
FROM model_input;
