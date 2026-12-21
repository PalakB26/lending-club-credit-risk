# LendingClub Credit-Risk Scorecard and Approval Policy

**Question:** on 36-month personal loans, where should a lender set its approve or decline line, and what is that policy worth in dollars?

**Status:** Stages 1 to 6 of 8 are built: load and scope, leakage audit, exploration, binning and input selection, the choice of model, and the approval cut-off. Later stages are not started.

## Data

Public LendingClub accepted-loans file, 2007 to 2018 Q4 (Kaggle: `wordsforthewise/lending-club`). The raw file is not in this repository. Download it and place it at:

```
Data/accepted_2007_to_2018Q4.csv.gz
```

## How to run

```
pip install -r requirements.txt
python src/run_stage1.py
python src/run_stage2.py
python src/run_stage3.py
python src/run_stage4.py
python src/run_stage5.py
python src/run_stage6.py
pytest
```

`python src/run_stage1.py --reuse-raw` skips reloading the raw file on later runs.

## Stage 1: load and scope

The raw file is loaded as text, then filtered one step at a time. The row count after each filter is written to `reports/scope_waterfall.csv`.

| Step | Filter | Rows left | Rows dropped |
|---|---|---|---|
| 0 | Raw file | 2,260,701 | |
| 1 | Drop summary rows (non-numeric id) | 2,260,668 | 33 |
| 2 | Keep 36-month loans | 1,609,754 | 650,914 |
| 3 | Keep issue years 2007-2015 | 621,169 | 988,585 |
| 4 | Drop policy-exception loans | 618,731 | 2,438 |
| 5 | Drop loans still open | 618,584 | 147 |

The base table (`Data/processed/loans_base.parquet`) has one row per in-scope loan: 618,584 loans, of which 85,955 (13.9%) were charged off.

| Sample | Issue years | Loans | Use |
|---|---|---|---|
| `train` | 2013-2014 | 262,992 | Fit the scorecard |
| `test` | 2015 | 283,026 | Out-of-time test |
| `early` | 2007-2012 | 72,566 | History charts only |

### Scope decisions

- **36-month loans issued by December 2015.** The data snapshot runs to early 2019, so these loans have had time to finish. Later loans are mostly still open, which would understate the bad rate.
- **Policy-exception loans are excluded.** They were approved under rules LendingClub later dropped, and all were issued in 2007-2010.
- **147 loans still open are dropped.** They are mostly from October to December 2015 and many are late, so dropping them very slightly flatters the 2015 bad rate (0.02% of the table).
- **Bad means charged off.** Fully paid loans are good.
- **Training starts in 2013.** Many of the strongest credit-bureau fields were only recorded from 2012 and are complete from October 2012. Training on 2013-2014 lets the scorecard use them; 2007-2012 loans are kept for history charts only.

## Stage 2: leakage audit

A column may be a model input only if the lender knew its value on the day the borrower applied. Every one of the 151 raw columns is labelled by hand in `config/column_labels.csv`, with a reason. Stage 2 profiles each column, writes the result to `reports/column_register.csv`, and builds the model input table from the approved columns only.

| Label | Model input | Columns | Meaning |
|---|---|---|---|
| `application` | yes | 60 | Known when the borrower applied |
| `application` | no | 20 | Known at application but excluded (policy, duplicate, constant, or not recorded in the training years) |
| `lender_decision` | no | 8 | Set by LendingClub's own model or process; held out as the benchmark |
| `outcome` | no | 39 | Recorded after the loan was issued |
| `unusable` | no | 24 | Identifier, free text, constant or empty |

The model input table (`Data/processed/model_input.parquet`) has 546,018 loans (train and test) and 65 columns: 5 keys and 60 inputs.

### How leaks show up

`gini_alone` in the register measures how well one column, on its own, separates bad loans from good ones in the training sample (0 is useless, 1 is perfect).

| Column | Label | Gini alone |
|---|---|---|
| `recoveries` | outcome | 0.81 |
| `last_fico_range_low` | outcome | 0.81 |
| `total_rec_prncp` | outcome | 0.66 |
| `int_rate` | lender decision | 0.30 |
| `fico_range_low` | application (strongest input) | 0.19 |

