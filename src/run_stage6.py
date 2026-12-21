"""Stage 6: turn the champion's score into an approve/decline line and price it.

Run from the project root, after Stages 1 to 5:

    python src/run_stage6.py

Two separate analyses, both in sql/13_policy.sql and built the same way:

    Profit only         Profit is payments received, minus the amount lent
                        and collection fees, as in Stage 3. No assumptions.
    With cost of funds  The same profit, less what the lender pays for the
                        money it lends. One assumption: that cost, in % a year.
                        Change it with --cost-of-funds.

Steps, for each analysis
    1. Try every cut-off on training loans (2013-2014) and keep the one that
       earned the most. Do the same for the simple scorecard and for
       LendingClub's sub-grade, so the three policies can be compared.
    2. Apply those cut-offs to 2015 unchanged and measure what they earned.
    3. Stress 2015 with more bad loans.

Outputs
    reports/policy/        results, the full cut-off sweep, and the detail tables
    Data/processed/policy_loans.parquet    one row per loan: money and both decisions
    reports/figures/profit_by_score.png                               profit only
    reports/figures/net_profit_by_score.png, policy_value.png, cost_of_funds.png   with cost of funds
"""

import argparse
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"
DB_PATH = ROOT / "Data" / "processed" / "lending_club.duckdb"
PROCESSED_DIR = ROOT / "Data" / "processed"
POLICY_DIR = ROOT / "reports" / "policy"
FIGURES_DIR = ROOT / "reports" / "figures"

# The assumption behind the second analysis. See the README for why 4%.
COST_OF_FUNDS_PCT = 4.0

EXPORTS = {
    "policy_assumptions": "assumptions.csv",
    "policy_results": "results.csv",
    "policy_sweep": "cutoff_sweep.csv",
    "policy_decisions": "decisions.csv",
    "policy_by_grade": "by_grade.csv",
    "policy_by_quarter": "by_quarter.csv",
    "policy_score_bands": "score_bands.csv",
    "policy_stress": "stress.csv",
}
REQUIRED_TABLES = ["loans_base", "champion_scores", "scored"]


def table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    query = "SELECT count(*) FROM information_schema.tables WHERE table_name = ?"
    return con.execute(query, [table]).fetchone()[0] > 0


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
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cost-of-funds", type=float, default=COST_OF_FUNDS_PCT,
                        help="second analysis: what the lender pays for money, %% a year "
                             f"(default {COST_OF_FUNDS_PCT:g})")
    parser.add_argument("--no-charts", action="store_true", help="build the tables only")
    args = parser.parse_args()

    if not DB_PATH.is_file():
        raise SystemExit("Stage 1 database not found. Run the earlier stages first.")
    if args.cost_of_funds <= 0:
        raise SystemExit("The cost of funds must be above zero. The profit-only analysis already covers 0%.")

    for folder in (POLICY_DIR, FIGURES_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    started = time.time()
    missing = [table for table in REQUIRED_TABLES if not table_exists(con, table)]
    if missing:
        raise SystemExit(f"Missing {', '.join(missing)}. Run Stage 5 first.")

    print(f"Pricing every cut-off on profit alone, and again with a cost of funds of {args.cost_of_funds:g}% a year ...")
    con.execute(f"SET VARIABLE cost_of_funds_pct = {float(args.cost_of_funds)!r}")
    con.execute((SQL_DIR / "13_policy.sql").read_text(encoding="utf-8"))

    for table, file_name in EXPORTS.items():
        con.table(table).write_csv(str(POLICY_DIR / file_name))
    con.table("policy_loans").write_parquet(str(PROCESSED_DIR / "policy_loans.parquet"))

    for analysis, heading in (
        ("Profit only", "ANALYSIS 1: PROFIT ONLY"),
        ("With cost of funds", f"ANALYSIS 2: WITH A COST OF FUNDS OF {args.cost_of_funds:g}% A YEAR"),
    ):
        money = "profit" if analysis == "Profit only" else "net profit"
        print()
        print("=" * len(heading))
        print(heading)
        print("=" * len(heading))
        print_rows(
            con,
            f"Each ranking's best cut-off on 2013-2014 loans, and what it earned ({money} in $ millions)",
            "SELECT ranker, sample, cutoff_label, approval_rate_pct AS approved_pct, loans_declined, "
            "bad_rate_declined_pct AS bad_pct_declined, net_profit_approve_all_musd AS approve_all, "
            "net_profit_policy_musd AS with_cutoff, gain_musd AS gain "
            f"FROM policy_results WHERE analysis = '{analysis}'",
        )
        print_rows(
            con,
            "2015 again, against the cut-off that would have been best with hindsight",
            "SELECT ranker, cutoff_label AS chosen_on_training, gain_musd AS gain, "
            "best_cutoff_label AS best_in_hindsight, best_approval_rate_pct AS best_approved_pct, "
            "best_gain_musd AS best_gain, gain_captured_pct AS captured_pct "
            f"FROM policy_results WHERE analysis = '{analysis}' AND sample = 'test'",
        )
        print_rows(
            con,
            "Who the champion's cut-off approves and declines",
            "SELECT sample, decision, loans, share_pct, bad_rate_pct, avg_int_rate_pct, profit_musd, "
            f"funding_cost_musd, net_profit_musd, net_profit_per_100 FROM policy_decisions WHERE analysis = '{analysis}'",
        )
        print_rows(
            con,
            f"The champion's cut-off by quarter of 2015 ({money} in $ millions)",
            "SELECT issue_quarter, loans, loans_declined, bad_rate_declined_pct AS bad_pct_declined, "
            "net_profit_approve_all_musd AS approve_all, net_profit_policy_musd AS with_cutoff, gain_musd AS gain "
            f"FROM policy_by_quarter WHERE analysis = '{analysis}' AND sample = 'test'",
        )
        print_rows(
            con,
            f"Stress test on 2015 with the cut-off unchanged ({money} in $ millions)",
            "SELECT scenario, bad_rate_pct, net_profit_approve_all_musd AS approve_all, "
            "net_profit_policy_musd AS with_cutoff, gain_musd AS gain, best_cutoff, "
            "best_approval_rate_pct AS best_approved_pct, best_gain_musd AS best_gain "
            f"FROM policy_stress WHERE analysis = '{analysis}'",
        )
    print_rows(
        con,
        "How the champion's cut-off depends on the cost of funds (2015 loans; 0% is the profit-only analysis)",
        "SELECT cost_of_funds_pct AS cost_pct, cutoff, approval_rate_pct AS approved_pct, loans_declined, "
        "net_profit_approve_all_musd AS approve_all, gain_musd AS gain, best_cutoff AS best_in_hindsight, "
        "best_gain_musd AS best_gain FROM policy_results WHERE ranker = 'Champion' AND sample = 'test'",
    )

    if not args.no_charts:
        import stage6_charts  # imported here so --no-charts works without matplotlib

        print()
        for path in stage6_charts.draw_all(con, FIGURES_DIR):
            print(f"Wrote {path.relative_to(ROOT)}")

    print(f"Wrote {len(EXPORTS)} tables to {POLICY_DIR.relative_to(ROOT)}")
    print("Wrote Data/processed/policy_loans.parquet")
    print(f"Done in {time.time() - started:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
