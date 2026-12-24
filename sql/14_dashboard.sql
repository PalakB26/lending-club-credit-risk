-- Stage 7: the tables behind the Power BI dashboard.
--
-- No new analysis. The Stage 6 loan table is summarised to a small star
-- schema that Power BI can load in a second and that is small enough to keep
-- in Git:
--
--   dash_fact_loans   loans, money and outcomes, one row per
--                     issue quarter x grade x champion score point x outcome
--   dash_dim_score    one row per champion score point: its 5-point band and
--                     the decision each Stage 6 analysis gives it
--   dash_dim_quarter  one row per issue quarter: year and sample
--
-- Because the fact table keeps every score point, the dashboard can move the
-- cut-off with a slider and reprice the policy exactly, not approximately.
-- Because it keeps money_years, it can do the same for the cost of funds.
--
-- Three small reference tables carry results that cannot be recomputed from
-- the fact table: the ranking measures, the other rankings' policies and the
-- champion's points table.

-- 1. The fact table.
CREATE OR REPLACE TABLE dash_fact_loans AS
SELECT
    l.issue_quarter,
    l.grade,
    CAST(floor(l.champion_score) AS INTEGER)            AS score,
    CASE WHEN l.is_bad = 1 THEN 'Bad' ELSE 'Good' END   AS outcome,
    count(*)                                            AS loans,
    round(sum(l.funded_amnt), 2)                        AS amount_lent,
    round(sum(l.profit), 2)                             AS profit,
    round(sum(l.money_years), 2)                        AS money_years,
    -- Divide by amount_lent for the average interest rate, weighted by loan size.
    round(sum(l.int_rate_pct * l.funded_amnt), 2)       AS interest_weight,
    -- Divide by loans for the bad rate the champion predicted.
    round(sum(c.predicted_bad_rate), 4)                 AS predicted_bad
FROM policy_loans l
JOIN champion_scores c USING (id)
GROUP BY l.issue_quarter, l.grade, CAST(floor(l.champion_score) AS INTEGER), l.is_bad
ORDER BY l.issue_quarter, l.grade, score, outcome;

-- 2. Score points. Every whole score in the range gets a row, including the
--    few with no loans, so the cut-off slider has no gaps. Bands are the
--    Stage 6 bands: 5 points wide, starting at the with-cost-of-funds cut-off.
CREATE OR REPLACE TABLE dash_dim_score AS
WITH cutoffs AS (
    SELECT
        CAST(max(value) FILTER (WHERE name = 'cutoff_profit_only')  AS INTEGER) AS profit_only,
        CAST(max(value) FILTER (WHERE name = 'cutoff_with_funding') AS INTEGER) AS with_funding
    FROM policy_assumptions
),
points AS (
    SELECT unnest(generate_series(
        (SELECT min(score) FROM dash_fact_loans),
        (SELECT max(score) FROM dash_fact_loans))) AS score
),
banded AS (
    SELECT
        p.score,
        c.profit_only,
        c.with_funding,
        greatest(-3, least(14, CAST(floor((p.score - c.with_funding) / 5.0) AS INTEGER))) AS band
    FROM points p
    CROSS JOIN cutoffs c
)
SELECT
    score,
    CASE WHEN band = -3 THEN 'Below ' || (with_funding - 10)
         WHEN band = 14 THEN (with_funding + 70) || ' or higher'
         ELSE (with_funding + 5 * band) || ' to ' || (with_funding + 5 * band + 4) END AS score_band,
    band + 4                                                                AS score_band_order,
    CASE WHEN score >= profit_only  THEN 'Approved' ELSE 'Declined' END     AS decision_profit_only,
    CASE WHEN score >= with_funding THEN 'Approved' ELSE 'Declined' END     AS decision_with_funding
FROM banded
ORDER BY score;

-- 3. Issue quarters.
CREATE OR REPLACE TABLE dash_dim_quarter AS
SELECT
    issue_quarter,
    CAST(left(issue_quarter, 4) AS INTEGER)     AS issue_year,
    right(issue_quarter, 2)                     AS quarter,
    any_value(sample)                           AS sample,
    CASE any_value(sample) WHEN 'train' THEN 'Training: 2013-2014'
                           ELSE 'Test: 2015' END AS period
FROM policy_loans
GROUP BY issue_quarter
ORDER BY issue_quarter;

-- 4. How well each ranking separates bad loans from good (Stage 5).
CREATE OR REPLACE TABLE dash_rankings AS
SELECT
    CASE sample WHEN 'train' THEN 'Training: 2013-2014' ELSE 'Test: 2015' END AS period,
    ranker,
    CASE ranker WHEN 'Champion' THEN 1 WHEN 'LendingClub sub-grade' THEN 2
                WHEN 'Simple scorecard' THEN 3 ELSE 4 END                     AS ranker_order,
    gini,
    ks
FROM champion_validation
ORDER BY period, ranker_order;

