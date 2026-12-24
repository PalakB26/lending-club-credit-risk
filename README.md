# LendingClub Credit-Risk Scorecard and Approval Policy

## Why

A lender makes money on loans that are repaid and loses it on loans that are not. Its main control is the line between approve and decline. This project asks, for 36-month personal loans:

**Where should a lender set its approve or decline line, and what is that policy worth in dollars?**

That breaks into three questions:

1. Can information from the loan application rank risk as well as LendingClub's own grade?
2. Where should the cut-off go, and what is it worth?
3. Does the answer hold on the next year's loans?

## What was done

The data is LendingClub's public file of 2.26 million accepted loans. The project builds a risk score on loans issued in 2013-2014 (262,992 loans) and tests it on loans issued in 2015 (283,026 loans).

| Stage | What it does | Detail |
|---|---|---|
| 1. Load and scope | Filters the raw file to 618,584 finished 36-month loans | [Stage 1](docs/01_load_and_scope.md) |
| 2. Leakage audit | Labels all 151 columns by hand; only the 60 known at application may be model inputs | [Stage 2](docs/02_leakage_audit.md) |
| 3. Exploration | Describes bad rates, profit and how 2015 differs from 2013-2014 | [Stage 3](docs/03_exploration.md) |
| 4. Binning and selection | Cuts 62 inputs into bands and keeps the 14 strongest, most stable ones | [Stage 4](docs/04_binning_and_selection.md) |
| 5. Choose the model | Runs a contest between six explainable models and picks a champion | [Stage 5](docs/05_choose_the_model.md) |
| 6. Cut-off and value | Prices every possible cut-off and picks the one that earns the most | [Stage 6](docs/06_cutoff_and_value.md) |
| 7. Dashboard and memo | Presents the result as a five-page Power BI dashboard and a short policy memo | [Stage 7](docs/07_dashboard_and_memo.md) |

## How it was done

Five rules run through every stage:

- **Only what the lender knew at application.** Anything recorded after the loan was issued, or set by LendingClub's own risk model, is barred from the inputs.
- **Build on 2013-2014, test on 2015.** No 2015 loan helps choose a model, a setting or a cut-off.
- **Only models a lender could deploy.** Every candidate gives an exact reason for each decision. The champion is a points table: gradient boosting restricted to one input per tree.
- **Money comes from what loans actually did,** not from what a model predicted.
- **Everything is tested.** The data work is SQL (DuckDB), the model fitting is Python, and 123 tests check the numbers, several by recomputing them a second way.

Ranking quality is measured by Gini: 0 is a random ranking and 1 a perfect one.

## Results

### The 2015 loans in dollars

These are the loans the policy is tested on. A typical loan was about $12,800.

| | 2015 loans | Per $100 lent |
|---|---|---|
| Amount lent | $3,624M | |
| Profit: payments received, minus the amount lent and collection fees | $230M | $6.35 |
| Cost of funds at an assumed 4% a year | $185M | $5.10 |
| Net profit after the cost of funds | $45M | $1.25 |

Lending looks comfortably profitable until the lender's own cost of money is counted. After that the margin is thin, and that is where a cut-off starts to matter.

### 1. The score ranks risk slightly better than LendingClub's sub-grade

