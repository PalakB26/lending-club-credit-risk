-- Stage 5, step 4: the champion and the simple scorecard, both fitted on all
-- training loans, against LendingClub's grading. Same formulas as
-- sql/09_validate.sql and the same loans for every ranker.
--
-- Runs after sql/11_champion_scorecard.sql (generated) has built champion_scores.

CREATE OR REPLACE TABLE champion_validation AS
WITH rankers AS (
    SELECT s.sample, s.is_bad, 1 AS display_order, 'Champion' AS ranker,
           -c.score AS risk, c.predicted_bad_rate AS predicted
    FROM scored s JOIN champion_scores c USING (id)
    UNION ALL
    SELECT sample, is_bad, 2, 'Simple scorecard', -score, predicted_bad_rate FROM scored
    UNION ALL
    SELECT sample, is_bad, 3, 'LendingClub sub-grade', sub_grade_rank, NULL FROM scored
    UNION ALL
    SELECT sample, is_bad, 4, 'LendingClub grade', grade_rank, NULL FROM scored
),
by_value AS (
    SELECT sample, ranker, risk, sum(is_bad) AS bad, count(*) - sum(is_bad) AS good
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
        2 * sum(bad * ((total_good - cum_good) + 0.5 * good))
            / (max(total_bad) * max(total_good)) - 1                 AS gini,
        max(abs(cum_bad / total_bad - cum_good / total_good))        AS ks
    FROM running
    GROUP BY sample, ranker
),
averages AS (
    SELECT sample, ranker, min(display_order) AS display_order, avg(predicted) AS predicted
    FROM rankers
    GROUP BY sample, ranker
)
SELECT
    m.sample,
    m.ranker,
    m.loans,
    round(100.0 * m.bad_loans / m.loans, 2) AS bad_rate_pct,
    round(100.0 * a.predicted, 2)           AS predicted_bad_rate_pct,
    round(m.gini, 4)                        AS gini,
    round(m.ks, 4)                          AS ks
FROM measures m
JOIN averages a USING (sample, ranker)
ORDER BY m.sample DESC, a.display_order;


-- Calibration of the champion: ten equal groups per sample, lowest scores first.
CREATE OR REPLACE TABLE champion_calibration AS
WITH deciled AS (
    SELECT
        *,
        ntile(10) OVER (PARTITION BY sample ORDER BY score, id) AS decile
    FROM champion_scores
)
SELECT
    sample,
    decile,
    count(*)                                    AS loans,
    round(min(score), 1)                        AS lowest_score,
    round(max(score), 1)                        AS highest_score,
    round(100.0 * avg(predicted_bad_rate), 2)   AS predicted_bad_rate_pct,
    round(100.0 * avg(is_bad), 2)               AS actual_bad_rate_pct
FROM deciled
GROUP BY sample, decile
ORDER BY sample DESC, decile;
