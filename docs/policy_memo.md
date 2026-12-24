# Policy memo: approval cut-off for 36-month personal loans

| | |
|---|---|
| **To** | Credit committee |
| **From** | Palak, risk analytics |
| **Date** | 22 December 2026 |
| **Decision needed** | Whether to add a score cut-off to approvals, and at what level |

*This memo is written as if for a lender's credit committee. The lender is hypothetical; the loans are LendingClub's public file.*

## Recommendation

1. **Score every application with the champion scorecard.** It uses application data only and gives an exact reason for every decision.
2. **Set the cut-off from our cost of funds, using the table below.** At a cost of funds of 4% a year, approve at a score of 537 or higher.
3. **Review the cut-off every quarter.** One period's line was too lenient for the next.

## What it is worth

Tested on the 283,026 loans issued in 2015, with the cut-off chosen beforehand on 2013-2014 loans only:

| | Without a cut-off | With the cut-off at 537 |
|---|---|---|
| Loans approved | 283,026 | 272,506 |
| Share of approved loans that went bad | 14.9% | 14.1% |
| Net profit after a 4% cost of funds | $45.4M | $52.2M |

The 10,520 loans declined were $112M of lending. 36% of them went bad, and together they lost $6.8M after funding costs, about $640 each.

## The cut-off depends on what we pay for money

| If money costs us | Approve at a score of | 2015 loans declined | 2015 net profit, without and with the cut-off |
|---|---|---|---|
| Nothing to 1% a year | 519 or higher | 0.2% | No real difference ($0.4M) |
| 2% | 530 or higher | 1.4% | $137.8M to $140.1M |
| 3% | 536 or higher | 3.3% | $91.6M to $96.8M |
| 4% | 537 or higher | 3.7% | $45.4M to $52.2M |
| 5% | 546 or higher | 10.0% | -$0.8M to $15.4M |
| 6% | 550 or higher | 14.4% | -$47.0M to -$21.7M |

If our money is cheap, a cut-off is not worth having: riskier borrowers already pay higher interest rates, and that covers their losses. The 4% used here is an assumption. Treasury should confirm our figure before the line is set.

## Why not simply decline the worst grades

A cut-off on the existing sub-grade adds $0.03M on the same loans, against $6.8M for the champion. The grade already sets each loan's interest rate, so the risk it measures is paid for. The champion finds the weaker loans inside each grade: 89% of the loans it declines are graded C, D or E.

## Risks

- **The line chosen in advance was too lenient for 2015.** It earned $6.8M; the best line with hindsight, 555, would have earned $15.8M. Loans issued in 2015 paid lower rates and defaulted more than the loans the line was set on.
- **A cut-off does not protect a bad year by itself.** With 25% more bad loans, the 537 line would be worth $13.0M, but the year would still lose $11.7M after funding costs. Pricing would also have to change.
- **The score's predicted bad rate ran low:** 13.6% predicted for 2015 against 14.9% actual. Its ranking of loans held; its level did not.
- **The evidence covers approved loans only.** It says which approved loans to decline. It says nothing about applicants who are turned away today.

## What to monitor each quarter

- Bad rate and net profit per $100 lent in the score bands just above the cut-off. In 2015 the bands from 537 to 556 lost money, which is the signal that the line should have moved up.
- Predicted against actual bad rate by score band.
- Our cost of funds. A move of one percentage point can shift the right cut-off by ten points.

The interactive dashboard reprices the policy for any cut-off and any cost of funds. Method and checks are in [Stage 6](06_cutoff_and_value.md).
