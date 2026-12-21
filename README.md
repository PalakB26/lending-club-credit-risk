# LendingClub Credit-Risk Scorecard and Approval Policy

**Question:** on 36-month personal loans, where should a lender set its approve or decline line, and what is that policy worth in dollars?

**Status:** Stages 1 (load and scope) and 2 (leakage audit) of 8 are built. Later stages are not started.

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

## Repository layout

```
config/     column_labels.csv (hand-assigned label per raw column)
sql/        01_load_raw.sql, 02_scope.sql, 03_column_profile.sql, 04_model_input.sql
src/        run_stage1.py, run_stage2.py
tests/      test_stage1.py, test_stage2.py
reports/    scope_waterfall.csv, column_register.csv (generated)
Data/       raw and processed data (not in Git)
```
