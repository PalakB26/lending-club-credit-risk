# Stage 6: the cut-off and what it is worth

[Back to the README](../README.md) | [Previous: Stage 5: choose the model](05_choose_the_model.md) | [Next: Stage 7: dashboard and policy memo](07_dashboard_and_memo.md)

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

## How a cut-off is chosen

The method is the same in both analyses.

1. Each loan is priced from what it actually did, not from a model's prediction. The score only decides who is approved.
2. Every whole-point cut-off is tried on training loans (2013-2014), and the one that earned the most is kept.
3. That cut-off is applied to 2015 loans unchanged.
4. The simple scorecard and LendingClub's sub-grade each get their own best cut-off the same way, for comparison.

## Analysis 1: profit only

Profit is the Stage 3 definition: payments received, minus the amount lent, minus collection fees. Nothing is assumed.

![Profit per $100 lent by champion score band](../reports/figures/profit_by_score.png)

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

## Analysis 2: with a cost of funds

A lender pays for the money it lends: interest to depositors, to its own lenders, or a return to shareholders. Analysis 1 leaves that out. Analysis 2 puts it in and changes nothing else.

| Term | How it is worked out |
|---|---|
| Profit | As in Analysis 1 |
| Money-years | Interest received divided by the loan's interest rate |
| Funding cost | Cost of funds multiplied by money-years |
| Net profit | Profit minus funding cost |

Money-years measure how much money a loan tied up and for how long. Interest is rate times balance times time, so dividing the interest received by the rate gives the balance times the time. A loan ties up about 1.3 dollar-years for every dollar lent, less than its three-year term because the balance falls as it is repaid.

**The one assumption is the cost of funds: 4% a year.** It is a round figure for what a lender pays to borrow and service the money it lends, and it is not taken from LendingClub's accounts. `python src/run_stage6.py --cost-of-funds 3` reruns this analysis with another figure.

![Net profit per $100 lent by champion score band](../reports/figures/net_profit_by_score.png)

Funding costs about $5 for every $100 lent, whatever the score. The lowest bands earned less than that, so they now lose money.

| Loans | Decision | Loans | Share | Went bad | Average interest rate | Net profit per $100 lent |
|---|---|---|---|---|---|---|
| 2013-2014 | Approved | 255,669 | 97.2% | 12.6% | 12.3% | $4.60 |
| 2013-2014 | Declined | 7,323 | 2.8% | 34.0% | 17.9% | -$2.14 |
| 2015 | Approved | 272,506 | 96.3% | 14.1% | 10.9% | $1.49 |
| 2015 | Declined | 10,520 | 3.7% | 35.8% | 16.5% | -$6.03 |

The declined loans are the right ones. More than a third of them went bad in both periods, against 13% to 14% of the approved loans.

### Against the alternatives

![Net profit on 2015 loans as the cut-off rises, for three rankings](../reports/figures/policy_value.png)

| Ranking | Cut-off chosen on 2013-2014 | 2015 loans declined | Added to 2015 net profit |
|---|---|---|---|
| Champion | Score 537 or higher | 10,520 | $6.8M |
| Simple scorecard | Score 538 or higher | 5,183 | $3.3M |
| LendingClub sub-grade | G2 or better | 70 | $0.03M |

- **The champion's extra ranking power is worth about $3.5M on 2015 loans.** That is the price of the Stage 5 difference between the two scorecards.
- **A cut-off by grade, chosen in advance, is worth almost nothing.** LendingClub sets the interest rate from the grade, so the risk the grade measures is already paid for. On training loans only the last three sub-grades, 43 loans in all, were worth declining.
- **The champion earns its money inside the grades.** 89% of the loans it declines in 2015 are graded C, D or E, grades that are profitable as a whole. Within grade C, the declined loans went bad 31% of the time against 19% for the approved ones; within grade D, 35% against 25%.

### Does it hold on 2015?

In direction, yes. The cut-off added net profit in every quarter of 2015:

