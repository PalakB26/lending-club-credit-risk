-- Stage 6: turn the score into an approve/decline line and price it in dollars.
--
-- Two separate analyses, built the same way:
--   Profit only         the Stage 3 profit, with no cost of funds
--   With cost of funds  the same profit, less what the lender pays for money
--
-- cost_of_funds_pct is set by src/run_stage6.py with SET VARIABLE. It is used
-- by the second analysis only: what the lender pays for the money it lends,
-- in % a year.
--
-- Money per loan, all from what actually happened:
--   profit       = payments received - amount funded - collection fees   (as in Stage 3)
--   money_years  = interest received / the loan's interest rate.
--                  Interest is rate x balance x time, so dividing it by the
--                  rate gives the dollars the loan tied up, times the years
--                  it tied them up for.
--   funding cost = cost of funds x money_years
--   net profit   = profit - funding cost
-- In the profit-only analysis the funding cost is zero, so net profit is profit.
--
-- A cut-off approves a loan when its score is at or above the cut-off. The
-- cut-off is chosen on training loans (2013-2014) only, then applied to 2015
-- unchanged.

-- 1. One row per loan: the money, and the three ways of ranking it.
CREATE OR REPLACE TEMP TABLE policy_money AS
SELECT
    b.id,
    b.sample,
    b.issue_quarter,
    b.is_bad,
    b.grade,
    b.sub_grade,
    b.funded_amnt,
    CAST(b.int_rate AS DOUBLE)                                   AS int_rate_pct,
    b.total_pymnt - b.funded_amnt - b.collection_recovery_fee    AS profit,
    -- A 36-month loan cannot tie up its full amount for more than 3 years.
    least(b.total_rec_int / (CAST(b.int_rate AS DOUBLE) / 100),
          3 * b.funded_amnt)                                     AS money_years,
    c.score                                                      AS champion_score,
    s.score                                                      AS simple_score,
    s.sub_grade_rank
FROM loans_base b
JOIN champion_scores c USING (id)
JOIN scored s USING (id)
WHERE b.sample IN ('train', 'test');

-- 2. Every ranking on one scale: a higher value is safer, and a cut-off
--    approves the loans at or above it. Champion scores have one decimal, so
--    its cut-offs are whole points. Sub-grades run A1 (rank 1) to G5 (rank 35).
CREATE OR REPLACE TEMP TABLE policy_by_value AS
WITH ranked AS (
    SELECT 1 AS ranker_order, 'Champion' AS ranker, CAST(floor(champion_score) AS INTEGER) AS cutoff,
           sample, is_bad, funded_amnt, profit, money_years
    FROM policy_money
    UNION ALL
    SELECT 2, 'Simple scorecard', simple_score, sample, is_bad, funded_amnt, profit, money_years
    FROM policy_money
    UNION ALL
    SELECT 3, 'LendingClub sub-grade', -sub_grade_rank, sample, is_bad, funded_amnt, profit, money_years
    FROM policy_money
)
SELECT
    ranker_order,
    ranker,
    sample,
    cutoff,
    count(*)         AS loans,
    sum(is_bad)      AS bad,
    sum(funded_amnt) AS funded,
    sum(profit)      AS profit,
    sum(money_years) AS money_years
FROM ranked
GROUP BY ranker_order, ranker, sample, cutoff;

-- 3. For every possible cut-off: what is approved, and what it earned.
--    The grid holds every value seen in either sample, so the same cut-off
--    can be read on training and on test loans.
CREATE OR REPLACE TEMP TABLE policy_running AS
WITH grid AS (
    SELECT v.ranker_order, v.ranker, v.cutoff, s.sample
    FROM (SELECT DISTINCT ranker_order, ranker, cutoff FROM policy_by_value) v
    CROSS JOIN (SELECT DISTINCT sample FROM policy_by_value) s
)
SELECT
    g.ranker_order,
    g.ranker,
    g.sample,
    g.cutoff,
    sum(coalesce(b.loans, 0))       OVER at_or_above AS loans_approved,
    sum(coalesce(b.bad, 0))         OVER at_or_above AS bad_approved,
    sum(coalesce(b.funded, 0))      OVER at_or_above AS funded_approved,
    sum(coalesce(b.profit, 0))      OVER at_or_above AS profit_approved,
    sum(coalesce(b.money_years, 0)) OVER at_or_above AS money_years_approved,
    sum(coalesce(b.loans, 0))       OVER whole       AS loans_all,
    sum(coalesce(b.bad, 0))         OVER whole       AS bad_all,
    sum(coalesce(b.profit, 0))      OVER whole       AS profit_all,
    sum(coalesce(b.money_years, 0)) OVER whole       AS money_years_all