-- 5. The cut-off each ranking would have chosen, in both Stage 6 analyses.
--    The dashboard can only reprice the champion, so the others are fixed rows.
CREATE OR REPLACE TABLE dash_benchmarks AS
SELECT
    analysis,
    CASE sample WHEN 'train' THEN 'Training: 2013-2014' ELSE 'Test: 2015' END AS period,
    ranker,
    CASE ranker WHEN 'Champion' THEN 1 WHEN 'Simple scorecard' THEN 2 ELSE 3 END AS ranker_order,
    cost_of_funds_pct,
    cutoff_label,
    loans_declined,
    approval_rate_pct,
    bad_rate_declined_pct,
    net_profit_approve_all_musd,
    net_profit_policy_musd,
    gain_musd,
    best_cutoff_label,
    best_gain_musd
FROM policy_results
WHERE analysis <> 'Sensitivity'
ORDER BY analysis, period, ranker_order;

-- 6. The champion's points table: why a loan got the score it did.
CREATE OR REPLACE TABLE dash_scorecard AS
SELECT
    coalesce(i.rank, 0)                 AS input_rank,
    p.variable                          AS input,
    p.band_order,
    p.band,
    p.points,
    i.max_points,
    i.direction
FROM champion_points p
LEFT JOIN champion_inputs i USING (variable)
ORDER BY input_rank, p.band_order;

-- 7. Check values. Each row is a slider setting and what the dashboard cards
--    must then show. They are worked out from the fact table exactly as the
--    DAX measures work them out, so a card that disagrees means a mistake in
--    the report, not in the data.
CREATE OR REPLACE TABLE dash_expected AS
WITH assumed AS (
    SELECT
        CAST(max(value) FILTER (WHERE name = 'cutoff_profit_only')  AS INTEGER) AS profit_only,
        CAST(max(value) FILTER (WHERE name = 'cutoff_with_funding') AS INTEGER) AS with_funding,
        max(value) FILTER (WHERE name = 'cost_of_funds_pct')                    AS cost
    FROM policy_assumptions
),
settings AS (
    -- The two Stage 6 policies, on each period.
    SELECT q.period, a.profit_only AS cutoff, 0.0 AS cost_of_funds_pct
    FROM assumed a CROSS JOIN (SELECT DISTINCT period FROM dash_dim_quarter) q
    UNION ALL
    SELECT q.period, a.with_funding, a.cost
    FROM assumed a CROSS JOIN (SELECT DISTINCT period FROM dash_dim_quarter) q
    UNION ALL
    -- The cut-off that would have been best on 2015 with hindsight.
    SELECT 'Test: 2015', r.best_cutoff, a.cost
    FROM assumed a
    JOIN policy_results r ON r.analysis = 'With cost of funds' AND r.ranker = 'Champion' AND r.sample = 'test'
    UNION ALL
    -- One setting away from both policies, to check the sliders really reprice.
    SELECT 'Test: 2015', a.with_funding + 9, a.cost + 1
    FROM assumed a
),
priced AS (
    SELECT
        s.period,
        s.cutoff,
        s.cost_of_funds_pct,
        f.score >= s.cutoff                                         AS approved,
        f.outcome,
        f.loans,
        f.amount_lent,
        f.profit,
        s.cost_of_funds_pct / 100 * f.money_years                   AS funding_cost
    FROM settings s
    JOIN dash_dim_quarter q ON q.period = s.period
    JOIN dash_fact_loans f  ON f.issue_quarter = q.issue_quarter
)
SELECT
    period,
    cutoff,
    cost_of_funds_pct,
    sum(loans)                                                              AS loans,
    sum(loans) FILTER (WHERE NOT approved)                                  AS declined_loans,
    round(100.0 * sum(loans) FILTER (WHERE approved) / sum(loans), 2)       AS approval_rate_pct,
    round(100.0 * sum(loans) FILTER (WHERE outcome = 'Bad') / sum(loans), 2) AS bad_rate_pct,
    round(100.0 * sum(loans) FILTER (WHERE outcome = 'Bad' AND NOT approved)
          / sum(loans) FILTER (WHERE NOT approved), 2)                      AS bad_rate_declined_pct,
    round(100.0 * sum(loans) FILTER (WHERE outcome = 'Bad' AND approved)
          / sum(loans) FILTER (WHERE approved), 2)                          AS bad_rate_approved_pct,
    round(sum(amount_lent) / 1e6, 1)                                        AS amount_lent_musd,
    round(sum(profit) / 1e6, 2)                                             AS profit_musd,
    round(sum(funding_cost) / 1e6, 2)                                       AS funding_cost_musd,
    round(sum(profit - funding_cost) / 1e6, 2)                              AS net_profit_musd,
    round(sum(profit - funding_cost) FILTER (WHERE approved) / 1e6, 2)      AS net_profit_approved_musd,
    round(-sum(profit - funding_cost) FILTER (WHERE NOT approved) / 1e6, 2) AS gain_from_cutoff_musd
FROM priced
GROUP BY period, cutoff, cost_of_funds_pct
ORDER BY period, cost_of_funds_pct, cutoff;