### Labelling decisions

- **LendingClub's own decisions are held out.** Grade, sub-grade, interest rate and instalment come from LendingClub's risk model. They do not exist when a lender first scores an applicant, and they are the benchmark the scorecard is compared with.
- **Income verification status is treated as a lender decision.** LendingClub verified riskier applicants more often, so verified borrowers default more (16.6% against 11.5% for unverified, 2013-2015 loans).
- **State and zip code are excluded by policy.** Location can act as a proxy for protected characteristics.
- **Fields worded as "current" are kept.** Accounts now delinquent and similar fields barely separate bad from good loans on their own (Gini about 0.00), which is consistent with values frozen at application.
- **Missing can carry meaning.** For the "months since" fields, a missing value means no such event on file. These are flagged `missing_is_informative` and get their own bin in Stage 4.

### Guards

`tests/test_stage2.py` fails if a column not labelled `application` reaches the model input table, if a known outcome column is ever marked as an input, or if any input alone scores a Gini of 0.30 or more.

## Stage 3: exploration

Stage 3 describes the portfolio before any model is built. `sql/05_explore.sql` builds one summary table per question, exported to `reports/explore/` for the dashboard. Grade, interest rate and the payment columns are used freely here: they are barred from the model's inputs, not from describing the portfolio.

Profit is payments received minus amount funded minus collection fees, over the whole life of the loan. It ignores the time value of money.

### 1. The bad rate rose as lending grew

![Bad rate and loan volume by issue quarter](reports/figures/bad_rate_by_quarter.png)

Loans issued per quarter grew from about 18,000 at the start of 2013 to about 88,700 at the end of 2015. Over the same period the bad rate rose from about 12% to about 15%. The test year is therefore harder than the training years: 14.9% against 13.2%.

### 2. Where risk concentrates (2013-2015 loans)

| Characteristic | Safest band | Bad rate | Riskiest band | Bad rate |
|---|---|---|---|---|
| LendingClub grade | A | 5.3% | G | 41.5% |
| Credit score | 780 and above | 4.0% | 660-679 | 18.2% |
| Debt-to-income | Under 10 | 10.8% | 30 and above | 20.2% |
| Annual income | $120k and above | 9.8% | Under $40k | 19.3% |
| Home ownership | Mortgage | 11.4% | Rent | 16.7% |
| Loan purpose | Credit card | 11.8% | Small business | 22.9% |

Employment length barely separates risk (12.6% to 14.7% across all lengths), except where the borrower gave none (20.6%). Purposes with under 0.5% of loans are left out of the purpose row.

### 3. Why the scope ends in December 2015

![Share of loans still open and apparent bad rate by issue year](reports/figures/maturity_bias.png)

Of the 36-month loans issued in 2016, 28% were still open when the data was extracted; for 2017 it is 60% and for 2018 it is 88%. Bad loans close early and good loans close at the end, so the closed loans of those years show a bad rate near 20% that says nothing reliable about the year.

### 4. Every grade made money, but the return falls with risk

![Bad rate and return by grade](reports/figures/risk_and_return_by_grade.png)

Higher interest rates more than covered the losses in every grade for 2013-2015 loans, but the margin shrinks: the return peaks at 8.8% in grade B and falls to 1.1% in grade G. Across all grades, $6.94bn funded returned a profit of $550m (7.9%). By issue year the return fell from 10.9% (2013) to 6.4% (2015).

### 5. The 2015 borrowers look like the training borrowers

| Measure | Training (2013-2014) | Test (2015) |
|---|---|---|
| Loans | 262,992 | 283,026 |
| Bad rate | 13.2% | 14.9% |
| Average credit score | 693.4 | 693.6 |
| Median debt-to-income | 16.8 | 17.9 |
| Median annual income | $60,000 | $62,000 |
| Average interest rate | 12.8% | 11.3% |

The population stability index is below 0.03 for all eight characteristics checked, against a conventional threshold of 0.10 for a meaningful shift. The largest is debt-to-income (0.029): the share of borrowers with a ratio of 30 or more rose from 6.3% to 10.7%. So the higher bad rate in 2015 did not come from a different mix of applicants. Similar-looking borrowers performed worse, which means a scorecard trained on 2013-2014 should be expected to under-predict defaults in 2015.

