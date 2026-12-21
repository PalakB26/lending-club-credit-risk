# Stage 4: binning and input selection

[Back to the README](../README.md) | [Previous: Stage 3: exploration](03_exploration.md) | [Next: Stage 5: choose the model](05_choose_the_model.md)

Stage 4 cuts every candidate input into bands, measures how well each separates good loans from bad, and keeps the inputs that go into the scorecard. Everything is fitted on the training sample (2013-2014). The test sample's outcomes are never used to set a band or choose an input.

## How an input is binned

1. Cut the values into up to 20 equal-sized fine bands.
2. Merge neighbouring bands until the bad rate moves in one direction.
3. Merge any band holding under 5% of training loans into a neighbour.
4. Merge the most similar neighbours until at most 6 bands remain.
5. Give missing values their own band if they are at least 1% of training loans; otherwise treat them like the riskiest band.

Each band then gets a weight of evidence, `ln(share of good loans / share of bad loans)`: positive means safer than average. The information value of an input sums `(good share - bad share) x weight of evidence` over its bands.

## How inputs are selected

Inputs are taken strongest first and kept if they pass three rules:

| Rule | Threshold | Dropped by it |
|---|---|---|
| Information value on training | At least 0.02 | 30 (plus 6 with no pattern at all) |
| Stability index, training against test | Below 0.10 | 0 |
| Correlation with any stronger input already kept | Below 0.60 | 12 |

The stability rule looks only at how test applicants are spread across the bands, which a lender can see before any outcome is known. Of 62 inputs binned, 14 are selected.

![Information value of each input](../reports/figures/information_value.png)

## The 14 selected inputs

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

![Bad rate by band for each selected input](../reports/figures/bad_rate_by_band.png)

No single input is strong: the best, credit score, has an information value of 0.13, against 0.30 for LendingClub's grade. The scorecard has to earn its strength by combining many medium and weak inputs. All 14 keep the same band order on the test sample (checked after selection, not used for it).

## Notable drops

- **Home ownership** (0.042) is dropped for its 0.61 correlation with total credit limit: borrowers with a mortgage have high limits.
- **Loan purpose and employment length** (both 0.0196) fall just under the 0.02 minimum.
- **Inquiries in the last 6 months** (0.028) duplicates months since the most recent inquiry.
- **Four balance and limit fields** duplicate the two that were kept.

## The bands as SQL

`src/run_stage4.py` writes the fitted bands to `sql/07_model_woe.sql` as one `CASE` statement per input, then runs it to build the model table. This is how a scorecard is deployed in practice, and a test confirms the SQL puts exactly as many loans in each band as the fit did.

## Judgement calls

The three thresholds are conventions, not laws. Raising the correlation limit from 0.60 to 0.70 would keep 17 inputs instead of 14. Stage 5 fits the simple scorecard on these 14 and may drop any whose coefficient has the wrong sign or adds nothing.