FROM grid g
LEFT JOIN policy_by_value b
       ON b.ranker = g.ranker AND b.sample = g.sample AND b.cutoff = g.cutoff
WINDOW
    at_or_above AS (PARTITION BY g.ranker, g.sample ORDER BY g.cutoff DESC),
    whole       AS (PARTITION BY g.ranker, g.sample);

-- 4. Price every cut-off at several costs of funds. 0% is the profit-only
--    analysis; the rate set by the run script is the second analysis; the rest
--    show how much the second analysis depends on that assumption.
CREATE OR REPLACE TEMP TABLE policy_sweep_exact AS
WITH rates AS (
    SELECT DISTINCT cost_of_funds_pct
    FROM (
        SELECT CAST(unnest([0, 1, 2, 3, 4, 5, 6]) AS DOUBLE) AS cost_of_funds_pct
        UNION ALL
        SELECT CAST(getvariable('cost_of_funds_pct') AS DOUBLE)
    )
)
SELECT
    r.cost_of_funds_pct,
    p.*,
    p.profit_approved - r.cost_of_funds_pct / 100 * p.money_years_approved AS net_approved,
    p.profit_all      - r.cost_of_funds_pct / 100 * p.money_years_all      AS net_all
FROM policy_running p
CROSS JOIN rates r;

CREATE OR REPLACE TEMP TABLE policy_cutoff_labels AS
SELECT DISTINCT
    e.ranker,
    e.cutoff,
    CASE WHEN e.ranker = 'LendingClub sub-grade' THEN g.sub_grade || ' or better'
         ELSE 'Score ' || e.cutoff || ' or higher' END AS cutoff_label
FROM policy_sweep_exact e
LEFT JOIN (SELECT DISTINCT sub_grade_rank, sub_grade FROM policy_money) g
       ON e.ranker = 'LendingClub sub-grade' AND g.sub_grade_rank = -e.cutoff;

CREATE OR REPLACE TABLE policy_sweep AS
SELECT
    e.cost_of_funds_pct,
    e.ranker,
    e.sample,
    e.cutoff,
    l.cutoff_label,
    e.loans_approved,
    round(100.0 * e.loans_approved / e.loans_all, 2)                      AS approval_rate_pct,
    e.loans_all - e.loans_approved                                         AS loans_declined,
    round(100.0 * e.bad_approved / nullif(e.loans_approved, 0), 2)        AS bad_rate_approved_pct,
    round(100.0 * (e.bad_all - e.bad_approved)
          / nullif(e.loans_all - e.loans_approved, 0), 2)                 AS bad_rate_declined_pct,
    round(e.funded_approved / 1e6, 3)                                      AS funded_musd,
    round(e.profit_approved / 1e6, 3)                                      AS profit_musd,
    round((e.profit_approved - e.net_approved) / 1e6, 3)                   AS funding_cost_musd,
    round(e.net_approved / 1e6, 3)                                         AS net_profit_musd,
    round(e.net_all / 1e6, 3)                                              AS net_profit_approve_all_musd,
    round((e.net_approved - e.net_all) / 1e6, 3)                           AS gain_musd
FROM policy_sweep_exact e
JOIN policy_cutoff_labels l USING (ranker, cutoff)
ORDER BY e.cost_of_funds_pct, e.ranker_order, e.sample DESC, e.cutoff;

