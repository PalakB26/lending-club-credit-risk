# Stage 5: choose the model

[Back to the README](../README.md) | [Previous: Stage 4: binning and input selection](04_binning_and_selection.md) | [Next: Stage 6: the cut-off and what it is worth](06_cutoff_and_value.md)

Stage 5 answers the project's first question: can application-time information rank risk as well as LendingClub's own grade? It compares six models a lender could deploy, chooses a champion without looking at the test year, and keeps a simpler scorecard alongside it.

## Which models may compete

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

## How the champion is chosen

| Loans | Issued | Used for |
|---|---|---|
| Fit | January 2013 to September 2014 | Fitting every candidate |
| Validation | October to December 2014 | Choosing the champion: highest Gini wins |
| Test | 2015 | One comparison, after the choice is made |

Every candidate is fitted on the shorter fit window for this contest, the Stage 4 bands and input selection included, so none has seen the validation quarter.

![Validation and test Gini of the six candidates](../reports/figures/model_contest.png)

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

## The champion as a scorecard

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

## The simple scorecard

The scorecard candidate is also built on all training loans and kept as the simpler alternative: 14 inputs, whole-number points, and a table short enough to read at a glance (`reports/scorecard/points_table.csv`, and as SQL in `sql/08_score_loans.sql`). Every coefficient is negative, as it should be when a higher weight of evidence means a safer band, and every one is significant (the weakest has a z value of -7.5). For credit score:

| Credit score | Training bad rate | Points |
|---|---|---|
| Up to 670 | 17.4% | 36 |
| 671 to 685 | 15.2% | 38 |
| 686 to 695 | 12.9% | 41 |
| 696 to 710 | 10.9% | 44 |
| 711 to 720 | 8.9% | 47 |
| 721 and above | 6.3% | 52 |

## How well they rank risk

![Gini of the champion and the simple scorecard against LendingClub's grading](../reports/figures/gini_comparison.png)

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

## Where both fall short

![Predicted and actual bad rate by score decile](../reports/figures/calibration.png)

The ranking holds in 2015: for the champion, the actual bad rate falls at every step from the lowest-scoring tenth of loans (31.4%) to the highest (3.4%). The level does not. The champion predicts 13.6% of 2015 loans going bad, the simple scorecard 13.4%, and 14.9% did. Stage 3 showed why: the 2015 borrowers look like the training borrowers on paper and defaulted more. A model that only sees application data cannot know that.

Two consequences:

- **Stage 6 uses actual outcomes, not predicted ones,** to work out what a cut-off is worth. The score decides who is approved; the money comes from what those loans really did.
- **In production either model would need recalibrating** as new outcomes arrive. Its ranking can be trusted for longer than its predicted bad rates.

The champion is the model Stage 6 uses to set the approval cut-off. Stage 6 also prices the difference between it and the simple scorecard.

## How the work is checked

- **No test loan tunes anything.** The champion is chosen on validation loans. The number of trees in a boosted model is chosen by early stopping on the last quarter of whichever loans are being fitted (2014-Q3 for the contest, 2014-Q4 for the final champion), and the model is then refitted on all of them.
- **Boosting settings are plain and fixed in advance:** one input per tree, at most 32 bands per input, a slow learning rate and a large minimum group size.
- **Missing values follow the Stage 4 rule.** Where an input is missing for at least 1% of training loans, the model's learned treatment is kept. Where missing is rarer, it is scored as the riskiest band. Categories under 1% of training loans share one band.
- **The points tables are tested against the raw data.** A test applies the champion's published bands to the raw values and confirms they give exactly the points the SQL gave.
- **The logistic fit is tested without refitting it.** A correctly fitted logistic regression satisfies its likelihood equations: on the training sample the residuals average zero overall and against every input. A test verifies that in SQL, and every Gini is recomputed with a different formula from the one the stage uses.
- **Two caveats.** The 2015 results of the simple scorecard had already been seen when the contest was designed; the choice of champion uses validation loans only. And boosted trees can differ slightly between machines and library versions: the overall results move in the third decimal place, while the split of points between closely related inputs can move more. `requirements.txt` pins the versions these figures were produced with, but the same versions on another operating system still gave slightly different boosted results, so the tests check them within a range.
