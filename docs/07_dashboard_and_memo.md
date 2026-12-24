# Stage 7: dashboard and policy memo

[Back to the README](../README.md) | [Previous: Stage 6: the cut-off and what it is worth](06_cutoff_and_value.md)

Stage 7 puts the results in front of a decision-maker. It adds no analysis. It has two parts:

- **A Power BI dashboard** (`dashboard/lending_club_policy.pbix`) in which the reader moves the cut-off and the cost of funds and watches the policy reprice. A PDF of its five pages at the Stage 6 policy is in [`dashboard/lending_club_policy.pdf`](../dashboard/lending_club_policy.pdf).
- **A short [policy memo](policy_memo.md)** addressed to a credit committee.

## The dashboard

The report has five pages. Period buttons (2015 test loans or 2013-2014 training loans) and two sliders, one for the cut-off score and one for the cost of funds, are shared across the pages, so a setting chosen on one page carries to the next.

| Page | Question it answers | What it shows |
|---|---|---|
| Summary | Where should the approve or decline line go, and what is it worth? | Six headline figures; the policy written as one sentence that rewrites itself as the sliders move; net profit per $100 lent in each 5-point score band, with the declined bands in grey; what each ranking's cut-off added on 2015 loans |
| Risk ranking | Does the score rank risk as well as LendingClub's own grade? | Gini of the champion, the simple scorecard, and LendingClub's grade and sub-grade; actual against predicted bad rate by score band; loans by score band; the ten inputs that can move the score most |
| Policy simulator | What happens when the cut-off or the cost of funds moves? | Approval rate, loans declined, bad rate of the declined and of the approved loans, net profit with the cut-off and the gain; net profit at every cut-off from 490 to 650 with the chosen one marked; the share of each LendingClub grade that is declined |
| 2015 check | Does the cut-off pay in every quarter, and not just in total? | Loans, loans declined, net profit and gain for each issue quarter; the bad rate of declined and approved loans by quarter |
| Score band detail | Who is in one score band, and does it pay? | Reached by drilling through from a score band on another page: loans by grade, actual and predicted bad rate by quarter, average interest rate and net profit per $100 lent |

### What it shows at the Stage 6 policy

The sliders start at the Stage 6 result: a cut-off of 537 and a cost of funds of 4% a year. On 2015 loans the Summary page then reads:

![The Summary page at a cut-off of 537 and a cost of funds of 4%](../reports/figures/dashboard_summary.png)

| Amount lent | Profit | Funding cost | Net profit | Gain from cut-off | Loans declined |
|---|---|---|---|---|---|
| $3.62bn | $230.27M | $184.87M | $45.40M | $6.76M | 10,520 |

The other pages add the detail behind those figures.

- **The cut-off paid in every quarter of 2015:** $1.08M, $1.66M, $1.50M and $2.53M.
- **The declined loans went bad at 35.8%,** against 14.1% for the approved loans.
- **The line was too lenient.** On the simulator, 537 sits to the left of the peak of the net-profit curve. Moving the slider to 555 declines 21.2% of loans and lifts the gain to $15.84M, which is the hindsight result from Stage 6.
- **The first approved band still lost money.** Drilling into scores 537 to 541 shows 8,380 loans, mostly grades C and D, a 30.1% bad rate against 28.8% predicted, and a loss of $3.25 per $100 lent.

![The Policy simulator page: net profit at every cut-off, and the share of each grade declined](../reports/figures/dashboard_simulator.png)

## The data behind it

`sql/14_dashboard.sql` summarises the Stage 6 loan table into a small star schema, and `src/run_stage7.py` exports it to `reports/dashboard/`.

| File | Rows | What it holds |
|---|---|---|
| `fact_loans.csv` | 12,010 | Loans and money by issue quarter, grade, score point and outcome |
| `dim_score.csv` | 159 | One row per score point: its 5-point band and its Stage 6 decision |
| `dim_quarter.csv` | 12 | One row per issue quarter: year and period (training or test) |
| `rankings.csv` | 8 | Gini and KS of the champion and the three benchmarks |
| `benchmarks.csv` | 12 | The cut-off each ranking would have chosen, in both analyses |
| `scorecard_points.csv` | 322 | The champion's points table |
| `expected_values.csv` | 6 | What the dashboard must show at given slider settings |

Two design choices make the sliders exact and not approximate:

- **The fact table keeps every score point.** Moving the cut-off by one point moves real loans from approved to declined.
- **It keeps money-years.** Funding cost at any rate is that rate multiplied by money-years, so the cost-of-funds slider needs no new data.

The fact table relates to the score and quarter tables; the rankings, benchmarks and points tables stand alone. The files total under 1 MB and are kept in Git beside the report.

## The measures

All 25 measures are in `dashboard/measures.dax`. Three ideas carry most of them:

- **The sliders are numeric parameters with no relationship to any table.** Moving one changes the measures and nothing else.
- **A loan is approved when its score is at or above the cut-off.** Every policy measure applies that one condition to a base measure, for example net profit over approved scores only.
- **Declining a loan gains whatever that loan lost.** The gain from a cut-off is net profit with it minus net profit without it.

The net-profit curve on the simulator page uses a separate table of every cut-off from 490 to 650, so it stays whole while the slider marks one point on it. The colours and font sizes come from `dashboard/theme.json`.

## How the work is checked

- **The fact table ties to Stage 6.** Loan counts match exactly and dollar totals match to within a dollar.
- **The slider arithmetic is recomputed in SQL from the exported files,** not from the database, and must reproduce the Stage 6 results for both analyses.
- **Every table, column and measure named in `measures.dax` is checked against the exported files,** so a renamed column cannot silently break a measure.
- **The report was checked against `expected_values.csv`.** At 537 and 4% the cards match the expected rows for both periods, and at 555 and 4% they match the Stage 6 hindsight result. The tests cannot run the measures themselves, because that needs Power BI, so this comparison is the check on them.

## The policy memo

[`docs/policy_memo.md`](policy_memo.md) is a short memo for a credit committee: the recommendation, what it is worth, how the cut-off depends on the cost of funds, the risks, and what to monitor. Every figure comes from the Stage 6 tables.

## Limits

- **The dashboard reprices the champion only.** The simple scorecard and LendingClub's sub-grade appear as fixed rows in `benchmarks`.
- **There are no individual loans in it.** The finest detail is one score point within a grade and quarter.
- **The report's layout is made by hand in Power BI Desktop.** The pipeline rebuilds its data, not its pages.
- **The sliders start at 537 and 4%** because those are the defaults stored in the report. A Stage 6 run with a different cost of funds changes the data but not those starting positions; a test fails until `measures.dax` records the new defaults.