![Gini of the champion and the simple scorecard against LendingClub's grading](reports/figures/gini_comparison.png)

| Ranking | Gini on 2015 loans |
|---|---|
| Champion (points table, 42 inputs) | 0.366 |
| LendingClub sub-grade (35 levels) | 0.357 |
| Simple scorecard (14 inputs) | 0.338 |
| LendingClub grade (7 levels) | 0.335 |

Both project models use application fields only. LendingClub's grade also reflects whatever else its own model knew.

### 2. A cut-off is worth little on profit alone, and more once money has a cost

The cut-off is priced twice, as two separate analyses.

| | Analysis 1: profit only | Analysis 2: with a cost of funds |
|---|---|---|
| What a loan earns | Payments received, minus the amount lent and collection fees | The same, minus what the lender pays for the money |
| Assumptions | None | Cost of funds of 4% a year |
| Cut-off, chosen on 2013-2014 loans | Score 519 or higher | Score 537 or higher |
| 2015 loans declined | 575 (0.2%) | 10,520 (3.7%) |
| Share of declined loans that went bad | 45% | 36% |
| What each declined loan lost, on average | $626 | $643 |
| 2015 result without the cut-off | $230.3M | $45.4M |
| 2015 result with the cut-off | $230.6M | $52.2M |
| **Added by the cut-off** | **$0.4M** | **$6.8M** |

- **On profit alone there is almost nothing to decline.** LendingClub charges riskier borrowers more, and that covers their losses. Declining 575 loans adds $0.4M to a profit of $230M.
- **Once the cost of funds is counted, the cut-off lifts 2015 net profit by 15%.** The 10,520 declined loans were $112M of lending. They paid back $1.3M less than was lent and cost $5.4M to fund, a loss of $6.8M. The approved loans made $191 each.
- **Which score sets the line matters.** In Analysis 2 the champion's cut-off adds $6.8M, the simple scorecard's $3.3M, and a cut-off by LendingClub's own sub-grade $0.03M. The grade already sets the interest rate, so the risk it measures is already paid for.

### 3. The ranking holds on 2015; the level does not

- **The ranking held.** The champion's Gini is as high on 2015 loans as on the loans it was built on, and all six candidate models finished in the same order.
- **The predicted bad rate was too low:** 13.6% predicted for 2015 against 14.9% actual. The 2015 borrowers looked the same on paper and defaulted more.
- **Both cut-offs paid in every quarter of 2015, but both were too lenient.** In Analysis 2 the line chosen in advance earned $6.8M. The best line with hindsight, 555, would have earned $15.8M, so $9M was left on the table.
- **In a worse year the cut-off alone is not enough.** With 25% more bad loans, the 537 line would be worth $13.0M, but the year would still lose $11.7M after funding costs.

### What a lender should decide

**Which score to use.** The champion. It is as explainable as the simple scorecard and its cut-off was worth $3.5M more on 2015 loans.

**Where to set the line.** That depends on what the lender pays for money:

| If money costs the lender | Approve at a score of | 2015 loans declined | 2015 net profit, without and with the cut-off |
|---|---|---|---|
| Nothing to 1% a year | 519 or higher | 0.2% | No real difference ($0.4M) |
| 2% | 530 or higher | 1.4% | $137.8M to $140.1M |
| 3% | 536 or higher | 3.3% | $91.6M to $96.8M |
| 4% | 537 or higher | 3.7% | $45.4M to $52.2M |
| 5% | 546 or higher | 10.0% | -$0.8M to $15.4M |
| 6% | 550 or higher | 14.4% | -$47.0M to -$21.7M |

A lender with cheap money should approve nearly everyone LendingClub approved. At 5% the cut-off is the difference between a small loss and a $15M profit.

![The cut-off and its value at each cost of funds](reports/figures/cost_of_funds.png)

**How often to revisit it.** Every time a new quarter of outcomes comes in. The score's ranking can be trusted for longer than its predicted bad rates, and 2015 needed a stricter line than 2013-2014 suggested.

## Dashboard and policy memo

- **[Policy memo](docs/policy_memo.md).** A short memo for a credit committee: the recommendation, what it is worth, the risks and what to monitor.
- **Power BI dashboard** (`dashboard/lending_club_policy.pbix`). Two sliders, one for the cut-off and one for the cost of funds, reprice the policy on the spot, so a lender can put in its own cost of money. It has five pages:

| Page | Question it answers |
|---|---|
| Summary | Where should the approve or decline line go, and what is it worth? |
| Risk ranking | Does the score rank risk as well as LendingClub's own grade? |
| Policy simulator | What happens when the cut-off or the cost of funds moves? |
| 2015 check | Does the cut-off pay in every quarter, and not just in total? |
| Score band detail | Who is in one score band, and does it pay? |

![The Summary page of the dashboard at the Stage 6 policy](reports/figures/dashboard_summary.png)

At the Stage 6 policy the dashboard shows the figures above: $45.4M of net profit on 2015 loans, 10,520 loans declined and $6.8M gained. Moving the cut-off to 555 shows the $15.8M that hindsight would have earned. All five pages are in [`dashboard/lending_club_policy.pdf`](dashboard/lending_club_policy.pdf) for readers without Power BI, and [Stage 7](docs/07_dashboard_and_memo.md) describes the pages, the data model and the measures.

## Limits

- **Only loans LendingClub approved are in the data,** so the policy can only tighten. It says nothing about applicants who were turned away.
- **The 4% cost of funds is assumed.** [Stage 6](docs/06_cutoff_and_value.md) shows the answer from 0% to 6%.
- **Declining is the only action modelled.** Re-pricing the weakest loans is not.

## Reproducing the results

The whole analysis rebuilds from the raw file, the Kaggle dataset `wordsforthewise/lending-club`, placed at `Data/accepted_2007_to_2018Q4.csv.gz`. Each stage has one entry script, `src/run_stage1.py` to `src/run_stage7.py`, run in that order, and `pytest` then runs all 123 tests. Library versions are pinned in `requirements.txt`.

## Repository layout

```
docs/       one page per stage: method, decisions, results and checks; the policy memo
sql/        01 to 14, run in order by the stage scripts (07, 08 and 11 are generated)
src/        run_stage1.py to run_stage7.py, model code and chart code
tests/      test_stage1.py to test_stage7.py
dashboard/  the Power BI report, a PDF of its pages, its measures and its theme
config/     column_labels.csv, the hand-assigned label for each raw column
reports/    generated tables and charts
Data/       raw and processed data (not in Git)
```