| Issued | Loans declined | Went bad, declined | Went bad, approved | Added to net profit |
|---|---|---|---|---|
| 2015 Q1 | 2,269 | 33.8% | 14.0% | $1.1M |
| 2015 Q2 | 2,563 | 35.2% | 14.6% | $1.7M |
| 2015 Q3 | 2,613 | 36.3% | 13.8% | $1.5M |
| 2015 Q4 | 3,075 | 37.4% | 14.0% | $2.5M |

In level, no. The 2015 loans paid lower interest rates and defaulted more, so they earned less at every score. In 2015 a loan needed a score of about 557 to cover its funding cost, not 537. With hindsight the best cut-off for 2015 was 555, which declines 21.2% of loans and adds $15.8M. The cut-off chosen in advance captured 43% of that.

The lesson is the same as Stage 5's. The score's ranking carries over to a new year; the level does not. A lender would review the cut-off as outcomes arrive and not leave it where one period put it.

### Stress test

The same stress as in Analysis 1, with the cut-off left at 537.

| Scenario | Bad rate | Net profit, approve everyone | Net profit with the cut-off | Added by the cut-off | Best cut-off in that scenario |
|---|---|---|---|---|---|
| As it happened | 14.9% | $45.4M | $52.2M | $6.8M | 555 |
| 25% more loans go bad | 18.6% | -$24.7M | -$11.7M | $13.0M | 569 |
| 50% more loans go bad | 22.3% | -$94.7M | -$75.5M | $19.2M | 581 |

- **The cut-off is worth more in bad times,** about twice as much with 25% more bad loans and nearly three times with 50% more.
- **It does not save the year.** After funding costs the margin on 2015 loans was thin, and a quarter more bad loans turns the whole year into a loss. Only a much higher line, or higher interest rates, would have kept it profitable.

### How the answer moves with the assumption

![The cut-off and its value at each cost of funds](../reports/figures/cost_of_funds.png)

| Cost of funds | Cut-off | 2015 loans declined | 2015 net profit, approve everyone | Added by the cut-off |
|---|---|---|---|---|
| 0% (Analysis 1) | 519 | 0.2% | $230.3M | $0.4M |
| 2% | 530 | 1.4% | $137.8M | $2.3M |
| 3% | 536 | 3.3% | $91.6M | $5.1M |
| **4% (Analysis 2)** | **537** | **3.7%** | **$45.4M** | **$6.8M** |
| 5% | 546 | 10.0% | -$0.8M | $16.2M |
| 6% | 550 | 14.4% | -$47.0M | $25.3M |

The cut-off barely moves between 3% and 4% and then rises quickly. A lender should run this with its own cost of funds before using the number.

## Reading the two analyses together

Analysis 1 is the answer the data gives with nothing added: LendingClub's pricing leaves almost no loan worth declining. Analysis 2 is the answer for a lender that pays for its money, and it rests on one assumed number. They are reported separately so that the second is never mistaken for the first.

## Limits

- **Only loans LendingClub approved are in the data.** A policy can say which of those to decline. It says nothing about applicants LendingClub turned away, so it can only tighten.
- **Declining is the only action.** Interest rates stay as LendingClub set them. A lender could also re-price the weakest loans; that is not modelled.
- **The cost of funds in Analysis 2 is assumed,** and the answer depends on it, as the table above shows.
- **Funding cost is slightly understated for loans that went bad.** Their unpaid balance stays funded between the last payment and the charge-off, and money-years miss those months. This makes the Analysis 2 cut-off look a little less valuable than it is.
- **Each cut-off is chosen on the loans the champion was fitted on.** The champion ranks test loans as well as training loans, so there is little sign this flatters it, but a separate sample would be cleaner.

## How the work is checked

- **No 2015 loan helps choose a cut-off.** A test recomputes the best training cut-off in each analysis from the loan table with different SQL. Choosing the cut-offs on 2015 loans instead, as a deliberate check, made seven tests fail.
- **The two analyses are kept apart.** A test confirms the profit-only tables carry no funding cost anywhere.
- **Profit ties back to Stage 3.** Profit matches the Stage 3 totals for the same loans.
- **Figures that do not depend on the boosted model are locked:** the approve-everyone totals and the simple scorecard's and sub-grade's policies, in both analyses. The champion's figures are checked within a range, for the reason given in Stage 5.
- **The stress test with no stress reproduces what actually happened.**
