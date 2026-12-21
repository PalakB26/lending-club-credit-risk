# Stage 1: load and scope

[Back to the README](../README.md) | [Next: Stage 2: leakage audit](02_leakage_audit.md)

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

## Scope decisions

- **36-month loans issued by December 2015.** The data snapshot runs to early 2019, so these loans have had time to finish. Later loans are mostly still open, which would understate the bad rate.
- **Policy-exception loans are excluded.** They were approved under rules LendingClub later dropped, and all were issued in 2007-2010.
- **147 loans still open are dropped.** They are mostly from October to December 2015 and many are late, so dropping them very slightly flatters the 2015 bad rate (0.02% of the table).
- **Bad means charged off.** Fully paid loans are good.
- **Training starts in 2013.** Many of the strongest credit-bureau fields were only recorded from 2012 and are complete from October 2012. Training on 2013-2014 lets the scorecard use them; 2007-2012 loans are kept for history charts only.
