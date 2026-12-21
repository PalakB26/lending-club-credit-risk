-- Stage 5, step 1: test the simple scorecard and compare it with LendingClub's own grading.
--
-- Runs after sql/08_score_loans.sql (generated) has built loan_scores.
--
--   score_validation    Gini and KS for the scorecard and for LendingClub's
--                       grade and sub-grade, on the same loans, per sample
--   score_calibration   predicted against actual bad rate by score decile
--   score_stability     spread of scores in test against training (PSI)
--   score_distribution  loans and bad rate by 20-point score band
--
-- A higher score means a safer loan. LendingClub's grades run the other way
-- (A1 is safest), so each ranker is first turned into a "risk" number where
-- higher always means riskier.


CREATE OR REPLACE VIEW scored AS
SELECT
    s.id,
    s.sample,
    s.is_bad,
    s.score,
    s.predicted_bad_rate,
    b.grade,
    b.sub_grade,
    ascii(b.grade) - 64                                                 AS grade_rank,
    (ascii(b.sub_grade[1]) - 65) * 5 + CAST(b.sub_grade[2] AS INTEGER)  AS sub_grade_rank
FROM loan_scores s
JOIN loans_base b USING (id);


-- ---------------------------------------------------------------------------
-- Gini and KS
--
-- AUC  = chance that a random bad loan is ranked riskier than a random good
--        loan, with ties counting half. Gini = 2 * AUC - 1.
-- KS   = the largest gap between the cumulative share of bad loans and the
--        cumulative share of good loans, moving from riskiest to safest.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE score_validation AS
WITH rankers AS (
    SELECT sample, is_bad, 'Scorecard' AS ranker, -score AS risk FROM scored
    UNION ALL
    SELECT sample, is_bad, 'LendingClub sub-grade', sub_grade_rank FROM scored
    UNION ALL
    SELECT sample, is_bad, 'LendingClub grade', grade_rank FROM scored
),
by_value AS (
    SELECT
        sample,
        ranker,
        risk,
        sum(is_bad)            AS bad,
        count(*) - sum(is_bad) AS good
    FROM rankers
    GROUP BY sample, ranker, risk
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
        riskiest_first AS (PARTITION BY sample, ranker ORDER BY risk DESC),
        whole          AS (PARTITION BY sample, ranker)
),
measures AS (
    SELECT
        sample,
        ranker,
        sum(bad + good)                                              AS loans,
        sum(bad)                                                     AS bad_loans,
        count(*)                                                     AS distinct_values,
        sum(bad * ((total_good - cum_good) + 0.5 * good))
            / (max(total_bad) * max(total_good))                     AS auc,
        max(abs(cum_bad / total_bad - cum_good / total_good))        AS ks
    FROM running
    GROUP BY sample, ranker
),
predicted AS (
    SELECT sample, avg(predicted_bad_rate) AS predicted FROM scored GROUP BY sample
)
SELECT
    m.sample,
    m.ranker,
    m.loans,
    round(100.0 * m.bad_loans / m.loans, 2)                          AS bad_rate_pct,
    CASE WHEN m.ranker = 'Scorecard' THEN round(100.0 * p.predicted, 2) END AS predicted_bad_rate_pct,
    m.distinct_values,
    round(m.auc, 4)                                                  AS auc,
    round(2 * m.auc - 1, 4)                                          AS gini,
    round(m.ks, 4)                                                   AS ks
FROM measures m
JOIN predicted p USING (sample)
ORDER BY m.sample DESC, m.ranker DESC;


-- ---------------------------------------------------------------------------
-- Calibration: ten equal groups per sample, from the lowest scores (decile 1)
-- to the highest (decile 10). A well-calibrated model predicts the bad rate
-- each group actually had.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE score_calibration AS
WITH deciled AS (
    SELECT
        *,
        ntile(10) OVER (PARTITION BY sample ORDER BY score, id) AS decile
    FROM scored
)
SELECT
    sample,
    decile,
    count(*)                                    AS loans,
    min(score)                                  AS lowest_score,
    max(score)                                  AS highest_score,
    round(100.0 * avg(predicted_bad_rate), 2)   AS predicted_bad_rate_pct,
    round(100.0 * avg(is_bad), 2)               AS actual_bad_rate_pct
FROM deciled
GROUP BY sample, decile
ORDER BY sample DESC, decile;


-- ---------------------------------------------------------------------------
-- Stability of the score. The bands are the training deciles of the score,
-- so each holds about 10% of training loans and none is empty on test.
--   psi_term = (test share - train share) * ln(test share / train share)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE score_stability AS
WITH cuts AS (
    -- the nine scores that split the training loans into ten equal groups
    SELECT DISTINCT unnest(quantile_disc(score, [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9])) AS cut
    FROM scored
    WHERE sample = 'train'
),
by_score AS (
    SELECT
        score,
        count(*) FILTER (WHERE sample = 'train') AS loans_train,
        count(*) FILTER (WHERE sample = 'test')  AS loans_test
    FROM scored
    GROUP BY score
),
banded AS (
    SELECT
        *,
        1 + (SELECT count(*) FROM cuts WHERE by_score.score > cuts.cut) AS band
    FROM by_score
),
by_band AS (
    SELECT
        band,
        min(score)       AS lowest_score,
        max(score)       AS highest_score,
        sum(loans_train) AS loans_train,
        sum(loans_test)  AS loans_test
    FROM banded
    GROUP BY band
),
shares AS (
    SELECT
        *,
        loans_train * 1.0 / sum(loans_train) OVER () AS share_train,
        loans_test * 1.0 / sum(loans_test) OVER ()   AS share_test
    FROM by_band
)
SELECT
    band,
    lowest_score,
    highest_score,
    loans_train,
    loans_test,
    round(100.0 * share_train, 2)                             AS share_train_pct,
    round(100.0 * share_test, 2)                              AS share_test_pct,
    (share_test - share_train) * ln(share_test / share_train) AS psi_term
FROM shares
ORDER BY band;


-- ---------------------------------------------------------------------------
-- Score distribution for the dashboard: 20-point bands
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE score_distribution AS
SELECT
    sample,
    CAST(floor(score / 20.0) * 20 AS INTEGER)                               AS score_band_start,
    CAST(floor(score / 20.0) * 20 AS INTEGER) || '-'
        || CAST(floor(score / 20.0) * 20 + 19 AS INTEGER)                   AS score_band,
    count(*)                                                                AS loans,
    round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY sample), 2)   AS share_pct,
    sum(is_bad)                                                             AS bad_loans,
    round(100.0 * avg(is_bad), 2)                                           AS actual_bad_rate_pct,
    round(100.0 * avg(predicted_bad_rate), 2)                               AS predicted_bad_rate_pct
FROM scored
GROUP BY sample, floor(score / 20.0)
ORDER BY sample DESC, score_band_start;
