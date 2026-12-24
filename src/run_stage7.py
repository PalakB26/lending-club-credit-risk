"""Stage 7: build the tables behind the Power BI dashboard.

Run from the project root, after Stages 1 to 6:

    python src/run_stage7.py

No new analysis happens here. sql/14_dashboard.sql summarises the Stage 6 loan
table into a small star schema, and this script exports it as CSV files that
Power BI loads. The files are small enough to keep in Git beside the report.

Outputs, all in reports/dashboard/
    fact_loans.csv        loans and money by issue quarter, grade, score point and outcome
    dim_score.csv         one row per score point: band and decision
    dim_quarter.csv       one row per issue quarter: year and sample
    rankings.csv          Gini and KS of the champion and the benchmarks
    benchmarks.csv        the cut-off each ranking would have chosen
    scorecard_points.csv  the champion's points table
    expected_values.csv   what the dashboard cards must show at given slider settings

The report is dashboard/lending_club_policy.pbix. Its measures are recorded in
dashboard/measures.dax and its pages are described in docs/07_dashboard_and_memo.md.
"""

import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
DASHBOARD_DIR = ROOT / "reports" / "dashboard"

EXPORTS = {
    "dash_fact_loans": "fact_loans.csv",
    "dash_dim_score": "dim_score.csv",
    "dash_dim_quarter": "dim_quarter.csv",
    "dash_rankings": "rankings.csv",
    "dash_benchmarks": "benchmarks.csv",
    "dash_scorecard": "scorecard_points.csv",
    "dash_expected": "expected_values.csv",
}
REQUIRED_TABLES = ["policy_loans", "policy_results", "policy_assumptions", "champion_scores",
                   "champion_validation", "champion_points", "champion_inputs"]


def table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    query = "SELECT count(*) FROM information_schema.tables WHERE table_name = ?"
    return con.execute(query, [table]).fetchall()[0][0] > 0


def print_rows(con: duckdb.DuckDBPyConnection, title: str, query: str) -> None:
    result = con.execute(query)
    headers = [column[0] for column in result.description]
    rows = [[("" if value is None else str(value)) for value in row] for row in result.fetchall()]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    print()
    print(title)
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for row in rows:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)))


def main() -> None:
    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run the earlier stages first.")
    DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    started = time.time()
    missing = [table for table in REQUIRED_TABLES if not table_exists(con, table)]
    if missing:
        raise SystemExit(f"Missing {', '.join(missing)}. Run Stages 5 and 6 first.")

    print("Building the dashboard tables ...")
    con.execute((SQL_DIR / "14_dashboard.sql").read_text(encoding="utf-8"))

    print()
    print("Tables for Power BI")
    for table, file_name in EXPORTS.items():
        path = DASHBOARD_DIR / file_name
        con.table(table).write_csv(str(path))
        rows = con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
        print(f"  {file_name:<22}{rows:>8,} rows{path.stat().st_size / 1024:>10,.0f} KB")

    print_rows(
        con,
        "The fact table against the Stage 6 loan table (loans and $ millions)",
        "SELECT 'Stage 6 loans' AS source, count(*) AS loans, round(sum(funded_amnt) / 1e6, 2) AS amount_lent, "
        "round(sum(profit) / 1e6, 2) AS profit, round(sum(money_years) / 1e6, 2) AS money_years FROM policy_loans "
        "UNION ALL "
        "SELECT 'Dashboard fact table', sum(loans), round(sum(amount_lent) / 1e6, 2), round(sum(profit) / 1e6, 2), "
        "round(sum(money_years) / 1e6, 2) FROM dash_fact_loans",
    )
    print_rows(
        con,
        "Check values: set the sliders to cutoff and cost_pct, filter the period, and the cards must match",
        "SELECT period, cutoff, cost_of_funds_pct AS cost_pct, declined_loans, bad_rate_declined_pct AS bad_pct_declined, "
        "profit_musd AS profit, funding_cost_musd AS funding_cost, net_profit_musd AS net_profit, "
        "net_profit_approved_musd AS net_profit_approved, gain_from_cutoff_musd AS gain FROM dash_expected",
    )

    print()
    print(f"Wrote {len(EXPORTS)} tables to {DASHBOARD_DIR.relative_to(ROOT)}")
    print("Next: build the report in Power BI Desktop. Steps are in docs/07_dashboard_and_memo.md")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