Two details of the stability calculation:

- **Rare bands are merged first.** A band with under 0.5% of loans in either sample is folded into "Other and rare", so no band is empty in one sample. For loan purpose that group holds LendingClub's own "other" plus house, wedding, renewable energy and educational.
- **"Wedding" was discontinued.** It falls from 509 loans in training to 3 in the test year because LendingClub stopped offering the category, not because borrowers changed.

## Stage 4: binning and input selection

Stage 4 cuts every candidate input into bands, measures how well each separates good loans from bad, and keeps the inputs that go into the scorecard. Everything is fitted on the training sample (2013-2014). The test sample's outcomes are never used to set a band or choose an input.

### How an input is binned

1. Cut the values into up to 20 equal-sized fine bands.
2. Merge neighbouring bands until the bad rate moves in one direction.
3. Merge any band holding under 5% of training loans into a neighbour.
4. Merge the most similar neighbours until at most 6 bands remain.
5. Give missing values their own band if they are at least 1% of training loans; otherwise treat them like the riskiest band.

Each band then gets a weight of evidence, `ln(share of good loans / share of bad loans)`: positive means safer than average. The information value of an input sums `(good share - bad share) x weight of evidence` over its bands.

### How inputs are selected

Inputs are taken strongest first and kept if they pass three rules:

| Rule | Threshold | Dropped by it |
|---|---|---|
| Information value on training | At least 0.02 | 30 (plus 6 with no pattern at all) |
| Stability index, training against test | Below 0.10 | 0 |
| Correlation with any stronger input already kept | Below 0.60 | 12 |

The stability rule looks only at how test applicants are spread across the bands, which a lender can see before any outcome is known. Of 62 inputs binned, 14 are selected.

![Information value of each input](reports/figures/information_value.png)

### The 14 selected inputs

| Input | Meaning | Information value | Higher value is |
|---|---|---|---|
| `credit_score` | Credit score at application | 0.128 | Safer |
| `annual_inc` | Annual income | 0.087 | Safer |
| `tot_hi_cred_lim` | Total credit limit across all accounts | 0.077 | Safer |
| `bc_open_to_buy` | Unused credit on bank cards | 0.077 | Safer |
| `acc_open_past_24mths` | Accounts opened in the past 24 months | 0.056 | Riskier |
| `dti` | Debt-to-income ratio | 0.051 | Riskier |
| `loan_to_income_pct` | Loan amount as a share of income (derived) | 0.042 | Riskier |
| `mo_sin_rcnt_tl` | Months since the most recent account was opened | 0.037 | Safer |
| `mo_sin_old_rev_tl_op` | Months since the oldest revolving account was opened | 0.036 | Safer |
| `percent_bc_gt_75` | Share of bank cards above 75% of their limit | 0.036 | Riskier |
| `mths_since_recent_inq` | Months since the most recent credit inquiry | 0.032 | Safer |
| `mths_since_recent_bc` | Months since the most recent bank card was opened | 0.029 | Safer |
| `mo_sin_old_il_acct` | Months since the oldest instalment account was opened | 0.021 | Safer |
| `num_actv_rev_tl` | Number of active revolving accounts | 0.021 | Riskier |

![Bad rate by band for each selected input](reports/figures/bad_rate_by_band.png)

No single input is strong: the best, credit score, has an information value of 0.13, against 0.30 for LendingClub's grade. The scorecard has to earn its strength by combining many medium and weak inputs. All 14 keep the same band order on the test sample (checked after selection, not used for it).

### Notable drops

- **Home ownership** (0.042) is dropped for its 0.61 correlation with total credit limit: borrowers with a mortgage have high limits.
- **Loan purpose and employment length** (both 0.0196) fall just under the 0.02 minimum.
- **Inquiries in the last 6 months** (0.028) duplicates months since the most recent inquiry.
- **Four balance and limit fields** duplicate the two that were kept.

### The bands as SQL

`src/run_stage4.py` writes the fitted bands to `sql/07_model_woe.sql` as one `CASE` statement per input, then runs it to build the model table. This is how a scorecard is deployed in practice, and a test confirms the SQL puts exactly as many loans in each band as the fit did.