-- 5. Choose each ranking's cut-off: the one with the highest net profit on
--    training loans. If two cut-offs tie, take the one that approves more.
--    'best' is the cut-off that would have been best on that sample itself;
--    on test it can only be known afterwards, so it is a yardstick, not a policy.
CREATE OR REPLACE TABLE policy_results AS
WITH chosen AS (
    SELECT cost_of_funds_pct, ranker, cutoff
    FROM policy_sweep_exact
    WHERE sample = 'train'
    QUALIFY row_number() OVER (PARTITION BY cost_of_funds_pct, ranker
                               ORDER BY net_approved DESC, cutoff) = 1
),
best AS (
    SELECT cost_of_funds_pct, ranker, sample, cutoff, loans_approved, net_approved
    FROM policy_sweep_exact
    QUALIFY row_number() OVER (PARTITION BY cost_of_funds_pct, ranker, sample
                               ORDER BY net_approved DESC, cutoff) = 1
)
SELECT
    e.cost_of_funds_pct,
    CASE WHEN e.cost_of_funds_pct = 0 THEN 'Profit only'
         WHEN e.cost_of_funds_pct = CAST(getvariable('cost_of_funds_pct') AS DOUBLE) THEN 'With cost of funds'
         ELSE 'Sensitivity' END                                              AS analysis,
    e.ranker,
    e.sample,
    e.cutoff,
    l.cutoff_label,
    round(100.0 * e.loans_approved / e.loans_all, 2)                        AS approval_rate_pct,
    e.loans_all - e.loans_approved                                           AS loans_declined,
    round(100.0 * (e.bad_all - e.bad_approved)
          / nullif(e.loans_all - e.loans_approved, 0), 2)                   AS bad_rate_declined_pct,
    round(100.0 * e.bad_approved / nullif(e.loans_approved, 0), 2)          AS bad_rate_approved_pct,
    round(e.net_all / 1e6, 2)                                                AS net_profit_approve_all_musd,
    round(e.net_approved / 1e6, 2)                                           AS net_profit_policy_musd,
    round((e.net_approved - e.net_all) / 1e6, 2)                             AS gain_musd,
    b.cutoff                                                                 AS best_cutoff,
    bl.cutoff_label                                                          AS best_cutoff_label,
    round(100.0 * b.loans_approved / e.loans_all, 2)                        AS best_approval_rate_pct,
    round((b.net_approved - e.net_all) / 1e6, 2)                             AS best_gain_musd,
    round(100.0 * (e.net_approved - e.net_all)
          / nullif(b.net_approved - e.net_all, 0), 1)                       AS gain_captured_pct
FROM policy_sweep_exact e
JOIN chosen c USING (cost_of_funds_pct, ranker, cutoff)
JOIN best b USING (cost_of_funds_pct, ranker, sample)
JOIN policy_cutoff_labels l  ON l.ranker = e.ranker  AND l.cutoff = e.cutoff
JOIN policy_cutoff_labels bl ON bl.ranker = e.ranker AND bl.cutoff = b.cutoff
ORDER BY e.cost_of_funds_pct, e.ranker_order, e.sample DESC;

-- 6. The champion's cut-off in each analysis. Everything below describes
--    those two policies side by side.
SET VARIABLE cutoff_profit_only = (
    SELECT cutoff FROM policy_results
    WHERE analysis = 'Profit only' AND ranker = 'Champion' AND sample = 'train'
);
SET VARIABLE cutoff_with_funding = (
    SELECT cutoff FROM policy_results
    WHERE analysis = 'With cost of funds' AND ranker = 'Champion' AND sample = 'train'
);

CREATE OR REPLACE TABLE policy_assumptions AS
SELECT 'cost_of_funds_pct' AS name, CAST(getvariable('cost_of_funds_pct') AS DOUBLE) AS value,
       'Assumed, second analysis only. What the lender pays for money, % a year' AS note
UNION ALL
SELECT 'cutoff_profit_only', getvariable('cutoff_profit_only'),
       'Profit only. Chosen on 2013-2014 loans. Approve at this champion score or higher'
UNION ALL
SELECT 'cutoff_with_funding', getvariable('cutoff_with_funding'),
       'With cost of funds. Chosen on 2013-2014 loans. Approve at this champion score or higher';

CREATE OR REPLACE TABLE policy_loans AS
SELECT
    id,
    sample,
    issue_quarter,
    is_bad,
    grade,
    sub_grade,
    funded_amnt,
    int_rate_pct,
    champion_score,
    simple_score,
    profit,
    CASE WHEN champion_score >= getvariable('cutoff_profit_only')
         THEN 'Approved' ELSE 'Declined' END                        AS decision_profit_only,
    money_years,
    getvariable('cost_of_funds_pct') / 100 * money_years            AS funding_cost,
    profit - getvariable('cost_of_funds_pct') / 100 * money_years   AS net_profit,
    CASE WHEN champion_score >= getvariable('cutoff_with_funding')
         THEN 'Approved' ELSE 'Declined' END                        AS decision_with_funding
FROM policy_money;

-- The same loans once per analysis, each with that analysis's money and decision.
CREATE OR REPLACE TEMP TABLE policy_decided AS
SELECT 1 AS analysis_order, 'Profit only' AS analysis, getvariable('cutoff_profit_only') AS cutoff,
       sample, issue_quarter, is_bad, grade, funded_amnt, int_rate_pct, champion_score,
       profit, 0.0 AS funding_cost, profit AS net_profit, decision_profit_only AS decision
FROM policy_loans
UNION ALL
SELECT 2, 'With cost of funds', getvariable('cutoff_with_funding'),
       sample, issue_quarter, is_bad, grade, funded_amnt, int_rate_pct, champion_score,
       profit, funding_cost, net_profit, decision_with_funding
FROM policy_loans;

