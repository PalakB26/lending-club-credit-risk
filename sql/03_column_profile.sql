-- Stage 2, step 1: profile one column of loans_base on the modelling samples.
--
-- This is a template. src/run_stage2.py runs it once per column, filling the
-- placeholder with a column name taken from the base table itself.
--
-- gini_alone measures how well the column, on its own, separates bad loans
-- from good ones in the training sample (0 = useless, 1 = perfect). It is
-- 2 * AUC - 1, with AUC from the rank-sum of the bad loans and tied values
-- given their average rank. Columns recorded after issue score far above any
-- genuine application field, which is how leaks show up.

WITH vals AS (
    SELECT
        sample,
        is_bad,
        "{column}"                    AS raw_value,
        TRY_CAST("{column}" AS DOUBLE) AS num_value
    FROM loans_base
    WHERE sample IN ('train', 'test')
),
ranked AS (
    SELECT
        is_bad,
        rank() OVER (ORDER BY num_value)
            + (count(*) OVER (PARTITION BY num_value) - 1) / 2.0 AS avg_rank
    FROM vals
    WHERE sample = 'train'
      AND num_value IS NOT NULL
),
rank_sums AS (
    SELECT
        count(*)                                      AS n,
        sum(is_bad)                                   AS n_bad,
        sum(CASE WHEN is_bad = 1 THEN avg_rank END)   AS rank_sum_bad
    FROM ranked
)
SELECT
    round(100.0 * count(raw_value) FILTER (WHERE sample = 'train')
          / count(*) FILTER (WHERE sample = 'train'), 1)            AS fill_pct_train,
    round(100.0 * count(raw_value) FILTER (WHERE sample = 'test')
          / count(*) FILTER (WHERE sample = 'test'), 1)             AS fill_pct_test,
    count(DISTINCT raw_value)                                       AS n_distinct,
    count(raw_value) - count(num_value)                             AS n_not_numeric,
    (
        SELECT CASE
            WHEN n_bad > 0 AND n > n_bad THEN
                round(abs(2 * (rank_sum_bad - n_bad * (n_bad + 1) / 2.0)
                              / (n_bad * (n - n_bad)) - 1), 3)
        END
        FROM rank_sums
    )                                                               AS gini_alone
FROM vals;