### Judgement calls

The three thresholds are conventions, not laws. Raising the correlation limit from 0.60 to 0.70 would keep 17 inputs instead of 14. Stage 5 fits the simple scorecard on these 14 and may drop any whose coefficient has the wrong sign or adds nothing.

## Stage 5: choose the model

Stage 5 answers the project's first question: can application-time information rank risk as well as LendingClub's own grade? It compares six models a lender could deploy, chooses a champion without looking at the test year, and keeps a simpler scorecard alongside it.

### Which models may compete

A candidate must meet three conditions, fixed before any result was seen:

1. **Exact reasons.** Each input's contribution to a decision can be read off directly, or the whole model is small enough to read.
2. **Sensible direction.** A better value on an input never lowers the score.
3. **A probability.** It outputs a predicted bad rate.

Models that cannot meet these conditions, such as a random forest or unrestricted gradient boosting, are not candidates. Six qualify:

| Candidate | What it is |
|---|---|
| Credit score alone | One input in bands; the floor every model must beat |
| Scorecard | Logistic regression on the Stage 4 bands, scaled into points |
| Plain logistic regression | The scorecard's inputs as raw values, one coefficient each |
| Shallow decision tree | One tree with 16 end groups, direction fixed per input |
| Boosted scorecard, scorecard inputs | Gradient boosting (XGBoost) with one input per tree and the direction of each input fixed |
| Boosted scorecard, all inputs | The same, on every input whose bad rate moves in a known direction |

The boosted scorecard is the interesting one. Gradient boosting normally cannot be explained exactly because its trees combine inputs. Restricting every tree to a single input removes that: the model becomes a sum of one-input effects, which is a points table with finer bands than a hand-built scorecard.

### How the champion is chosen

| Loans | Issued | Used for |
|---|---|---|
| Fit | January 2013 to September 2014 | Fitting every candidate |
| Validation | October to December 2014 | Choosing the champion: highest Gini wins |
| Test | 2015 | One comparison, after the choice is made |

Every candidate is fitted on the shorter fit window for this contest, the Stage 4 bands and input selection included, so none has seen the validation quarter.

![Validation and test Gini of the six candidates](reports/figures/model_contest.png)

| Validation rank | Test rank | Candidate | Inputs | Validation Gini | Test Gini |
|---|---|---|---|---|---|
| 1 | 1 | Boosted scorecard, all inputs (champion) | 55 | 0.351 | 0.365 |
| 2 | 2 | Boosted scorecard, scorecard inputs | 15 | 0.333 | 0.350 |
| 3 | 3 | Scorecard | 15 | 0.327 | 0.343 |
| 4 | 4 | Plain logistic regression | 15 | 0.325 | 0.340 |
| 5 | 5 | Shallow decision tree | 55 | 0.237 | 0.254 |
| 6 | 6 | Credit score alone | 1 | 0.184 | 0.196 |

- **The choice held.** The champion picked on late-2014 loans was still first on 2015 loans, and all six candidates finished in the same order on both. No challenger overtook the champion.
- **Bands cost little.** The hand-built scorecard and a plain logistic regression on the same inputs are within about 0.003 of each other.
- **A single small tree is not enough.** Sixteen rules rank far below any of the additive models.

### The champion as a scorecard

The champion is refitted on all training loans (2013-2014) and read out as a points table, `reports/champion/champion_points.csv`. Every loan starts at 395.9 base points and each input adds its own points, with the riskiest band of every input earning 0. The model gave points to 42 inputs. Loan purpose, for example:

| Loan purpose | Points |
|---|---|
| Credit card | 26.1 |
| Home improvement, major purchase, debt consolidation | 21.4 |
| Small categories (car, house, moving, renewable energy, vacation, wedding) | 17.0 |
| Other | 16.1 |
| Medical | 11.3 |
| Small business | 0.0 |

Scores use a common convention: 600 points at odds of 20 good loans to 1 bad, and 20 points to double the odds. The table is also written as SQL (`sql/11_champion_scorecard.sql`), one `CASE` per input, and that SQL is what scores every loan.

### The simple scorecard