-- 7. Who each policy approves and declines.
CREATE OR REPLACE TABLE policy_decisions AS
SELECT
    analysis,
    sample,
    decision,
    count(*)                                                        AS loans,
    round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY analysis, sample), 2) AS share_pct,
    round(100.0 * avg(is_bad), 2)                                   AS bad_rate_pct,
    round(sum(int_rate_pct * funded_amnt) / sum(funded_amnt), 2)    AS avg_int_rate_pct,
    round(sum(funded_amnt) / 1e6, 2)                                AS funded_musd,
    round(sum(profit) / 1e6, 2)                                     AS profit_musd,
    round(sum(funding_cost) / 1e6, 2)                               AS funding_cost_musd,
    round(sum(net_profit) / 1e6, 2)                                 AS net_profit_musd,
    round(100.0 * sum(net_profit) / sum(funded_amnt), 2)            AS net_profit_per_100
FROM policy_decided
GROUP BY analysis_order, analysis, sample, decision
ORDER BY analysis_order, sample DESC, decision;

CREATE OR REPLACE TABLE policy_by_grade AS
SELECT
    analysis,
    sample,
    grade,
    count(*)                                                        AS loans,
    count(*) FILTER (WHERE decision = 'Declined')                   AS loans_declined,
    round(100.0 * count(*) FILTER (WHERE decision = 'Declined') / count(*), 2) AS declined_pct,
    round(100.0 * count(*) FILTER (WHERE decision = 'Declined')
          / sum(count(*) FILTER (WHERE decision = 'Declined')) OVER (PARTITION BY analysis, sample), 2)
                                                                    AS share_of_declined_pct,
    round(100.0 * avg(is_bad) FILTER (WHERE decision = 'Declined'), 2) AS bad_rate_declined_pct,
    round(100.0 * avg(is_bad) FILTER (WHERE decision = 'Approved'), 2) AS bad_rate_approved_pct
FROM policy_decided
GROUP BY analysis_order, analysis, sample, grade
ORDER BY analysis_order, sample DESC, grade;

-- 8. Does each policy pay in every quarter, or only on average?
CREATE OR REPLACE TABLE policy_by_quarter AS
SELECT
    analysis,
    sample,
    issue_quarter,
    count(*)                                                        AS loans,
    count(*) FILTER (WHERE decision = 'Declined')                   AS loans_declined,
    round(100.0 * count(*) FILTER (WHERE decision = 'Declined') / count(*), 2) AS declined_pct,
    round(100.0 * avg(is_bad) FILTER (WHERE decision = 'Declined'), 2) AS bad_rate_declined_pct,
    round(100.0 * avg(is_bad) FILTER (WHERE decision = 'Approved'), 2) AS bad_rate_approved_pct,
    round(sum(net_profit) / 1e6, 2)                                 AS net_profit_approve_all_musd,
    round(sum(net_profit) FILTER (WHERE decision = 'Approved') / 1e6, 2) AS net_profit_policy_musd,
    -- Declining a loan gains whatever that loan lost.
    round(-coalesce(sum(net_profit) FILTER (WHERE decision = 'Declined'), 0) / 1e6, 2) AS gain_musd
FROM policy_decided
GROUP BY analysis_order, analysis, sample, issue_quarter
ORDER BY analysis_order, issue_quarter;

-- 9. Money per $100 lent by score band, before and after funding costs.
--    Bands are 5 points wide and start at the with-cost-of-funds cut-off, so
--    that policy's declined and approved loans never share a band. The thin
--    ends are pooled.
CREATE OR REPLACE TABLE policy_score_bands AS
WITH banded AS (
    SELECT
        *,
        greatest(-3, least(14, CAST(floor((floor(champion_score) - getvariable('cutoff_with_funding')) / 5.0) AS INTEGER))) AS band
    FROM policy_loans
)
SELECT
    sample,
    band,
    CASE WHEN band = -3 THEN 'Below ' || (getvariable('cutoff_with_funding') - 10)
         WHEN band = 14 THEN (getvariable('cutoff_with_funding') + 70) || ' or higher'
         ELSE (getvariable('cutoff_with_funding') + 5 * band) || ' to '
              || (getvariable('cutoff_with_funding') + 5 * band + 4) END AS score_band,
    min(decision_with_funding)                                      AS decision_with_funding,
    count(*)                                                        AS loans,
    round(100.0 * avg(is_bad), 2)                                   AS bad_rate_pct,
    round(sum(int_rate_pct * funded_amnt) / sum(funded_amnt), 2)    AS avg_int_rate_pct,
    round(100.0 * sum(profit) / sum(funded_amnt), 2)                AS profit_per_100,
    round(100.0 * sum(funding_cost) / sum(funded_amnt), 2)          AS funding_cost_per_100,
    round(100.0 * sum(net_profit) / sum(funded_amnt), 2)            AS net_profit_per_100,
    round(sum(profit) / 1e6, 2)                                     AS profit_musd,
    round(sum(net_profit) / 1e6, 2)                                 AS net_profit_musd
