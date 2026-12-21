# Stage 3: exploration

[Back to the README](../README.md) | [Previous: Stage 2: leakage audit](02_leakage_audit.md) | [Next: Stage 4: binning and input selection](04_binning_and_selection.md)

Stage 3 describes the portfolio before any model is built. `sql/05_explore.sql` builds one summary table per question, exported to `reports/explore/` for the dashboard. Grade, interest rate and the payment columns are used freely here: they are barred from the model's inputs, not from describing the portfolio.

Profit is payments received minus amount funded minus collection fees, over the whole life of the loan. It ignores the time value of money.

## 1. The bad rate rose as lending grew

![Bad rate and loan volume by issue quarter](../reports/figures/bad_rate_by_quarter.png)

Loans issued per quarter grew from about 18,000 at the start of 2013 to about 88,700 at the end of 2015. Over the same period the bad rate rose from about 12% to about 15%. The test year is therefore harder than the training years: 14.9% against 13.2%.

## 2. Where risk concentrates (2013-2015 loans)

| Characteristic | Safest band | Bad rate | Riskiest band | Bad rate |
|---|---|---|---|---|
| LendingClub grade | A | 5.3% | G | 41.5% |
| Credit score | 780 and above | 4.0% | 660-679 | 18.2% |
| Debt-to-income | Under 10 | 10.8% | 30 and above | 20.2% |
| Annual income | $120k and above | 9.8% | Under $40k | 19.3% |
| Home ownership | Mortgage | 11.4% | Rent | 16.7% |
| Loan purpose | Credit card | 11.8% | Small business | 22.9% |

Employment length barely separates risk (12.6% to 14.7% across all lengths), except where the borrower gave none (20.6%). Purposes with under 0.5% of loans are left out of the purpose row.

## 3. Why the scope ends in December 2015

![Share of loans still open and apparent bad rate by issue year](../reports/figures/maturity_bias.png)

Of the 36-month loans issued in 2016, 28% were still open when the data was extracted; for 2017 it is 60% and for 2018 it is 88%. Bad loans close early and good loans close at the end, so the closed loans of those years show a bad rate near 20% that says nothing reliable about the year.

## 4. Every grade made money, but the return falls with risk

![Bad rate and return by grade](../reports/figures/risk_and_return_by_grade.png)

Higher interest rates more than covered the losses in every grade for 2013-2015 loans, but the margin shrinks: the return peaks at 8.8% in grade B and falls to 1.1% in grade G. Across all grades, $6.94bn funded returned a profit of $550m (7.9%). By issue year the return fell from 10.9% (2013) to 6.4% (2015).

## 5. The 2015 borrowers look like the training borrowers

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
