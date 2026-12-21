-- Stage 5, step 2: the contest between candidate models.
--
-- Every candidate was fitted on loans issued January 2013 to September 2014
-- ('fit'). This file measures each one on three sets of loans:
--
--     fit          the loans it was fitted on
--     validation   October to December 2014: used to CHOOSE the champion
--     test         2015: looked at once, after the choice is made
--
-- The champion is the candidate with the highest Gini on validation. The
-- test column then shows whether that choice held up a year later.
--
-- contest_predictions holds one row per loan per candidate, with a "risk"
-- number where higher always means riskier.
--
-- AUC  = chance that a random bad loan is ranked riskier than a random good
--        loan, with ties counting half. Gini = 2 * AUC - 1.
-- KS   = the largest gap between the cumulative shares of bad and good loans,
--        moving from riskiest to safest.

CREATE OR REPLACE TABLE contest_results AS
WITH by_value AS (
    SELECT
        model,
        split,
        risk,
        sum(is_bad)            AS bad,
        count(*) - sum(is_bad) AS good
    FROM contest_predictions
    GROUP BY model, split, risk
),
running AS (
    SELECT
        *,
        sum(bad)  OVER riskiest_first AS cum_bad,
        sum(good) OVER riskiest_first AS cum_good,
        sum(bad)  OVER whole          AS total_bad,
        sum(good) OVER whole          AS total_good
    FROM by_value
    WINDOW
        riskiest_first AS (PARTITION BY model, split ORDER BY risk DESC),
        whole          AS (PARTITION BY model, split)
),
measures AS (
    SELECT
        model,
        split,
        sum(bad + good)                                              AS loans,
        2 * sum(bad * ((total_good - cum_good) + 0.5 * good))
            / (max(total_bad) * max(total_good)) - 1                 AS gini,
        max(abs(cum_bad / total_bad - cum_good / total_good))        AS ks
    FROM running
    GROUP BY model, split
),
wide AS (
    SELECT
        model,
        max(loans) FILTER (WHERE split = 'fit')        AS loans_fit,
        max(loans) FILTER (WHERE split = 'validation') AS loans_validation,
        max(loans) FILTER (WHERE split = 'test')       AS loans_test,
        max(gini) FILTER (WHERE split = 'fit')         AS gini_fit,
        max(gini) FILTER (WHERE split = 'validation')  AS gini_validation,
        max(gini) FILTER (WHERE split = 'test')        AS gini_test,
        max(ks) FILTER (WHERE split = 'validation')    AS ks_validation,
        max(ks) FILTER (WHERE split = 'test')          AS ks_test
    FROM measures
    GROUP BY model
)
SELECT
    rank() OVER (ORDER BY w.gini_validation DESC)      AS validation_rank,
    rank() OVER (ORDER BY w.gini_test DESC)            AS test_rank,
    w.model,
    CASE WHEN rank() OVER (ORDER BY w.gini_validation DESC) = 1 THEN 'Champion' ELSE 'Challenger' END AS role,
    c.inputs,
    c.how_it_explains,
    w.loans_fit,
    w.loans_validation,
    w.loans_test,
    round(w.gini_fit, 4)                               AS gini_fit,
    round(w.gini_validation, 4)                        AS gini_validation,
    round(w.gini_test, 4)                              AS gini_test,
    round(w.ks_validation, 4)                          AS ks_validation,
    round(w.ks_test, 4)                                AS ks_test
FROM wide w
JOIN contest_candidates c USING (model)
ORDER BY validation_rank;
