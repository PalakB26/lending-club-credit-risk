# LendingClub Credit-Risk Scorecard and Approval Policy

**Question:** on 36-month personal loans, where should a lender set its approve or decline line, and what is that policy worth in dollars?

**Status:** Stages 1 (load and scope), 2 (leakage audit), 3 (exploration) and 4 (binning and input selection) of 8 are built. Later stages are not started.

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

The three thresholds are conventions, not laws. Raising the correlation limit from 0.60 to 0.70 would keep 17 inputs instead of 14. Stage 5 fits the model on these 14 and may drop any whose coefficient has the wrong sign or adds nothing.

## Repository layout

```
config/     column_labels.csv (hand-assigned label per raw column)
sql/        01_load_raw.sql, 02_scope.sql, 03_column_profile.sql, 04_model_input.sql, 05_explore.sql,
            06_features.sql, 07_model_woe.sql (generated by Stage 4)
src/        run_stage1.py to run_stage4.py, binning.py, stage3_charts.py, stage4_charts.py
tests/      test_stage1.py to test_stage4.py
reports/    scope_waterfall.csv, column_register.csv, explore/*.csv, binning/*.csv, figures/*.png (generated)
Data/       raw and processed data (not in Git)
```