FROM banded
GROUP BY sample, band
ORDER BY sample DESC, band;

-- 10. Stress test on 2015: what if more loans had gone bad?
--     At every score point the share of loans going bad is multiplied by 1.25
--     or 1.5. A loan that turns bad is priced at what bad loans at that score
--     actually lost; the rest keep what good loans at that score earned.
CREATE OR REPLACE TABLE policy_stress AS
WITH by_score AS (
    SELECT
        analysis_order,
        analysis,
        any_value(cutoff)                           AS chosen_cutoff,
        CAST(floor(champion_score) AS INTEGER)      AS cutoff,
        count(*)                                    AS loans,
        sum(is_bad)                                 AS bad,
        sum(net_profit) FILTER (WHERE is_bad = 1)   AS net_bad,
        sum(net_profit) FILTER (WHERE is_bad = 0)   AS net_good
    FROM policy_decided
    WHERE sample = 'test'
    GROUP BY analysis_order, analysis, CAST(floor(champion_score) AS INTEGER)
),
scenarios AS (
    SELECT CAST(unnest([1.0, 1.25, 1.5]) AS DOUBLE) AS bad_rate_multiplier
),
stressed AS (
    SELECT
        b.analysis_order,
        b.analysis,
        b.chosen_cutoff,
        s.bad_rate_multiplier,
        b.cutoff,
        b.loans,
        least(b.loans, s.bad_rate_multiplier * b.bad) AS bad,
        coalesce(least(b.loans, s.bad_rate_multiplier * b.bad) / nullif(b.bad, 0) * b.net_bad, 0)
        + coalesce((b.loans - least(b.loans, s.bad_rate_multiplier * b.bad))
                   / nullif(b.loans - b.bad, 0) * b.net_good, 0) AS net
    FROM by_score b
    CROSS JOIN scenarios s
),
running AS (
    SELECT
        *,
        sum(net)   OVER at_or_above AS net_approved,
        sum(loans) OVER at_or_above AS loans_approved,
        sum(net)   OVER whole       AS net_all,
        sum(loans) OVER whole       AS loans_all,
        sum(bad)   OVER whole       AS bad_all
    FROM stressed
    WINDOW
        at_or_above AS (PARTITION BY analysis, bad_rate_multiplier ORDER BY cutoff DESC),
        whole       AS (PARTITION BY analysis, bad_rate_multiplier)
),
best AS (
    SELECT analysis, bad_rate_multiplier, cutoff, loans_approved, net_approved
    FROM running
    QUALIFY row_number() OVER (PARTITION BY analysis, bad_rate_multiplier
                               ORDER BY net_approved DESC, cutoff) = 1
),
policy AS (
    SELECT
        analysis_order,
        analysis,
        bad_rate_multiplier,
        max(chosen_cutoff)                              AS chosen_cutoff,
        max(loans_all)                                  AS loans_all,
        max(bad_all)                                    AS bad_all,
        max(net_all)                                    AS net_all,
        sum(net) FILTER (WHERE cutoff >= chosen_cutoff) AS net_policy
    FROM running
    GROUP BY analysis_order, analysis, bad_rate_multiplier
)
SELECT
    p.analysis,
    CASE p.bad_rate_multiplier
         WHEN 1.0  THEN 'As it happened'
         WHEN 1.25 THEN '25% more loans go bad'
         ELSE '50% more loans go bad' END                    AS scenario,
    p.bad_rate_multiplier,
    round(100.0 * p.bad_all / p.loans_all, 2)                AS bad_rate_pct,
    CAST(p.chosen_cutoff AS INTEGER)                         AS cutoff,
    round(p.net_all / 1e6, 2)                                AS net_profit_approve_all_musd,
    round(p.net_policy / 1e6, 2)                             AS net_profit_policy_musd,
    round((p.net_policy - p.net_all) / 1e6, 2)               AS gain_musd,
    b.cutoff                                                 AS best_cutoff,
    round(100.0 * b.loans_approved / p.loans_all, 2)         AS best_approval_rate_pct,
    round((b.net_approved - p.net_all) / 1e6, 2)             AS best_gain_musd
FROM policy p
JOIN best b USING (analysis, bad_rate_multiplier)
ORDER BY p.analysis_order, p.bad_rate_multiplier;