The scorecard candidate is also built on all training loans and kept as the simpler alternative: 14 inputs, whole-number points, and a table short enough to read at a glance (`reports/scorecard/points_table.csv`, and as SQL in `sql/08_score_loans.sql`). Every coefficient is negative, as it should be when a higher weight of evidence means a safer band, and every one is significant (the weakest has a z value of -7.5). For credit score:

| Credit score | Training bad rate | Points |
|---|---|---|
| Up to 670 | 17.4% | 36 |
| 671 to 685 | 15.2% | 38 |
| 686 to 695 | 12.9% | 41 |
| 696 to 710 | 10.9% | 44 |
| 711 to 720 | 8.9% | 47 |
| 721 and above | 6.3% | 52 |

### How well they rank risk

![Gini of the champion and the simple scorecard against LendingClub's grading](reports/figures/gini_comparison.png)

Both models fitted on all of 2013-2014, on the same loans as LendingClub's grading:

| Ranker | Training Gini | Test Gini (2015) | Test KS |
|---|---|---|---|
| Champion (boosted scorecard, 42 inputs) | 0.362 | 0.366 | 0.266 |
| LendingClub sub-grade | 0.312 | 0.357 | 0.262 |
| Simple scorecard (14 inputs) | 0.326 | 0.338 | 0.244 |
| LendingClub grade | 0.292 | 0.335 | 0.262 |

- **The champion ranks 2015 loans better than LendingClub's sub-grade** (0.366 against 0.357), using only application fields and staying exactly explainable.
- **The simple scorecard matches LendingClub's seven-level grade** (0.338 against 0.335) with 14 inputs.
- **Neither over-fits.** Each model's Gini is at least as high on the test year as on training.
- **The champion gains 0.028 of Gini over the simple scorecard.** About half of the points it can award come from inputs the Stage 4 rules dropped. Loan purpose is the clearest case: it can move the score by 26 points, the most of any input, yet fell just under the information-value minimum because its riskiest categories are small.

### Where both fall short

![Predicted and actual bad rate by score decile](reports/figures/calibration.png)

The ranking holds in 2015: for the champion, the actual bad rate falls at every step from the lowest-scoring tenth of loans (31.4%) to the highest (3.4%). The level does not. The champion predicts 13.6% of 2015 loans going bad, the simple scorecard 13.4%, and 14.9% did. Stage 3 showed why: the 2015 borrowers look like the training borrowers on paper and defaulted more. A model that only sees application data cannot know that.

Two consequences:

- **Stage 6 uses actual outcomes, not predicted ones,** to work out what a cut-off is worth. The score decides who is approved; the money comes from what those loans really did.
- **In production either model would need recalibrating** as new outcomes arrive. Its ranking can be trusted for longer than its predicted bad rates.

The champion is the model Stage 6 uses to set the approval cut-off. Stage 6 also prices the difference between it and the simple scorecard.

### How the work is checked

- **No test loan tunes anything.** The champion is chosen on validation loans. The number of trees in a boosted model is chosen by early stopping on the last quarter of whichever loans are being fitted (2014-Q3 for the contest, 2014-Q4 for the final champion), and the model is then refitted on all of them.
- **Boosting settings are plain and fixed in advance:** one input per tree, at most 32 bands per input, a slow learning rate and a large minimum group size.
- **Missing values follow the Stage 4 rule.** Where an input is missing for at least 1% of training loans, the model's learned treatment is kept. Where missing is rarer, it is scored as the riskiest band. Categories under 1% of training loans share one band.
- **The points tables are tested against the raw data.** A test applies the champion's published bands to the raw values and confirms they give exactly the points the SQL gave.
- **The logistic fit is tested without refitting it.** A correctly fitted logistic regression satisfies its likelihood equations: on the training sample the residuals average zero overall and against every input. A test verifies that in SQL, and every Gini is recomputed with a different formula from the one the stage uses.
- **Two caveats.** The 2015 results of the simple scorecard had already been seen when the contest was designed; the choice of champion uses validation loans only. And boosted trees can differ slightly between machines and library versions: the overall results move in the third decimal place, while the split of points between closely related inputs can move more. `requirements.txt` pins the versions these figures were produced with, but the same versions on another operating system still gave slightly different boosted results, so the tests check them within a range.

## Stage 6: the cut-off and what it is worth

Stage 6 answers the project's second and third questions: where should the approve or decline line go, what is it worth, and does it hold on 2015? It does so twice, as two separate analyses.

| | Analysis 1: profit only | Analysis 2: with a cost of funds |
|---|---|---|
| What a loan earns | Payments received, minus the amount lent and collection fees | The same, minus what the lender pays for the money |
| Assumptions | None | Cost of funds of 4% a year |
| Cut-off chosen on 2013-2014 loans | Champion score 519 or higher | Champion score 537 or higher |
| 2015 loans declined | 575 (0.2%) | 10,520 (3.7%) |
| Added on 2015 loans | $0.4M on $230.3M | $6.8M on $45.4M |

- **On profit alone there is almost nothing to decline.** LendingClub charges riskier borrowers more, and that covers their losses. The best policy is to approve nearly every loan LendingClub approved.
- **Once the lender's cost of funds is counted, a cut-off is worth having.** It declines 3.7% of 2015 loans and lifts net profit by 15%.
- **Both cut-offs paid in every quarter of 2015, and both were too lenient for it.** The 2015 loans earned less at every score, so a stricter line would have earned more in either analysis.

### How a cut-off is chosen

The method is the same in both analyses.

1. Each loan is priced from what it actually did, not from a model's prediction. The score only decides who is approved.
2. Every whole-point cut-off is tried on training loans (2013-2014), and the one that earned the most is kept.
3. That cut-off is applied to 2015 loans unchanged.
4. The simple scorecard and LendingClub's sub-grade each get their own best cut-off the same way, for comparison.

### Analysis 1: profit only

Profit is the Stage 3 definition: payments received, minus the amount lent, minus collection fees. Nothing is assumed.

![Profit per $100 lent by champion score band](reports/figures/profit_by_score.png)

Every score band made money on 2013-2014 loans, down to the lowest. The loans scoring below 527 went bad 39% of the time and still earned $1.57 for every $100 lent, because they paid an average interest rate of 18.9%.

| Loans | Decision | Loans | Share | Went bad | Average interest rate | Profit per $100 lent |
|---|---|---|---|---|---|---|
| 2013-2014 | Approved | 262,696 | 99.9% | 13.2% | 12.5% | $9.65 |
| 2013-2014 | Declined | 296 | 0.1% | 46.3% | 19.6% | -$4.20 |
| 2015 | Approved | 282,451 | 99.8% | 14.8% | 11.1% | $6.37 |
| 2015 | Declined | 575 | 0.2% | 44.9% | 18.8% | -$6.41 |

| Ranking | Cut-off chosen on 2013-2014 | 2015 loans declined | Added to 2015 profit |
|---|---|---|---|
| Champion | Score 519 or higher | 575 | $0.4M |
| Simple scorecard | Score 518 or higher | 16 | $0.0M |
| LendingClub sub-grade | G4 or better | 6 | $0.01M |

- **On 2015 loans the cut-off declines one loan in 500.** Those loans are very risky, with nearly half going bad, but there are too few of them to matter: $0.4M on a profit of $230.3M.
- **No ranking finds more.** The simple scorecard and LendingClub's sub-grade decline even fewer loans.
- **2015 was a little worse.** The three lowest score bands lost money that year. With hindsight the best cut-off was 535, which declines 2.9% of loans and adds $1.6M. That is still under 1% of the year's profit.

Stress test on 2015, with the cut-off left at 519. At every score point the share of loans going bad is raised by 25% or 50%.

| Scenario | Bad rate | Profit, approve everyone | Added by the cut-off | Best cut-off in that scenario | Added by the best cut-off |
|---|---|---|---|---|---|
| As it happened | 14.9% | $230.3M | $0.4M | 535 | $1.6M |
| 25% more loans go bad | 18.6% | $159.0M | $0.8M | 549 | $12.3M |
| 50% more loans go bad | 22.3% | $87.6M | $1.2M | 558 | $39.0M |

The year stays profitable even with half as many bad loans again. A cut-off starts to matter only in the stressed scenarios, and then it needs to be much higher than 519.

**What Analysis 1 says:** on these loans the champion's value is not in declining. Risk-based pricing already does that job.

### Analysis 2: with a cost of funds

A lender pays for the money it lends: interest to depositors, to its own lenders, or a return to shareholders. Analysis 1 leaves that out. Analysis 2 puts it in and changes nothing else.

| Term | How it is worked out |
|---|---|
| Profit | As in Analysis 1 |
| Money-years | Interest received divided by the loan's interest rate |
| Funding cost | Cost of funds multiplied by money-years |
| Net profit | Profit minus funding cost |

Money-years measure how much money a loan tied up and for how long. Interest is rate times balance times time, so dividing the interest received by the rate gives the balance times the time. A loan ties up about 1.3 dollar-years for every dollar lent, less than its three-year term because the balance falls as it is repaid.

**The one assumption is the cost of funds: 4% a year.** It is a round figure for what a lender pays to borrow and service the money it lends, and it is not taken from LendingClub's accounts. `python src/run_stage6.py --cost-of-funds 3` reruns this analysis with another figure.

![Net profit per $100 lent by champion score band](reports/figures/net_profit_by_score.png)

Funding costs about $5 for every $100 lent, whatever the score. The lowest bands earned less than that, so they now lose money.

| Loans | Decision | Loans | Share | Went bad | Average interest rate | Net profit per $100 lent |
|---|---|---|---|---|---|---|
| 2013-2014 | Approved | 255,669 | 97.2% | 12.6% | 12.3% | $4.60 |
| 2013-2014 | Declined | 7,323 | 2.8% | 34.0% | 17.9% | -$2.14 |
| 2015 | Approved | 272,506 | 96.3% | 14.1% | 10.9% | $1.49 |
| 2015 | Declined | 10,520 | 3.7% | 35.8% | 16.5% | -$6.03 |

The declined loans are the right ones. More than a third of them went bad in both periods, against 13% to 14% of the approved loans.

#### Against the alternatives

![Net profit on 2015 loans as the cut-off rises, for three rankings](reports/figures/policy_value.png)

| Ranking | Cut-off chosen on 2013-2014 | 2015 loans declined | Added to 2015 net profit |
|---|---|---|---|
| Champion | Score 537 or higher | 10,520 | $6.8M |
| Simple scorecard | Score 538 or higher | 5,183 | $3.3M |
| LendingClub sub-grade | G2 or better | 70 | $0.03M |

- **The champion's extra ranking power is worth about $3.5M on 2015 loans.** That is the price of the Stage 5 difference between the two scorecards.
- **A cut-off by grade, chosen in advance, is worth almost nothing.** LendingClub sets the interest rate from the grade, so the risk the grade measures is already paid for. On training loans only the last three sub-grades, 43 loans in all, were worth declining.
- **The champion earns its money inside the grades.** 89% of the loans it declines in 2015 are graded C, D or E, grades that are profitable as a whole. Within grade C, the declined loans went bad 31% of the time against 19% for the approved ones; within grade D, 35% against 25%.

#### Does it hold on 2015?

In direction, yes. The cut-off added net profit in every quarter of 2015:

| Issued | Loans declined | Went bad, declined | Went bad, approved | Added to net profit |
|---|---|---|---|---|
| 2015 Q1 | 2,269 | 33.8% | 14.0% | $1.1M |
| 2015 Q2 | 2,563 | 35.2% | 14.6% | $1.7M |
| 2015 Q3 | 2,613 | 36.3% | 13.8% | $1.5M |
| 2015 Q4 | 3,075 | 37.4% | 14.0% | $2.5M |

In level, no. The 2015 loans paid lower interest rates and defaulted more, so they earned less at every score. In 2015 a loan needed a score of about 557 to cover its funding cost, not 537. With hindsight the best cut-off for 2015 was 555, which declines 21.2% of loans and adds $15.8M. The cut-off chosen in advance captured 43% of that.

The lesson is the same as Stage 5's. The score's ranking carries over to a new year; the level does not. A lender would review the cut-off as outcomes arrive and not leave it where one period put it.

#### Stress test

The same stress as in Analysis 1, with the cut-off left at 537.

| Scenario | Bad rate | Net profit, approve everyone | Net profit with the cut-off | Added by the cut-off | Best cut-off in that scenario |
|---|---|---|---|---|---|
| As it happened | 14.9% | $45.4M | $52.2M | $6.8M | 555 |
| 25% more loans go bad | 18.6% | -$24.7M | -$11.7M | $13.0M | 569 |
| 50% more loans go bad | 22.3% | -$94.7M | -$75.5M | $19.2M | 581 |

- **The cut-off is worth more in bad times,** about twice as much with 25% more bad loans and nearly three times with 50% more.
- **It does not save the year.** After funding costs the margin on 2015 loans was thin, and a quarter more bad loans turns the whole year into a loss. Only a much higher line, or higher interest rates, would have kept it profitable.

#### How the answer moves with the assumption

![The cut-off and its value at each cost of funds](reports/figures/cost_of_funds.png)

| Cost of funds | Cut-off | 2015 loans declined | 2015 net profit, approve everyone | Added by the cut-off |
|---|---|---|---|---|
| 0% (Analysis 1) | 519 | 0.2% | $230.3M | $0.4M |
| 2% | 530 | 1.4% | $137.8M | $2.3M |
| 3% | 536 | 3.3% | $91.6M | $5.1M |
| **4% (Analysis 2)** | **537** | **3.7%** | **$45.4M** | **$6.8M** |
| 5% | 546 | 10.0% | -$0.8M | $16.2M |
| 6% | 550 | 14.4% | -$47.0M | $25.3M |

The cut-off barely moves between 3% and 4% and then rises quickly. A lender should run this with its own cost of funds before using the number.

### Reading the two analyses together

Analysis 1 is the answer the data gives with nothing added: LendingClub's pricing leaves almost no loan worth declining. Analysis 2 is the answer for a lender that pays for its money, and it rests on one assumed number. They are reported separately so that the second is never mistaken for the first.

### Limits

- **Only loans LendingClub approved are in the data.** A policy can say which of those to decline. It says nothing about applicants LendingClub turned away, so it can only tighten.
- **Declining is the only action.** Interest rates stay as LendingClub set them. A lender could also re-price the weakest loans; that is not modelled.
- **The cost of funds in Analysis 2 is assumed,** and the answer depends on it, as the table above shows.
- **Funding cost is slightly understated for loans that went bad.** Their unpaid balance stays funded between the last payment and the charge-off, and money-years miss those months. This makes the Analysis 2 cut-off look a little less valuable than it is.
- **Each cut-off is chosen on the loans the champion was fitted on.** The champion ranks test loans as well as training loans, so there is little sign this flatters it, but a separate sample would be cleaner.

### How the work is checked

- **No 2015 loan helps choose a cut-off.** A test recomputes the best training cut-off in each analysis from the loan table with different SQL. Choosing the cut-offs on 2015 loans instead, as a deliberate check, made seven tests fail.
- **The two analyses are kept apart.** A test confirms the profit-only tables carry no funding cost anywhere.
- **Profit ties back to Stage 3.** Profit matches the Stage 3 totals for the same loans.
- **Figures that do not depend on the boosted model are locked:** the approve-everyone totals and the simple scorecard's and sub-grade's policies, in both analyses. The champion's figures are checked within a range, for the reason given in Stage 5.
- **The stress test with no stress reproduces what actually happened.**

## Repository layout

```
config/     column_labels.csv (hand-assigned label per raw column)
sql/        01_load_raw.sql, 02_scope.sql, 03_column_profile.sql, 04_model_input.sql, 05_explore.sql,
            06_features.sql, 07_model_woe.sql (generated by Stage 4),
            08_score_loans.sql (generated by Stage 5), 09_validate.sql, 10_challenger.sql,
            11_champion_scorecard.sql (generated by Stage 5), 12_champion_validation.sql, 13_policy.sql
src/        run_stage1.py to run_stage6.py (one per stage)
            binning.py, scorecard_model.py, champion.py, boosted_scorecard.py (model code)
            stage3_charts.py to stage6_charts.py
tests/      test_stage1.py to test_stage6.py
reports/    scope_waterfall.csv, column_register.csv, explore/*.csv, binning/*.csv, scorecard/*.csv,
            champion/*.csv, policy/*.csv, figures/*.png (generated)
Data/       raw and processed data (not in Git)
```
